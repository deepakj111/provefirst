"""Turns an accepted diagnosis into a proposal, if the cause has a listed fix. No model is asked."""

import uuid

import psycopg

from provefirst.checks import Diagnosis
from provefirst.ledger import Action, Ledger

# Causes that restoring the configuration fixes, and the setting that must have changed.
SETTINGS = {
    "incorrect_release": "release",
    "wrong_port": "port",
    "pool_too_small": "pool_size",
    "wrong_password": "db_password",
}


def gate(ledger: Ledger, config_db: str, case_id: str) -> tuple[str, str]:
    """The outcome of the case: a proposed action, or the reason a person has to take over."""
    diagnosis = Diagnosis.model_validate_json(ledger.diagnoses(case_id)[-1][1])
    setting = SETTINGS.get(diagnosis.cause)
    if setting is None:
        return "handed_over", f"no listed fix for {diagnosis.cause}"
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
