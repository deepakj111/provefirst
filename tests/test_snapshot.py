import json

import pytest

from provefirst.ledger import Status
from provefirst.snapshot import Snapshot

PODS = "NAME                      READY   STATUS    RESTARTS   AGE\n"


def listing(resource, namespace, **format):
    query = {"resource_type": resource, "name": "", "namespace": namespace, **format}
    return "GetResources:" + json.dumps(query, separators=(",", ":"))


SNAPSHOT = Snapshot(
    cache={
        "collection_timestamp": "2026-01-01",
        listing("pods", "kube-system"): PODS
        + "coredns-5d78c9869d-abcde   1/1   Running   0   9d\n",
        listing("pods", "train-ticket"): PODS + "ts-user-service-1   1/1   Running   0   9d\n",
        listing("networkpolicies", "train-ticket"): "",
        listing("nodes", ""): "NAME     STATUS\nmaster   Ready\n",
        listing("events", "train-ticket"): "LAST SEEN   TYPE   REASON\n4m   Warning   Failed\n",
    },
    logs={"ts-user-service": []},
)
NONE = "No resources found in {} namespace."
NOT_FOUND = 'Error from server (NotFound): pods "{}" not found in namespace "{}"'


@pytest.mark.parametrize(
    ("arguments", "text", "expected"),
    [
        # Recorded, and nothing was there.
        (("networkpolicies", "train-ticket"), NONE.format("train-ticket"), Status.EMPTY),
        # Same text, but nobody recorded that namespace.
        (("deployments", "kube-system"), NONE.format("kube-system"), Status.NOT_RECORDED),
        (("namespaces", None), "No namespaces found.", Status.NOT_RECORDED),
        # The pod list proves this one is absent.
        (("pods", "train-ticket", "ts-x"), NOT_FOUND.format("ts-x", "train-ticket"), Status.EMPTY),
        (("pod", "train-ticket", "ts-x"), NOT_FOUND.format("ts-x", "train-ticket"), Status.EMPTY),
        # The pod list shows this one exists, so the "not found" is false.
        (
            ("pods", "kube-system", "coredns-5d78c9869d-abcde"),
            NOT_FOUND.format("coredns-5d78c9869d-abcde", "kube-system"),
            Status.NOT_RECORDED,
        ),
        # Cluster resources are recorded without a namespace, whatever the agent passes.
        (
            ("nodes", "train-ticket", "worker-9"),
            'Error from server (NotFound): nodes "worker-9" not found',
            Status.EMPTY,
        ),
        # An event listing has no name column, so it can't show that a name is absent.
        (
            ("events", "train-ticket", "x"),
            NOT_FOUND.format("x", "train-ticket"),
            Status.NOT_RECORDED,
        ),
    ],
)
def test_absence_counts_only_if_the_listing_was_recorded(arguments, text, expected):
    query = dict(zip(("resource_type", "namespace", "name"), arguments, strict=False))
    assert SNAPSHOT.status(query, text, failed=False) is expected


def test_listing_recorded_in_another_format_does_not_count():
    query = {"resource_type": "pods", "namespace": "kube-system", "output_wide": True}
    assert SNAPSHOT.status(query, NONE.format("kube-system"), failed=False) is Status.NOT_RECORDED


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Connection failed", Status.NOT_RECORDED),
        ("=== Service ts-x:80 Connectivity test report ===\nConnection Failed", Status.DATA),
        ("Error: YAML configuration for 'ts-x' is not recorded.", Status.NOT_RECORDED),
        (" Error: Dependencies for 'ts-x' not recorded in trace data.", Status.NOT_RECORDED),
        ("Error: Unknown resource type 'widget'", Status.ERROR),
        ("No error logs found for ts-x in train-ticket namespace.", Status.EMPTY),
        ('{"app": ["Error: Error from server (BadRequest): container is waiting"]}', Status.DATA),
    ],
)
def test_result_text_is_classified(text, expected):
    assert SNAPSHOT.status({"service_name": "ts-x"}, text, failed=False) is expected


def test_missing_logs_differ_from_a_quiet_service():
    text = "No recent logs found for {} in train-ticket namespace."
    quiet, unknown = "ts-user-service", "ts-x"
    assert SNAPSHOT.status({"service_name": quiet}, text.format(quiet), False) is Status.EMPTY
    assert SNAPSHOT.status({"service_name": unknown}, text.format(unknown), False) is (
        Status.NOT_RECORDED
    )
