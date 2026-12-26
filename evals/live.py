"""Break the running shop in five ways, let the agent investigate, and apply what it proposes.

Every failure starts from a clean shop. A script approves the fixes. Each case keeps its ledger and note
in runs/live/run-N.

Usage: uv run evals/live.py --max-cost 0.25
"""

import argparse
import asyncio
import json
import secrets
import sys
import time
from pathlib import Path

import httpx

from provefirst import actions
from provefirst.approval import decide
from provefirst.checks import Diagnosis
from provefirst.ledger import Ledger
from provefirst.model import Model, SpendingLimitReached

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "shop"))
import oncall

import shop

FIXER = shop.CONFIG_DB.replace("postgres:postgres", "fixer:fixer")
# What is broken, and the right component and cause. The agent sees neither these nor the names.
FAILURES = {
    "release": (
        lambda: shop.deploy("checkout", release="1.1"),
        ("service/checkout", "incorrect_release"),
    ),
    "port": (lambda: shop.deploy("payments", port=8001), ("service/payments", "wrong_port")),
    "pool": (lambda: shop.deploy("checkout", pool_size=1), ("service/checkout", "pool_too_small")),
    "password": (
        lambda: shop.deploy("payments", db_password="payments-9e02"),
        ("service/payments", "wrong_password"),
    ),
    "provider": (
        lambda: httpx.put(f"{shop.PROVIDER}/delay", json=3).raise_for_status(),
        ("external/provider", "slow_response"),
    ),
}


def run(name: str, folder: Path, model: Model) -> dict:
    inject, truth = FAILURES[name]
    shop.start()
    inject()
    shop.wait_until(lambda: not shop.healthy(), 60)
    # Long enough for the failure to fill most of what GetMetrics looks back on.
    time.sleep(20)

    spent, started = model.spent, time.monotonic()
    result, detail, note = asyncio.run(oncall.run("incident", folder, model))
    row = {"failure": name, "result": result, "reason": detail}
    row |= {"cost": round(model.spent - spent, 4), "seconds": round(time.monotonic() - started)}
    (folder / "note.txt").write_text(note + "\n")

    ledger = Ledger(folder / "ledger.db")
    submitted = [Diagnosis.model_validate_json(text) for _, text, _ in ledger.diagnoses("incident")]
    if submitted:
        row["answer"] = f"{submitted[-1].component} {submitted[-1].cause}"
        row["right"] = (submitted[-1].component, submitted[-1].cause) == truth
    if result == "proposed":
        key = secrets.token_bytes()
        decide(ledger, key, detail, "approved", "script")
        row["fix"] = ": ".join(actions.apply(ledger, FIXER, key, detail))
        try:
            shop.wait_until(shop.healthy, 90)
            row["recovered"] = True
        except TimeoutError:
            row["recovered"] = False
    return row


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("failures", nargs="*", default=list(FAILURES))
    parser.add_argument("--run", type=int, default=1, help="repeat number")
    parser.add_argument("--max-cost", type=float, required=True, help="dollars, for all of them")
    args = parser.parse_args()
    model = Model(args.max_cost)
    try:
        for name in args.failures:
            folder = ROOT / f"runs/live/run-{args.run}" / name
            # Carrying on with an earlier case would mix evidence from two different shops.
            folder.mkdir(parents=True, exist_ok=False)
            print(json.dumps(run(name, folder, model)), flush=True)
    except SpendingLimitReached:
        print("spending limit reached")
    finally:
        shop.stop()
        print(f"spent: ${model.spent:.4f}")


if __name__ == "__main__":
    main()
