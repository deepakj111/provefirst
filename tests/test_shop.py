"""The demo shop breaks in the ways it is meant to, and recovers. Needs Docker."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import httpx
import psycopg
import pytest
from mcp import Client

from provefirst import actions
from provefirst.ledger import Ledger

sys.path.insert(0, str(Path(__file__).parent.parent / "shop"))
import shop

pytestmark = pytest.mark.docker


@pytest.fixture(scope="module", autouse=True)
def running_shop():
    shop.start()
    yield
    shop.stop()


def test_a_healthy_shop_reports_zero_errors_not_nothing():
    for service, destination in (("checkout", "payments"), ("payments", "provider")):
        for outcome in ("error", "timeout"):
            labels = {"job": service, "destination": destination, "outcome": outcome}
            assert shop.total("outgoing_calls_total", **labels) == 0
    assert shop.total("requests_total", job="inventory") is None


@pytest.mark.parametrize(
    ("service", "good", "bad", "sign"),
    [
        ("checkout", {"release": "1.0"}, {"release": "1.1"}, None),
        ("checkout", {"pool_size": 10}, {"pool_size": 1}, ("checkout", "database", "timeout")),
        ("payments", {"port": 8000}, {"port": 8001}, ("checkout", "payments", "error")),
        (
            "payments",
            {"db_password": "payments-71cc"},
            {"db_password": "payments-9e02"},
            ("payments", "database", "timeout"),
        ),
    ],
    ids=["release", "pool size", "port", "password"],
)
def test_a_bad_configuration_breaks_checkout_until_it_is_restored(service, good, bad, sign):
    shop.deploy(service, **bad)
    if sign:
        job, destination, outcome = sign
        labels = {"job": job, "destination": destination, "outcome": outcome}
        shop.wait_until(lambda: shop.total("outgoing_calls_total", **labels) > 10, 20)
    shop.wait_until(lambda: shop.total("requests_total", job="checkout", outcome="error") > 10, 20)
    shop.deploy(service, **good)
    shop.wait_until(shop.healthy, 30)


def test_a_slow_provider_shows_as_slow_calls_to_it():
    httpx.put(f"{shop.PROVIDER}/delay", json=3).raise_for_status()
    labels = {"job": "payments", "destination": "provider", "outcome": "timeout"}
    shop.wait_until(lambda: shop.total("outgoing_calls_total", **labels) > 10, 20)
    httpx.put(f"{shop.PROVIDER}/delay", json=0.1).raise_for_status()
    shop.wait_until(shop.healthy, 30)


def test_services_cannot_change_their_own_configuration():
    reader = shop.CONFIG_DB.replace("postgres:postgres", "reader:reader")
    with (
        psycopg.connect(reader) as db,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        db.execute("UPDATE current SET revision = 1")


def test_an_approved_restore_repairs_the_shop(tmp_path):
    """The whole path: a proposal, the approval command, and the action server over MCP."""
    reader = shop.CONFIG_DB.replace("postgres:postgres", "reader:reader")
    fixer = shop.CONFIG_DB.replace("postgres:postgres", "fixer:fixer")
    path = tmp_path / "ledger.db"
    shop.deploy("checkout", release="1.1")
    shop.wait_until(lambda: not shop.healthy(), 30)
    ledger = Ledger(path)
    ledger.open_case("a", "orders fail", "test")
    action = actions.propose_restore(ledger, reader, "a", "checkout")

    async def call() -> tuple[dict, str]:
        async with Client("http://127.0.0.1:18100/mcp") as client:
            (tool,) = (await client.list_tools()).tools
            result = await client.call_tool("apply", {"action_id": action.id})
            return tool.input_schema["properties"], result.content[0].text

    environment = os.environ | {"PROVEFIRST_APPROVAL_KEY": "test", "PROVEFIRST_CONFIG_DB": fixer}
    module = [sys.executable, "-m"]
    server = subprocess.Popen(
        [*module, "provefirst.actions", path, "18100"], env=environment, stderr=subprocess.PIPE
    )
    try:
        for line in server.stderr:
            if b"running on" in line:
                break
        parameters, answer = asyncio.run(call())
        assert list(parameters) == ["action_id"]
        assert answer.startswith("not_approved")
        assert not shop.healthy()

        subprocess.run(
            [*module, "provefirst.approval", path, action.id],
            env=environment,
            input=b"yes\n",
            check=True,
        )
        assert asyncio.run(call())[1].startswith("done")
        shop.wait_until(shop.healthy, 30)
    finally:
        server.kill()
        server.wait()
