"""Run the benchmark's own agent on development cases, with two repairs.

Its client drops thinking tokens from the usage and turns an API failure into a used-up step. This
one records full usage, and a run that hits an API failure is thrown away so it can be repeated.

It also asks for tool calls written as plain text, which this model rarely gets right. Here the same
tools are offered as function calls, and each call is written out as the text the benchmark expects.
--text-calls turns that repair off.

--may-decline is a control. The agent can say it found no evidence, which counts as handing the case
over. Nothing checks what it says. It shows how much of ProveFirst's result needs evidence rules.

Uses the Google Cloud sign-in from `gcloud auth application-default login`.

Usage: uv run evals/baseline.py startup/1 runtime/40 --max-cost 1
"""

import argparse
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import openai

from provefirst.model import MODEL, SETTINGS, connect, cost_of

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "bench"
sys.path.insert(0, str(BENCH / "agents/cloudops_agent"))

from evaluation import evaluate_case
from harness.context import ContextBuilder
from harness.harness import CloudOpsHarness
from runtime.contracts import build_expected_output
from runtime.core import OutputParser, ToolExecutor, init_case_state
from runtime.llm import ModelRunner
from tools.cloudops import (
    build_tool_registry,
    create_k8s_tools,
    render_tools_description,
)

MAX_STEPS = 20
# Close to what ProveFirst's prompt says about leaving a quote out.
DECLINE = (
    "Always give your best guess. If you didn't find direct evidence of the cause, set evidence_found "
    "to false and the case goes to a person along with your guess. That is better than an answer the "
    "evidence doesn't support."
)


class Model(ModelRunner):
    """The benchmark's client, with usage recorded to a file and a limit on spending."""

    def __init__(self, max_cost: float, log: Path):
        self.client = connect()
        self.max_cost, self.log = max_cost, log
        self.spent = 0.0

    def start(self, case: str, tools: list[dict] | None) -> None:
        self.case, self.calls, self.stopped = case, [], None
        self.tool_settings = {"tools": tools, "tool_choice": "required"} if tools else {}

    def generate(self, prompt: str) -> dict:
        if self.spent >= self.max_cost:
            self.stopped = f"spending limit of ${self.max_cost} reached"
        if self.stopped:
            raise RuntimeError(self.stopped)
        started = time.perf_counter()
        try:
            response = self.client.chat.completions.create(
                model=MODEL,
                messages=[{"role": "user", "content": prompt}],
                **SETTINGS,
                **self.tool_settings,
            )
        except openai.APIError as error:
            self.stopped = f"{type(error).__name__}: {error}"
            raise
        usage = response.usage.model_dump()
        call = {
            "case": self.case,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "model": response.model,
            "finish_reason": response.choices[0].finish_reason if response.choices else None,
            "seconds": round(time.perf_counter() - started, 2),
            "cost": cost_of(usage),
            "usage": usage,
        }
        self.spent += call["cost"]
        self.calls.append(call)
        with self.log.open("a") as log:
            log.write(json.dumps(call) + "\n")
        message = response.choices[0].message if response.choices else None
        called = message and message.tool_calls
        return {
            "text": as_text(message) if called else self._extract_text(response),
            "latency": call["seconds"],
            "input_tokens": usage["prompt_tokens"],
            "output_tokens": usage["total_tokens"] - usage["prompt_tokens"],
        }


def function_tools(registry: dict, may_decline: bool) -> list[dict]:
    """The benchmark's tools and its Submit action, described as functions."""
    prediction = {
        "type": "object",
        "properties": {
            "rank": {"type": "integer"},
            "fault_object": {"type": "string"},
            "root_cause": {"type": "string"},
        },
        "required": ["rank", "fault_object", "root_cause"],
    }
    submit = {
        "type": "object",
        "properties": {
            "key_evidence_summary": {"type": "string"},
            "top_3_predictions": {"type": "array", "items": prediction},
        },
        "required": ["key_evidence_summary", "top_3_predictions"],
    }
    if may_decline:
        submit["properties"]["evidence_found"] = {"type": "boolean"}
        submit["required"].append("evidence_found")
    functions = [("Submit", "Submit the final diagnosis.", submit)]
    for tool in registry.values():
        schema = tool.args_schema.model_json_schema() if tool.args_schema else {"type": "object"}
        functions.append((tool.name, tool.description, schema))
    return [
        {"type": "function", "function": {"name": name, "description": text, "parameters": schema}}
        for name, text, schema in functions
    ]


def as_text(message) -> str:
    """The first function call, in the benchmark's text format."""
    call = message.tool_calls[0].function
    thought = " ".join((message.content or "").split())
    return f"Thought: {thought}\nAction: {call.name}\nAction Input: {call.arguments}"


def diagnose(case: str, model: Model, text_calls: bool, may_decline: bool) -> dict:
    path = BENCH / "benchmark/trainticket" / case
    category, number = case.split("/")
    symptom = json.loads((path / "metadata.json").read_text())["query"]
    registry = build_tool_registry(
        create_k8s_tools(str(path), system="train-ticket", fault_category=category)
    )
    model.start(case, None if text_calls else function_tools(registry, may_decline))
    state = init_case_state(
        case_id=number,
        system_name="trainticket",
        max_steps=MAX_STEPS,
        # Same wording as the benchmark's run.py.
        question=(
            "The Kubernetes environment in namespace `train-ticket` is experiencing a fault. "
            f"A high-level symptom has been reported: '{symptom}'. "
            "Diagnose the root cause of this incident." + (f" {DECLINE}" if may_decline else "")
        ),
    )
    harness = CloudOpsHarness(
        context_builder=ContextBuilder(
            tools_description=render_tools_description(registry),
            expected_output=build_expected_output("train-ticket"),
        ),
        model_runner=model,
        output_parser=OutputParser(),
        tool_executor=ToolExecutor(registry),
        trace_logger=SimpleNamespace(save_case_state=lambda state: None),
    )
    return harness.run_case(state).to_dict()


def report(case: str, out: Path) -> None:
    category, number = case.split("/")
    labels = BENCH / "process-label/trainticket" / category
    scored = evaluate_case(number, labels, out / category)["metrics"]
    calls = json.loads((out / category / number / "calls.json").read_text())
    tokens = sum(call["usage"]["total_tokens"] for call in calls)
    print(
        f"{case:16} {'right' if scored['JRA'] else 'wrong':6} "
        f"component {scored['CA']:.0f} cause {scored['FA']:.0f} | "
        f"{scored['invalid_actions']:.0f} of {len(calls)} replies unusable, "
        f"{tokens:,} tokens, ${sum(c['cost'] for c in calls):.4f}, "
        f"{sum(c['seconds'] for c in calls):.0f}s"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="+", help="for example startup/1")
    parser.add_argument("--run", type=int, default=1, help="repeat number")
    parser.add_argument(
        "--max-cost", type=float, required=True, help="stop after this many dollars"
    )
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--text-calls", action="store_true")
    variant.add_argument("--may-decline", action="store_true")
    args = parser.parse_args()

    allowed = json.loads((ROOT / "evals/split.json").read_text())["development"]
    if refused := set(args.cases) - set(allowed):
        parser.error(f"not development cases: {', '.join(sorted(refused))}")

    name = "baseline"
    if args.text_calls or args.may_decline:
        name += "-text-calls" if args.text_calls else "-may-decline"
    out = ROOT / "runs" / name / f"run-{args.run}"
    out.mkdir(parents=True, exist_ok=True)
    model = Model(args.max_cost, out / "calls.jsonl")
    for case in args.cases:
        category, number = case.split("/")
        folder = out / category / number
        if not (folder / f"{number}.json").exists():
            trace = diagnose(case, model, args.text_calls, args.may_decline)
            if model.stopped:
                print(f"{case:16} not saved, run it again: {model.stopped}")
                continue
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "calls.json").write_text(json.dumps(model.calls, indent=1))
            (folder / f"{number}.json").write_text(json.dumps(trace, indent=1))
        report(case, out)
    print(f"spent this time: ${model.spent:.4f}")


if __name__ == "__main__":
    main()
