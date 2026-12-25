import pytest

from provefirst.checks import Diagnosis, quote_check
from provefirst.ledger import Ledger, Status

LISTING = "NAME          READY\nts-order-7c9f  0/1\nts-seat-1a2b   1/1\n"
YAML = (
    'env:\n  - name: PORT\n    value: "3307"\nreplicas: 0\n' + "x" * 100 + "\nimage: ts-order:2.1\n"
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
    ],
)
def test_bad_state_quotes_are_refused(ledger, state, problem):
    assert problem in check(ledger, state)


def test_a_longer_name_is_a_different_component(ledger):
    assert "about ts-ord" in check(ledger, ("E3", "ts-order-7c9f 0/1"), component="app/ts-ord")


def test_one_quote_cannot_be_both_symptom_and_state(ledger):
    assert "the same quote" in check(ledger, ("E2", "replicas: 0"), symptom=("E2", "replicas: 0"))
