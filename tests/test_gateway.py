import asyncio
from types import SimpleNamespace

import pytest

from provefirst.gateway import EXCERPT, Gateway, System
from provefirst.ledger import Ledger
from provefirst.snapshot import KINDS, Snapshot


class Source:
    """Stands in for the MCP client and counts the calls that reach it."""

    def __init__(self, text):
        self.text, self.calls = text, 0

    async def call_tool(self, tool, arguments):
        self.calls += 1
        part = SimpleNamespace(type="text", text=self.text)
        return SimpleNamespace(content=[part], is_error=False)


@pytest.fixture
def gateway(tmp_path):
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.open_case("a", "slow", "test")

    def make(text, live=False):
        return Gateway(System(Source(text), KINDS, Snapshot({}, {}).status, live), ledger, "a")

    return make


def test_unlisted_tool_never_reaches_the_source(gateway):
    gate = gateway("done")
    assert "Unknown tool" in asyncio.run(gate.call("DeletePod", {"name": "x"}))
    assert gate.system.client.calls == 0


def test_repeated_query_returns_the_same_evidence(gateway):
    gate = gateway("cpu high")
    first = asyncio.run(gate.call("GetAlerts", {}))
    assert asyncio.run(gate.call("GetAlerts", {})) == first == "E1 [data]\ncpu high"
    assert gate.system.client.calls == 1


def test_unrecorded_query_hides_the_misleading_text_and_shows_nothing(gateway):
    gate = gateway("Connection failed")
    query = {"service_name": "ts-x", "port": 80, "namespace": "train-ticket"}
    reply = asyncio.run(gate.call("CheckServiceConnectivity", query))
    assert reply.startswith("E1 [not recorded]")
    assert "Connection failed" not in reply
    assert gate.ledger.shown("a", "E1") == []
    assert "no readable evidence" in gate.read("E1")


def test_only_the_parts_shown_are_recorded_as_seen(gateway):
    gate = gateway("a" * EXCERPT * 2 + "\nBack-off restarting failed container\n" + "b" * EXCERPT)
    first = asyncio.run(gate.call("GetAlerts", {}))
    assert "Back-off" not in first
    assert "Back-off" in gate.read("E1", find="back-OFF")
    start = EXCERPT * 2 + 1
    assert gate.ledger.shown("a", "E1") == [(0, EXCERPT), (start, start + EXCERPT)]
    assert "is not in E1" in gate.read("E1", find="OOMKilled")


def test_a_live_system_is_read_again_each_time(gateway):
    gateway = gateway("NAME", live=True)
    first, second = (asyncio.run(gateway.call("GetAlerts", {})) for _ in range(2))
    assert first.startswith("E1") and second.startswith("E2")
