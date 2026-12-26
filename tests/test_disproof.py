import asyncio
import json
from types import SimpleNamespace

import pytest

from provefirst.disproof import Expected, disprove
from provefirst.gateway import Gateway, System
from provefirst.ledger import Ledger, Status

METRICS = "requests answered\n  ok: 10\n  provider ok: 10\n  provider timeout: 108, taking 1.93 s\n"
ABOUT = {"system": "a shop", "components": "", "causes": ""}
CITED = {"tool": "GetConfiguration", "arguments": '{"service": "checkout"}'}


@pytest.mark.parametrize(
    ("text", "number", "found"),
    [
        ("provider timeout", "", True),
        ("Provider Timeout:", "> 20", True),
        ("provider timeout", "< 1", False),
        ("provider timeout", "= 108", True),
        ("provider timeout", "= 0", False),
        ("provider error", "", False),
        ("provider error", "< 1", False),
        ("requests answered", "> 0", False),
    ],
)
def test_what_counts_as_found(text, number, found):
    assert Expected(text=text, number=number).found(METRICS) is found


def written(right, rival, **query):
    query = {"tool": "GetMetrics", "arguments": '{"service": "payments"}'} | query
    expected = {"if_right": right, "if_rival": rival}
    return json.dumps({"rival": "external/provider, slow_response"} | query | expected)


FEW = {"text": "provider timeout", "number": "< 5"}
MANY = {"text": "provider timeout", "number": "> 20"}
SURVIVES, DISPROVES = written(MANY, FEW), written(FEW, MANY)


class Shop:
    """Answers every query the same way and notes what the ledger held when it was asked."""

    def __init__(self, ledger):
        self.ledger, self.stored = ledger, []

    async def call_tool(self, tool, arguments):
        self.stored.append(self.ledger.test("a", len(self.stored) + 1))
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=METRICS)], is_error=False)


class Skeptic:
    def __init__(self, *tests):
        self.tests, self.prompts = list(tests), []

    def call(self, messages, tools, tool_choice):
        self.prompts.append(messages[-1]["content"])
        return {"tool_calls": [{"function": {"arguments": self.tests.pop(0)}}]}


@pytest.fixture
def case(tmp_path):
    """A case with an accepted diagnosis, and a function that challenges it."""
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.open_case("a", "orders fail", "test")
    logs, config = "PoolTimeout: no connection", "pool_size: 8, was 10"
    service = {"service": "checkout"}
    ledger.add_evidence("a", "GetLogs", service, Status.DATA, "text", logs)
    ledger.add_evidence("a", "GetConfiguration", service, Status.DATA, "state", config)
    diagnosis = {
        "component": "service/checkout",
        "cause": "pool_too_small",
        "symptom": {"evidence_id": "E1", "quote": logs},
        "state": {"evidence_id": "E2", "quote": config},
    }
    ledger.add_diagnosis("a", 5, json.dumps(diagnosis), "")
    shop = Shop(ledger)
    kinds = dict.fromkeys(("GetLogs", "GetMetrics", "GetConfiguration"), "state")
    system = System(shop, kinds, lambda *_: Status.DATA, live=True)

    def challenge(skeptic):
        return asyncio.run(disprove(Gateway(system, ledger, "a"), ledger, skeptic, ABOUT, []))

    return ledger, shop, challenge


def test_a_diagnosis_is_judged_by_what_the_query_shows(case):
    _, _, challenge = case
    result, reason = challenge(Skeptic(DISPROVES))
    assert (result, reason) == (
        "disproved",
        "E3 fits another explanation: external/provider, slow_response",
    )


def test_what_was_expected_is_stored_before_the_query_runs(case):
    _, shop, challenge = case
    assert challenge(Skeptic(SURVIVES))[0] == "survived"
    assert shop.stored == [SURVIVES]


@pytest.mark.parametrize(
    "unusable",
    [
        written(FEW, FEW),
        written({"text": "provider error"}, {"text": "provider crash"}),
        written({"text": "provider ok"}, {"text": "provider timeout"}),
        written(FEW, MANY, **CITED),
        written(FEW, MANY, tool="Restart"),
        written(FEW, MANY, arguments="checkout"),
        written({"text": "x", "number": "about 5"}, MANY),
        "",
    ],
    ids=["same", "neither", "both", "cited", "unknown tool", "not json", "malformed", "no reply"],
)
def test_an_unusable_test_can_be_replaced_once(case, unusable):
    ledger, _, challenge = case
    skeptic = Skeptic(unusable, DISPROVES)
    assert challenge(skeptic)[0] == "disproved"
    assert ledger.test_result("a", 1)[0] == "not_tested"
    # It isn't told what the first query found, or it could write a test to fit.
    assert "108" not in skeptic.prompts[1]


def test_the_model_sees_what_else_the_agent_read(case):
    ledger, _, challenge = case
    payments = {"service": "payments"}
    for output in ("refund queue empty", "never shown"):
        ledger.add_evidence("a", "GetLogs", payments, Status.DATA, "text", output)
    ledger.add_shown("a", "E3", 0, 18)
    skeptic = Skeptic(SURVIVES)
    challenge(skeptic)
    assert "refund queue empty" in skeptic.prompts[0]
    assert "never shown" not in skeptic.prompts[0]


def test_two_unusable_tests_leave_the_diagnosis_untested(case):
    _, _, challenge = case
    assert challenge(Skeptic("", ""))[0] == "not_tested"


def test_a_rerun_neither_asks_the_model_again_nor_decides_again(case):
    ledger, shop, challenge = case
    ledger.add_test("a", 1, DISPROVES)
    # The process died after writing the test. The rerun has to use it, so no reply is prepared.
    assert challenge(Skeptic())[0] == "disproved"
    assert challenge(Skeptic())[0] == "disproved"
    assert len(shop.stored) == 1
