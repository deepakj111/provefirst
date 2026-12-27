"""The flow with a scripted model and source, including processes killed at the worst moments."""

import asyncio
import json
import multiprocessing
import os
import signal
from types import SimpleNamespace

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from provefirst import graph
from provefirst.gate import Live
from provefirst.gateway import System
from provefirst.graph import Case, investigate
from provefirst.ledger import Ledger
from provefirst.snapshot import KINDS, Snapshot

CASE = Case("a", "orders fail", "app/ts-order", "bad_port", "test", "a shop")
YAML = "kind: Deployment\nport: 3307\n"
LOGS = ("GetRecentLogs", {"service_name": "ts-order"})
CONFIG = ("GetAppYAML", {"app_name": "ts-order"})


def submit(state="port: 3307"):
    return (
        "submit_diagnosis",
        {
            "component": "app/ts-order",
            "cause": "bad_port",
            "symptom": {"evidence_id": "E1", "quote": "Connection refused"},
            "state": state and {"evidence_id": "E2", "quote": state},
        },
    )


# The first submission has an invented quote.
SCRIPT = [LOGS, CONFIG, submit("port: 9999"), submit()]


def message(*calls):
    return {
        "role": "assistant",
        "tool_calls": [
            {
                "id": f"{n}",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": given if isinstance(given, str) else json.dumps(given),
                },
            }
            for n, (name, given) in enumerate(calls)
        ],
    }


class Model:
    """Replies from a script, by how far the conversation has got. Logs every call to a file."""

    def __init__(self, folder, script, test=None):
        self.log, self.script, self.test = folder / "model.txt", script, test
        self.choices = []

    def call(self, messages, tools, tool_choice):
        if tool_choice != "required" and tool_choice["function"]["name"] == "submit_test":
            return message(("submit_test", self.test))
        turn = sum(message["role"] != "tool" for message in messages[2:])
        with self.log.open("a") as log:
            log.write(f"{turn}\n")
        self.choices.append(tool_choice)
        step = self.script[min(turn, len(self.script) - 1)]
        return step if isinstance(step, dict) else message(step)


class Source:
    async def list_tools(self):
        return SimpleNamespace(tools=[])

    async def call_tool(self, tool, arguments):
        text = YAML if tool == "GetAppYAML" else "Connection refused\n"
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], is_error=False)


def run(folder, script, live=None, test=None):
    async def go():
        async with AsyncSqliteSaver.from_conn_string(str(folder / "progress.db")) as saver:
            ledger = Ledger(folder / "ledger.db")
            model = Model(folder, script, test)
            system = System(Source(), KINDS, Snapshot({}, {}).status, live=False)
            closed = await investigate(CASE, system, ledger, model, saver, live)
            return closed, ledger, model

    return asyncio.run(go())


def test_an_invented_quote_can_be_corrected_once(tmp_path):
    (result, _, note), ledger, _ = run(tmp_path, SCRIPT)
    assert result == "diagnosed"
    assert [call for call, _, _ in ledger.diagnoses("a")] == [3, 4]
    assert "Diagnosis: app/ts-order, bad_port" in note
    assert "E2 GetAppYAML(ts-order): data" in note


def test_a_second_bad_quote_goes_to_a_person(tmp_path):
    (result, reason, note), _, _ = run(tmp_path, [LOGS, CONFIG, submit("port: 9999")])
    assert (result, reason) == ("handed_over", "quote check failed")
    assert "Best guess, not confirmed" in note
    assert "the quote isn't in the part of E2" in note


def test_missing_evidence_goes_to_a_person(tmp_path):
    (result, reason, _), _, _ = run(tmp_path, [LOGS, CONFIG, submit(None)])
    assert (result, reason) == ("handed_over", "no state evidence")


def test_the_last_call_is_kept_for_a_diagnosis(tmp_path):
    script = [message(LOGS, CONFIG), *[message(*[LOGS] * 4)] * 5, submit(None)]
    (result, reason, _), ledger, model = run(tmp_path, script)
    assert (result, reason) == ("handed_over", "no state evidence")
    assert [call for call, _, _ in ledger.diagnoses("a")] == [graph.MAX_CALLS]
    assert model.choices[-2] == "required"
    assert model.choices[-1]["function"]["name"] == "submit_diagnosis"


@pytest.mark.parametrize("reply", [LOGS, {"role": "assistant", "content": "Let me think."}])
def test_a_case_without_a_diagnosis_still_closes(tmp_path, reply):
    (result, reason, note), _, model = run(tmp_path, [reply])
    assert (result, reason) == ("handed_over", "limit reached")
    assert len(model.choices) == graph.MAX_CALLS
    assert "No diagnosis was reached." in note


@pytest.mark.parametrize(
    "bad",
    [
        {"role": "assistant", "content": "I think it's the port."},
        message(("read_evidence", "{not json")),
        message(("read_evidence", "[1]")),
        message(("read_evidence", {"offset": -5})),
        message(("read_evidence", {"evidence_id": "E1", "offset": 10**9})),
        message(("submit_diagnosis", {"component": "ts-order"})),
        message(("DeletePod", {"name": "ts-order"})),
    ],
)
def test_a_bad_call_costs_one_call_and_nothing_else(tmp_path, bad):
    (result, _, _), ledger, _ = run(tmp_path, [LOGS, CONFIG, bad, submit()])
    assert result == "diagnosed"
    assert len(ledger.diagnoses("a")) == 1


def _run_and_die(folder, target, method, nth, after):
    """Run the case in this process and kill it at the nth use of a method."""
    owner = {"model": Model, "source": Source, "ledger": Ledger}[target]
    original, uses = getattr(owner, method), 0

    def die(*args, **kwargs):
        nonlocal uses
        uses += 1
        if uses < nth:
            return original(*args, **kwargs)
        if after:
            original(*args, **kwargs)
        os.kill(os.getpid(), signal.SIGKILL)

    setattr(owner, method, die)
    run(folder, SCRIPT)


@pytest.mark.parametrize(
    ("target", "method", "nth", "after", "repeated"),
    [
        ("model", "call", 1, True, [0]),
        ("model", "call", 3, True, [2]),
        ("source", "call_tool", 2, False, []),
        ("ledger", "add_evidence", 2, True, []),
        ("ledger", "add_diagnosis", 1, True, []),
        ("ledger", "close_case", 1, False, []),
        ("ledger", "close_case", 1, True, []),
    ],
)
def test_a_killed_case_resumes_without_repeating_work(
    tmp_path, target, method, nth, after, repeated
):
    child = multiprocessing.get_context("fork").Process(
        target=_run_and_die, args=(tmp_path, target, method, nth, after)
    )
    child.start()
    child.join(60)
    assert child.exitcode == -signal.SIGKILL

    (result, _, _), ledger, model = run(tmp_path, SCRIPT)
    assert result == "diagnosed"
    assert [call for call, _, _ in ledger.diagnoses("a")] == [3, 4]
    assert [item.tool for item in ledger.all_evidence("a")] == ["GetRecentLogs", "GetAppYAML"]
    # Only a model call that hadn't been saved is paid for twice.
    turns = [int(line) for line in model.log.read_text().split()]
    assert sorted(turns) == sorted([0, 1, 2, 3, *repeated])


NOWHERE = Live("postgresql://127.0.0.1:1/none", "http://127.0.0.1:1", "requests_total")


def disproof(right, rival):
    return {
        "rival": "app/ts-payment, slow",
        "tool": "GetErrorLogs",
        "arguments": "{}",
        "if_right": {"text": right},
        "if_rival": {"text": rival},
    }


def test_a_cause_without_a_listed_fix_goes_to_a_person(tmp_path):
    # Nothing is reachable and no test is scripted, so this also shows that neither is needed to decide.
    (result, reason, _), ledger, _ = run(tmp_path, SCRIPT, NOWHERE)
    assert (result, reason) == ("handed_over", "no listed fix for bad_port")
    assert ledger.proposed("a") is None


def test_a_disproved_diagnosis_never_becomes_a_proposal(tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "refusal", lambda *_: "")
    test = disproof("timed out", "Connection refused")
    (result, reason, note), _, _ = run(tmp_path, SCRIPT, NOWHERE, test)
    assert result == "handed_over"
    assert reason == "disproved: E3 fits another explanation: app/ts-payment, slow"
    assert "Best guess, not confirmed" in note
