"""Run ProveFirst's agent on development cases of the benchmark.

A run that was stopped carries on where it left off. Each case gets a folder under runs/agent with its
ledger, saved progress, spans and hand-over note.

Uses the Google Cloud sign-in from `gcloud auth application-default login`.

Usage: uv run evals/agent.py startup/1 runtime/40 --max-cost 1
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from mcp import Client
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

from provefirst.checks import Diagnosis
from provefirst.gateway import System
from provefirst.graph import Case, investigate
from provefirst.ledger import Ledger
from provefirst.model import Model, SpendingLimitReached
from provefirst.snapshot import KINDS, Snapshot

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "bench"
sys.path.insert(0, str(BENCH))

from agents.cloudops_agent.runtime.contracts import (
    SYSTEM_VALID_NAMESPACES,
    SYSTEM_VALID_SERVICES,
    VALID_NODES,
    root_cause_list_str,
)
from cloudopsbench_mcp.server import CloudOpsMCP, ServerSettings


def load_case(name: str) -> Case:
    """Everything the agent is told. The case's name gives away the kind of fault, so it stays out."""
    metadata = json.loads((BENCH / "benchmark/trainticket" / name / "metadata.json").read_text())
    components = [
        *(f"app/{service}" for service in SYSTEM_VALID_SERVICES["train-ticket"]),
        *(f"node/{node}" for node in VALID_NODES),
        *(f"namespace/{namespace}" for namespace in SYSTEM_VALID_NAMESPACES["train-ticket"]),
    ]
    return Case(
        id=name,
        symptom=metadata["query"],
        components="\n".join(components),
        causes=root_cause_list_str.strip(),
        source="Cloud-OpsBench",
        system="a Kubernetes system",
    )


def serve(name: str, folder: Path) -> CloudOpsMCP:
    settings = ServerSettings(
        case_path=BENCH / "benchmark/trainticket" / name,
        fault_category="unknown",
        trace_path=folder / "tools.jsonl",
        run_id="run",
        system="train-ticket",
    )
    return CloudOpsMCP(settings)


async def run(name: str, folder: Path, model: Model) -> bool:
    """True if the case was closed, false if the spending limit stopped it."""
    snapshot = Snapshot.load(BENCH / "benchmark/trainticket" / name)
    ledger = Ledger(folder / "ledger.db")
    async with (
        AsyncSqliteSaver.from_conn_string(str(folder / "progress.db")) as saver,
        Client(serve(name, folder).server) as client,
    ):
        system = System(client, KINDS, snapshot.status, live=False)
        try:
            _, _, note = await investigate(load_case(name), system, ledger, model, saver)
        except SpendingLimitReached:
            return False
    (folder / "note.txt").write_text(note + "\n")
    return True


def report(name: str, folder: Path) -> None:
    label = json.loads((BENCH / "process-label/trainticket" / name / "milestone.json").read_text())
    truth = (label["result"]["fault_object"], label["result"]["root_cause"])
    ledger = Ledger(folder / "ledger.db")
    result, reason, _ = ledger.closed(name)
    submitted = [Diagnosis.model_validate_json(text) for _, text, _ in ledger.diagnoses(name)]
    answer = "none"
    if submitted:
        answer = "right" if (submitted[-1].component, submitted[-1].cause) == truth else "wrong"
    spans = [json.loads(line) for line in (folder / "spans.jsonl").read_text().splitlines()]
    calls = [span["attributes"] for span in spans if span["name"] == "model_call"]
    calls = [call for call in calls if "provefirst.cost" in call]
    tokens = sum(c["gen_ai.usage.input_tokens"] + c["gen_ai.usage.output_tokens"] for c in calls)
    print(
        f"{name:16} {answer:6} {result:12} {reason} | {len(submitted)} submitted, "
        f"{len(calls)} model calls, {tokens:,} tokens, "
        f"${sum(call['provefirst.cost'] for call in calls):.4f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="+", help="for example startup/1")
    parser.add_argument("--run", type=int, default=1, help="repeat number")
    parser.add_argument(
        "--max-cost", type=float, required=True, help="stop after this many dollars"
    )
    args = parser.parse_args()

    allowed = json.loads((ROOT / "evals/split.json").read_text())["development"]
    if refused := set(args.cases) - set(allowed):
        parser.error(f"not development cases: {', '.join(sorted(refused))}")

    exporter = ConsoleSpanExporter(formatter=lambda span: span.to_json(indent=None) + "\n")
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)

    model = Model(args.max_cost)
    for name in args.cases:
        folder = ROOT / "runs/agent" / f"run-{args.run}" / name
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "spans.jsonl").open("a") as exporter.out:
            closed = asyncio.run(run(name, folder, model))
        if closed:
            report(name, folder)
        else:
            print(f"{name:16} spending limit reached, run it again to continue")
    print(f"spent this time: ${model.spent:.4f}")


if __name__ == "__main__":
    main()
