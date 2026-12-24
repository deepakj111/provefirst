"""Checks against the real Cloud-OpsBench tool server. Needs the checkout in bench/."""

import asyncio
import re
from pathlib import Path

import pytest

from provefirst.gateway import KINDS, Gateway
from provefirst.ledger import Ledger, Status
from provefirst.snapshot import Snapshot

BENCH = Path(__file__).parent.parent / "bench"
CASE = BENCH / "benchmark/trainticket/startup/1"
pytestmark = pytest.mark.skipif(not CASE.exists(), reason="needs the benchmark in bench/")

CALLS = [
    ("GetResources", {"resource_type": "pods", "namespace": "train-ticket"}, Status.DATA),
    ("GetResources", {"resource_type": "jobs", "namespace": "train-ticket"}, Status.EMPTY),
    (
        "GetResources",
        {"resource_type": "deployments", "namespace": "kube-system"},
        Status.NOT_RECORDED,
    ),
    ("GetResources", {"resource_type": "namespaces"}, Status.NOT_RECORDED),
    ("GetResources", {"resource_type": "widgets", "namespace": "train-ticket"}, Status.ERROR),
    ("GetResources", {"resource_type": "pods"}, Status.ERROR),
    (
        "DescribeResource",
        {"resource_type": "secrets", "name": "no-such-secret", "namespace": "train-ticket"},
        Status.EMPTY,
    ),
    ("GetAppYAML", {"app_name": "ts-assurance-service"}, Status.DATA),
    (
        "CheckServiceConnectivity",
        {"service_name": "ts-assurance-service", "port": 1, "namespace": "train-ticket"},
        Status.NOT_RECORDED,
    ),
    (
        "CheckServiceConnectivity",
        {"service_name": "ts-assurance-service", "port": 18888, "namespace": "train-ticket"},
        Status.DATA,
    ),
    ("GetAlerts", {}, Status.DATA),
]


@pytest.fixture
def replies(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(BENCH))
    monkeypatch.setenv("CLOUDOPSBENCH_CASE_PATH", str(CASE))
    monkeypatch.setenv("CLOUDOPSBENCH_SYSTEM", "train-ticket")
    monkeypatch.setenv("CLOUDOPSBENCH_FAULT_CATEGORY", "unknown")
    monkeypatch.setenv("CLOUDOPSBENCH_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    from cloudopsbench_mcp.server import CloudOpsMCP, ServerSettings
    from mcp import Client

    ledger = Ledger(tmp_path / "ledger.db")
    ledger.open_case("a", "slow", "test")

    def run(calls):
        async def go():
            async with Client(CloudOpsMCP(ServerSettings.from_env()).server) as client:
                gate = Gateway(client, ledger, "a", Snapshot.load(CASE))
                tools = {tool.name for tool in (await client.list_tools()).tools}
                return gate, tools, [await gate.call(tool, query) for tool, query in calls]

        return asyncio.run(go())

    return run


def test_statuses_match_the_real_server(replies):
    gate, tools, _ = replies([(tool, query) for tool, query, _ in CALLS])
    assert tools == set(KINDS)
    for n, (tool, query, expected) in enumerate(CALLS, 1):
        found = gate.ledger.evidence("a", f"E{n}")
        assert found.status is expected, (tool, query, found.output[:200])


def test_a_listed_pod_is_never_reported_missing(replies):
    listing = {"resource_type": "pods", "namespace": "kube-system"}
    gate, _, _ = replies([("GetResources", listing)])
    pods = re.findall(r"^(\S+)", gate.ledger.evidence("a", "E1").output, re.MULTILINE)[1:]
    assert pods
    queries = [("DescribeResource", {**listing, "name": pod}) for pod in pods]
    _, _, answers = replies(queries)
    assert all("[not recorded]" in answer for answer in answers)
