import pytest

from provefirst.checks import Diagnosis, quote_check
from provefirst.ledger import Ledger, Status

SECRET = "kind: Secret\nPORT: MzMwNw==\n"
LISTING = "NAME          READY\nts-order-7c9f  0/1\nts-seat-1a2b   1/1\n"
YAML = (
    'env:\n  - name: PORT\n    value: "3307"\nreplicas: 0\nsecretRef: orders-db\n'
    + "x" * 100
    + "\nimage: ts-order:2.1\n"
)


@pytest.fixture
def ledger(tmp_path):
    ledger = Ledger(tmp_path / "ledger.db")
    for case in ("a", "b"):
        ledger.open_case(case, "slow", "test")
    rows = [
        (
            "GetRecentLogs",
            {"service_name": "ts-order"},
            Status.DATA,
            "text",
            "Connection refused\n",
        ),
        ("GetAppYAML", {"app_name": "ts-order"}, Status.DATA, "state", YAML),
        ("GetResources", {"resource_type": "pods"}, Status.DATA, "state", LISTING),
        ("DescribeResource", {"name": "ts-order"}, Status.NOT_RECORDED, "state", "not found here"),
        *(
            ("GetResources", {"resource_type": kind, "name": name}, Status.DATA, "state", SECRET)
            for kind, name in (
                ("secrets", "orders-db"),
                ("secrets", "seat-db"),
                ("secrets", "orders-db-old"),
                ("services", "orders-db"),
            )
        ),
    ]
    for row in rows:
        evidence = ledger.add_evidence("a", *row)
        ledger.add_shown("a", evidence.id, 0, min(80, len(evidence.output)))
    ledger.add_evidence("b", "GetAppYAML", {}, Status.DATA, "state", "only in case b")
    return ledger


def check(ledger, state, component="app/ts-order", symptom=("E1", "Connection refused")):
    def citation(pair):
        return pair and {"evidence_id": pair[0], "quote": pair[1]}

    return quote_check(
        ledger,
        "a",
        Diagnosis(component=component, cause="c", symptom=citation(symptom), state=citation(state)),
    )


@pytest.mark.parametrize(
    "state",
    [
        ("E2", "replicas: 0"),
        ("E2", 'name:  PORT\\n    value: \\"3307\\"'),
        ("E3", "ts-order-7c9f  0/1"),
        ("E5", "PORT: MzMwNw=="),
        None,
    ],
)
def test_real_quotes_pass(ledger, state):
    assert check(ledger, state) == ""


@pytest.mark.parametrize(
    ("state", "problem"),
    [
        (("E2", "replicas: 5"), "isn't in the part"),
        (("E2", "image: ts-order:2.1"), "isn't in the part"),
        (("E2", "ts-order"), "too short"),
        (("E9", "replicas: 0"), "no evidence called E9"),
        (("E4", "not found here"), "not recorded"),
        (("E1", "Connection refused"), "not a reading of state"),
        (("E3", "ts-seat-1a2b 1/1"), "doesn't say that this is about ts-order"),
        # Two secrets the component doesn't use, and something that isn't a secret.
        (("E6", "PORT: MzMwNw=="), "doesn't say that this is about ts-order"),
        (("E7", "PORT: MzMwNw=="), "doesn't say that this is about ts-order"),
        (("E8", "PORT: MzMwNw=="), "doesn't say that this is about ts-order"),
    ],
)
def test_bad_state_quotes_are_refused(ledger, state, problem):
    assert problem in check(ledger, state)


def test_a_secret_counts_only_if_the_agent_saw_that_it_is_used(tmp_path):
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.open_case("a", "slow", "test")
    ledger.add_evidence("a", "GetRecentLogs", {}, Status.DATA, "text", "Connection refused")
    ledger.add_shown("a", "E1", 0, 80)
    ledger.add_evidence("a", "GetAppYAML", {"app_name": "ts-order"}, Status.DATA, "state", YAML)
    query = {"resource_type": "secrets", "name": "orders-db"}
    ledger.add_evidence("a", "GetResources", query, Status.DATA, "state", SECRET)
    ledger.add_shown("a", "E3", 0, 80)
    assert "about ts-order" in check(ledger, ("E3", "PORT: MzMwNw=="))
    ledger.add_shown("a", "E2", 0, 80)
    assert check(ledger, ("E3", "PORT: MzMwNw==")) == ""


def test_a_longer_name_is_a_different_component(ledger):
    assert "about ts-ord" in check(ledger, ("E3", "ts-order-7c9f 0/1"), component="app/ts-ord")


def test_one_quote_cannot_be_both_symptom_and_state(ledger):
    assert "the same quote" in check(ledger, ("E2", "replicas: 0"), symptom=("E2", "replicas: 0"))
