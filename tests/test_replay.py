"""Replays trial runs with saved model replies. Needs the checkout in bench/."""

import asyncio
import sys
from pathlib import Path

import pytest

from provefirst.checks import Diagnosis
from provefirst.ledger import Ledger, Status

ROOT = Path(__file__).parent.parent
if not (ROOT / "bench/benchmark/trainticket").exists():
    pytest.skip("needs the benchmark in bench/", allow_module_level=True)
sys.path.insert(0, str(ROOT / "evals"))

import agent
import replay


@pytest.mark.parametrize(
    ("case", "result", "reason", "component", "cause", "not_recorded"),
    [
        (
            "startup/1",
            "diagnosed",
            "both quotes were found in the evidence",
            "app/ts-assurance-service",
            "missing_secret_binding",
            [],
        ),
        # One of the agent's queries was never recorded.
        (
            "runtime/40",
            "diagnosed",
            "both quotes were found in the evidence",
            "app/ts-inside-payment-service",
            "mysql_invalid_credentials",
            ["E6"],
        ),
        # A wrong guess, which the agent said it had no evidence for.
        (
            "performance/1",
            "handed_over",
            "no symptom or state evidence",
            "app/ts-preserve-service",
            "code_artificial_delay",
            [],
        ),
    ],
)
def test_a_recorded_case_ends_the_same_way(
    tmp_path, case, result, reason, component, cause, not_recorded
):
    assert asyncio.run(agent.run(case, tmp_path, replay.Replay(case)))
    ledger = Ledger(tmp_path / "ledger.db")
    assert ledger.closed(case)[:2] == (result, reason)
    [(_, text, _)] = ledger.diagnoses(case)
    diagnosis = Diagnosis.model_validate_json(text)
    assert (diagnosis.component, diagnosis.cause) == (component, cause)
    evidence = ledger.all_evidence(case)
    assert [e.id for e in evidence if e.status is Status.NOT_RECORDED] == not_recorded


def test_a_changed_prompt_is_noticed(tmp_path, monkeypatch):
    monkeypatch.setattr("provefirst.graph.PROMPT", "Something else. {components} {causes}")
    with pytest.raises(ExceptionGroup) as failure:
        asyncio.run(agent.run("startup/1", tmp_path, replay.Replay("startup/1")))
    assert failure.group_contains(LookupError, match="startup/1 has no saved reply", depth=None)
