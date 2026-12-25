"""The course of a case. LangGraph saves progress after each step; the ledger holds the facts."""

import asyncio
import json
import operator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from mcp import Client
from pydantic import BaseModel, Field, ValidationError

from provefirst.checks import Diagnosis, quote_check
from provefirst.gateway import Gateway
from provefirst.handover import write_note
from provefirst.ledger import Ledger
from provefirst.model import Model
from provefirst.snapshot import Snapshot

MAX_CALLS = 20
PROMPT = Path(__file__).with_name("investigator.md").read_text()
READ = "read_evidence"
SUBMIT = "submit_diagnosis"


@dataclass(frozen=True)
class Case:
    id: str
    symptom: str
    components: str
    causes: str
    source: str


class Read(BaseModel):
    evidence_id: str
    offset: int = Field(default=0, ge=0, description="Character to start from")
    find: str = Field(default="", description="Jump to the next place this text appears")


class Progress(TypedDict):
    messages: Annotated[list[dict], operator.add]
    calls: Annotated[int, operator.add]
    # Empty while investigating, then the closing result and reason.
    outcome: tuple[str, str] | None


def _function(name: str, description: str, parameters: dict) -> dict:
    function = {"name": name, "description": description, "parameters": parameters}
    return {"type": "function", "function": function}


OWN_TOOLS = [
    _function(READ, "Show more of a result you already have.", Read.model_json_schema()),
    _function(SUBMIT, "Give your diagnosis.", Diagnosis.model_json_schema()),
]


def _judge(
    ledger: Ledger, case_id: str, arguments: dict, call: int
) -> tuple[str, tuple[str, str] | None]:
    """Check a submission. Returns the reply to the model and the outcome, if it is final."""
    diagnosis = Diagnosis.model_validate(arguments)
    problem = quote_check(ledger, case_id, diagnosis)
    ledger.add_diagnosis(case_id, call, diagnosis.model_dump_json(), problem)
    # Compared by call number, so a submission that is checked again after a crash is still the first.
    first = ledger.diagnoses(case_id)[0][0] == call
    if problem and first and call < MAX_CALLS:
        return f"Not accepted. {problem}. You can correct this once.", None
    if problem:
        return "Closed.", ("handed_over", "quote check failed")
    missing = [role for role in ("symptom", "state") if getattr(diagnosis, role) is None]
    if missing:
        return "Closed.", ("handed_over", f"no {' or '.join(missing)} evidence")
    return "Closed.", ("diagnosed", "both quotes were found in the evidence")


def build(
    gateway: Gateway, ledger: Ledger, model: Model, tools: list[dict], case_id: str, saver
) -> CompiledStateGraph:
    async def think(progress: Progress) -> dict:
        last = progress["calls"] >= MAX_CALLS - 1
        choice = {"type": "function", "function": {"name": SUBMIT}} if last else "required"
        message = await asyncio.to_thread(
            model.call, progress["messages"], tools=tools, tool_choice=choice
        )
        if message.get("tool_calls"):
            return {"messages": [message]}
        # Sometimes the model garbles a call. It costs one, as it does for the baseline.
        nudge = {"role": "user", "content": "That wasn't a usable tool call. Try again."}
        out = progress["calls"] + 1 >= MAX_CALLS
        outcome = ("handed_over", "limit reached") if out else None
        return {"messages": [nudge], "calls": 1, "outcome": outcome}

    async def run(request: dict, call: int) -> tuple[str, tuple[str, str] | None]:
        name = request["function"]["name"]
        try:
            arguments = json.loads(request["function"]["arguments"] or "{}")
            if not isinstance(arguments, dict):
                return "The arguments must be a JSON object.", None
            if name == SUBMIT:
                return _judge(ledger, case_id, arguments, call)
            if name == READ:
                return gateway.read(**Read.model_validate(arguments).model_dump()), None
        except (json.JSONDecodeError, ValidationError) as error:
            return f"The arguments don't fit {name}. {error}", None
        return await gateway.call(name, arguments), None

    async def act(progress: Progress) -> dict:
        calls, outcome, replies = progress["calls"], None, []
        for request in progress["messages"][-1]["tool_calls"]:
            reply = "Not run. The last call is kept for your diagnosis."
            submitting = request["function"]["name"] == SUBMIT
            if not outcome and calls < (MAX_CALLS if submitting else MAX_CALLS - 1):
                calls += 1
                reply, outcome = await run(request, calls)
                reply += f"\n\nCalls left: {MAX_CALLS - calls}"
            replies.append({"role": "tool", "tool_call_id": request["id"], "content": reply})
        # Told to submit and called something else. That uses up the last call.
        calls = max(calls, progress["calls"] + 1)
        if calls >= MAX_CALLS and not outcome:
            outcome = ("handed_over", "limit reached")
        return {"messages": replies, "calls": calls - progress["calls"], "outcome": outcome}

    # Async like the others: LangGraph runs plain functions in a thread SQLite won't accept.
    async def close(progress: Progress) -> dict:
        result, reason = progress["outcome"]
        ledger.close_case(case_id, result, reason, write_note(ledger, case_id, result, reason))
        return {}

    def after_thinking(progress: Progress) -> str:
        if progress["outcome"]:
            return "close"
        return "act" if progress["messages"][-1].get("tool_calls") else "think"

    graph = StateGraph(Progress)
    graph.add_node("think", think)
    graph.add_node("act", act)
    graph.add_node("close", close)
    graph.add_edge(START, "think")
    graph.add_conditional_edges("think", after_thinking, ["think", "act", "close"])
    graph.add_conditional_edges("act", lambda p: "close" if p["outcome"] else "think")
    graph.add_edge("close", END)
    return graph.compile(checkpointer=saver)


async def investigate(
    case: Case, client: Client, snapshot: Snapshot, ledger: Ledger, model: Model, saver
) -> tuple[str, str, str]:
    """Run a case to its end, or carry on from where an earlier run stopped."""
    ledger.open_case(case.id, case.symptom, case.source)
    listed = (await client.list_tools()).tools
    tools = [_function(t.name, t.description or "", t.input_schema) for t in listed] + OWN_TOOLS
    gateway = Gateway(client, ledger, case.id, snapshot)
    app = build(gateway, ledger, model, tools, case.id, saver)
    config = {"configurable": {"thread_id": case.id}, "recursion_limit": 3 * MAX_CALLS}

    start = None
    if not (await app.aget_state(config)).values:
        prompt = PROMPT.format(components=case.components, causes=case.causes)
        opening = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": case.symptom},
        ]
        start = {"messages": opening, "calls": 0, "outcome": None}
    if ledger.closed(case.id) is None:
        await app.ainvoke(start, config, durability="sync")
    return ledger.closed(case.id)
