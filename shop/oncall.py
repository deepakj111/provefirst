"""Investigate the running shop and propose a fix. Run it again once the fix is approved to apply it.

Everything about a case is kept in runs/shop/CASE. Uses the Google Cloud sign-in from
`gcloud auth application-default login`, and the action server on port 18100.

Usage: uv run shop/oncall.py CASE --max-cost 0.10
"""

import argparse
import asyncio
import sys
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from mcp import Client, StdioServerParameters

from provefirst.gate import Live
from provefirst.gateway import System
from provefirst.graph import Case, investigate
from provefirst.ledger import Ledger, Status
from provefirst.model import Model, SpendingLimitReached

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import shop

READER = shop.CONFIG_DB.replace("postgres:postgres", "reader:reader")
LIVE = Live(READER, shop.PROMETHEUS, 'requests_total{job="checkout"}')
ACTIONS = "http://127.0.0.1:18100/mcp"
TOOLS = StdioServerParameters(command=sys.executable, args=[str(HERE / "tools.py")])
KINDS = {"GetConfiguration": "state", "GetMetrics": "metric", "GetLogs": "text"}
SYMPTOM = "Customers say that placing an order fails. It worked earlier today."
COMPONENTS = """\
service/checkout: takes orders, stores them and has them paid
service/payments: called by checkout, charges orders through the payment provider
database/shop-db: used by checkout and payments
external/provider: the payment provider, run by another company"""
CAUSES = """\
incorrect_release (service): the running release has a defect
wrong_port (service): it listens on a port its callers don't use
pool_too_small (service): too few database connections for its traffic
wrong_password (service): the database refuses its login
slow_response (service, database, external): it answers too slowly
unresponsive (service, database, external): it has stopped answering"""


def status(arguments: dict, text: str, failed: bool) -> Status:
    if failed:
        return Status.ERROR
    if text.startswith("Not recorded"):
        return Status.NOT_RECORDED
    return Status.EMPTY if text == "No log lines." else Status.DATA


async def run(name: str, folder: Path, model: Model) -> tuple[str, str, str]:
    case = Case(name, SYMPTOM, COMPONENTS, CAUSES, "demo shop", "a small web shop")
    async with (
        AsyncSqliteSaver.from_conn_string(str(folder / "progress.db")) as saver,
        Client(TOOLS) as client,
    ):
        system = System(client, KINDS, status, live=True)
        return await investigate(case, system, Ledger(folder / "ledger.db"), model, saver, LIVE)


async def apply(action_id: str) -> str:
    async with Client(ACTIONS) as client:
        result = await client.call_tool("apply", {"action_id": action_id})
        return result.content[0].text


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("case", help="a name for this incident")
    parser.add_argument("--max-cost", type=float, required=True, help="dollars")
    args = parser.parse_args()
    folder = HERE.parent / "runs/shop" / args.case
    folder.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(folder / "ledger.db")

    model = Model(args.max_cost)
    try:
        result, detail, note = asyncio.run(run(args.case, folder, model))
    except SpendingLimitReached:
        sys.exit("Spending limit reached. Run it again to continue.")
    print(f"{note}\n\nspent this time: ${model.spent:.4f}")
    if result != "proposed":
        return
    if ledger.approval(detail) is None:
        print(f"To decide: uv run python -m provefirst.approval {folder / 'ledger.db'} {detail}")
        return
    answer = asyncio.run(apply(detail))
    print(f"The action server says: {answer}")
    # An unknown outcome leaves the case open, so running this again finds out.
    if not answer.startswith("unknown"):
        applied = answer.startswith("done")
        ledger.close_case(args.case, "fix_applied" if applied else "handed_over", answer, note)


if __name__ == "__main__":
    main()
