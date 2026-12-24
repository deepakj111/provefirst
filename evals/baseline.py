# /// script
# requires-python = ">=3.11"
# dependencies = ["openai==3.76.1", "pydantic>=2.12,<3", "pyyaml>=6"]
# ///
"""Run the benchmark's own agent on development cases, unchanged apart from its model client.

Its client drops thinking tokens from the usage and turns an API failure into a used-up step. This
one records full usage, and a run that hits an API failure is thrown away so it can be repeated.

Usage: uv run --env-file .env evals/baseline.py startup/1 runtime/40 --max-cost 1
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import openai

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

BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
MODEL = "gemini-3.5-flash-lite"
SETTINGS = {"reasoning_effort": "medium", "max_tokens": 8192}
MAX_STEPS = 20
# Dollars per million tokens, standard tier, read on 24 December 2026. Flex is half.
INPUT, CACHED_INPUT, OUTPUT = 0.30, 0.03, 2.50


def cost_of(usage: dict, tier: str) -> float:
    prompt = usage["prompt_tokens"]
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    # Everything that isn't input is billed as output, including thinking tokens.
    output = usage["total_tokens"] - prompt
    dollars = ((prompt - cached) * INPUT + cached * CACHED_INPUT + output * OUTPUT) / 1e6
    return dollars / 2 if tier == "flex" else dollars


class Model(ModelRunner):
    """The benchmark's client, with usage recorded to a file and a limit on spending."""

    def __init__(self, tier: str, max_cost: float, log: Path):
        self.client = openai.OpenAI(
            base_url=BASE_URL, api_key=os.environ["GEMINI_API_KEY"], timeout=900, max_retries=8
        )
        self.tier, self.max_cost, self.log = tier, max_cost, log
        self.spent = 0.0

    def start(self, case: str) -> None:
        self.case, self.calls, self.stopped = case, [], None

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
                service_tier=self.tier,
                **SETTINGS,
            )
        except openai.APIError as error:
            self.stopped = f"{type(error).__name__}: {error}"
            raise
        usage = response.usage.model_dump()
        tier = response.service_tier or self.tier
        call = {
            "case": self.case,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "model": response.model,
            "tier": tier,
            "finish_reason": response.choices[0].finish_reason if response.choices else None,
            "seconds": round(time.perf_counter() - started, 2),
            "cost": cost_of(usage, tier),
            "usage": usage,
        }
        self.spent += call["cost"]
        self.calls.append(call)
        with self.log.open("a") as log:
            log.write(json.dumps(call) + "\n")
        return {
            "text": self._extract_text(response),
            "latency": call["seconds"],
            "input_tokens": usage["prompt_tokens"],
            "output_tokens": usage["total_tokens"] - usage["prompt_tokens"],
        }


def diagnose(case: str, model: Model) -> dict:
    path = BENCH / "benchmark/trainticket" / case
    category, number = case.split("/")
    symptom = json.loads((path / "metadata.json").read_text())["query"]
    registry = build_tool_registry(
        create_k8s_tools(str(path), system="train-ticket", fault_category=category)
    )
    state = init_case_state(
        case_id=number,
        system_name="trainticket",
        max_steps=MAX_STEPS,
        # Same wording as the benchmark's run.py.
        question=(
            "The Kubernetes environment in namespace `train-ticket` is experiencing a fault. "
            f"A high-level symptom has been reported: '{symptom}'. "
            "Diagnose the root cause of this incident."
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
        f"{len(calls)} model calls, {tokens:,} tokens, ${sum(c['cost'] for c in calls):.4f}, "
        f"{sum(c['seconds'] for c in calls):.0f}s"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="+", help="for example startup/1")
    parser.add_argument("--run", type=int, default=1, help="repeat number")
    parser.add_argument("--tier", choices=["default", "flex"], default="default")
    parser.add_argument(
        "--max-cost", type=float, required=True, help="stop after this many dollars"
    )
    args = parser.parse_args()

    allowed = json.loads((ROOT / "evals/split.json").read_text())["development"]
    if refused := set(args.cases) - set(allowed):
        parser.error(f"not development cases: {', '.join(sorted(refused))}")

    out = ROOT / "runs/baseline" / f"run-{args.run}"
    out.mkdir(parents=True, exist_ok=True)
    model = Model(args.tier, args.max_cost, out / "calls.jsonl")
    for case in args.cases:
        category, number = case.split("/")
        folder = out / category / number
        if not (folder / f"{number}.json").exists():
            model.start(case)
            trace = diagnose(case, model)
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
