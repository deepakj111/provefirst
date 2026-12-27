"""Decides whether an accepted diagnosis may lead to a fix. No model is asked."""

import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from urllib.parse import urlencode
from urllib.request import urlopen

import psycopg

from provefirst.checks import Diagnosis
from provefirst.ledger import Action, Ledger, Status

# Causes that restoring the configuration fixes, and the setting that must have changed.
SETTINGS = {
    "incorrect_release": "release",
    "wrong_port": "port",
    "pool_too_small": "pool_size",
    "wrong_password": "db_password",
}
SINCE_CHANGE = "RequestsSinceChange"
# If a change broke 3% of requests or more, this many would succeed in a row less than one time in 20.
ENOUGH = 100
# Seconds a service may take to pick up a change. Until then the old configuration is answering.
SETTLE = 5
# How long after the change to look for a time when it worked.
LOOK = 3600


@dataclass(frozen=True)
class Live:
    """A running system that can be repaired."""

    config_db: str
    prometheus: str
    # Counts the requests that matter to whoever reported the problem, with an "outcome" label.
    requests: str


def refusal(ledger: Ledger, live: Live, case_id: str) -> str:
    """Why the diagnosis can't lead to a fix, or an empty string."""
    diagnosis = Diagnosis.model_validate_json(ledger.diagnoses(case_id)[-1][1])
    setting = SETTINGS.get(diagnosis.cause)
    if setting is None:
        return f"no listed fix for {diagnosis.cause}"
    since = changed_at(live.config_db, diagnosis.name, setting)
    if since is None:
        return f"{setting} of {diagnosis.name} hasn't changed"

    what = {"service": diagnosis.name, "setting": setting}
    try:
        samples = requests_since(live, since.timestamp())
    except OSError as error:
        ledger.add_evidence(case_id, SINCE_CHANGE, what, Status.ERROR, "metric", str(error))
        return f"it couldn't be checked whether requests worked after {setting} changed"
    if not samples:
        ledger.add_evidence(case_id, SINCE_CHANGE, what, Status.NOT_RECORDED, "metric", "")
        return f"there is no record of requests after {setting} changed"
    run = longest_run(samples)
    found = f"{run:.0f} requests in a row succeeded after {setting} of {diagnosis.name} changed"
    ledger.add_evidence(case_id, SINCE_CHANGE, what, Status.DATA, "metric", found)
    return f"{found}, so the change alone didn't cause this" if run >= ENOUGH else ""


def changed_at(config_db: str, service: str, setting: str) -> datetime | None:
    """When the setting got the value it has now, or None if it never had another."""
    with psycopg.connect(config_db) as db:
        return db.execute(
            "SELECT min(changed_at) FROM history WHERE service = %(service)s AND revision > ("
            "SELECT max(h.revision) FROM history h JOIN current c USING (service) "
            "JOIN history n ON n.service = c.service AND n.revision = c.revision "
            "WHERE h.service = %(service)s AND h.revision < c.revision "
            "AND h.content -> %(setting)s IS DISTINCT FROM n.content -> %(setting)s)",
            {"service": service, "setting": setting},
        ).fetchone()[0]


def requests_since(live: Live, changed: float) -> list[tuple[float, float]]:
    """Succeeded and failed requests, as counted each second since the change took effect."""
    start = changed + SETTLE
    end = min(time.time(), start + LOOK)
    if end - start < 1:
        return []
    query = f"sum by (outcome) ({live.requests})[{int(end - start)}s:1s]"
    url = f"{live.prometheus}/api/v1/query?{urlencode({'query': query, 'time': end})}"
    with urlopen(url, timeout=10) as response:
        found = json.load(response)["data"]["result"]
    counts = {series["metric"]["outcome"]: dict(series["values"]) for series in found}
    ok, failed = counts.get("ok", {}), counts.get("error", {})
    return [(float(ok[at]), float(failed[at])) for at in ok if at in failed]


def longest_run(samples: list[tuple[float, float]]) -> float:
    """The most requests that succeeded without one failing in between."""
    longest = run = 0
    for (ok, failed), (next_ok, next_failed) in pairwise(samples):
        # A counter that goes down has restarted, and what happened in between isn't known.
        run = run + next_ok - ok if next_failed == failed and next_ok >= ok else 0
        longest = max(longest, run)
    return longest


def propose(ledger: Ledger, config_db: str, case_id: str) -> tuple[str, str]:
    """The outcome of a case that passed every check: a proposed action, unless things changed."""
    diagnosis = Diagnosis.model_validate_json(ledger.diagnoses(case_id)[-1][1])
    setting = SETTINGS[diagnosis.cause]
    action = propose_restore(ledger, config_db, case_id, diagnosis.name, setting)
    if action is None:
        return "handed_over", f"{setting} of {diagnosis.name} is the same as when it was last good"
    return "proposed", action.id


def propose_restore(
    ledger: Ledger, config_db: str, case_id: str, service: str, setting: str
) -> Action | None:
    """Propose the last good configuration, if the setting has changed since."""
    with psycopg.connect(config_db) as db:
        row = db.execute(
            "SELECT c.revision, g.revision FROM current c "
            "JOIN history h USING (service, revision) "
            "JOIN LATERAL (SELECT revision, content FROM history WHERE service = c.service AND good "
            "ORDER BY revision DESC LIMIT 1) g ON g.content -> %s IS DISTINCT FROM h.content -> %s "
            "WHERE c.service = %s",
            (setting, setting, service),
        ).fetchone()
    if row is None:
        return None
    action_id = f"A-{uuid.uuid4().hex[:12]}"
    return ledger.add_action(Action(action_id, case_id, "restore_config", service, *row))
