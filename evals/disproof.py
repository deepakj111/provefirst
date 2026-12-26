"""Try the disproof test on diagnoses the agent has already had accepted on development cases.

It is kept only if it stops more wrong diagnoses than right ones. Works on copies of the ledgers in
runs/agent, and saves its own in runs/disproof.

Usage: uv run evals/disproof.py --run 1 --max-cost 0.50
"""

import argparse
import asyncio
import json
import sqlite3
from collections import Counter
from pathlib import Path

from agent import BENCH, ROOT, load_case, serve
from mcp import Client

from provefirst.checks import Diagnosis
from provefirst.disproof import disprove
from provefirst.gateway import Gateway, System
from provefirst.ledger import Ledger
from provefirst.model import Model, SpendingLimitReached
from provefirst.snapshot import KINDS, Snapshot


def copy(source: Path, target: Path) -> Ledger:
    if not target.exists():
        with sqlite3.connect(source) as old, sqlite3.connect(target) as new:
            old.backup(new)
    return Ledger(target)


def is_right(name: str, ledger: Ledger) -> bool:
    label = json.loads((BENCH / "process-label/trainticket" / name / "milestone.json").read_text())
    diagnosis = Diagnosis.model_validate_json(ledger.diagnoses(name)[-1][1])
    truth = label["result"]
    return (diagnosis.component, diagnosis.cause) == (truth["fault_object"], truth["root_cause"])


async def challenge(name: str, folder: Path, ledger: Ledger, model: Model) -> tuple[str, str]:
    case = load_case(name)
    about = {"system": case.system, "components": case.components, "causes": case.causes}
    snapshot = Snapshot.load(BENCH / "benchmark/trainticket" / name)
    async with Client(serve(name, folder).server) as client:
        tools = [
            {
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.input_schema,
                }
            }
            for t in (await client.list_tools()).tools
        ]
        gateway = Gateway(System(client, KINDS, snapshot.status, live=False), ledger, name)
        return await disprove(gateway, ledger, model, about, tools)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=int, required=True, help="which run of the agent")
    parser.add_argument("--max-cost", type=float, required=True, help="dollars")
    args = parser.parse_args()
    model, totals = Model(args.max_cost), Counter()
    for name in json.loads((ROOT / "evals/split.json").read_text())["development"]:
        source = ROOT / f"runs/agent/run-{args.run}" / name / "ledger.db"
        folder = ROOT / f"runs/disproof/run-{args.run}" / name
        folder.mkdir(parents=True, exist_ok=True)
        ledger = copy(source, folder / "ledger.db")
        if ledger.closed(name)[0] != "diagnosed":
            continue
        try:
            result, reason = asyncio.run(challenge(name, folder, ledger, model))
        except SpendingLimitReached:
            print("spending limit reached, run it again to continue")
            break
        answer = "right" if is_right(name, ledger) else "wrong"
        totals[answer, result] += 1
        print(f"{name:16} {answer:6} {result:11} {' '.join(reason.split())[:200]}", flush=True)
    for (answer, result), count in sorted(totals.items()):
        print(f"{answer} {result}: {count}")
    print(f"spent this time: ${model.spent:.4f}")


if __name__ == "__main__":
    main()
