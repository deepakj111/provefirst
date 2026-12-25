"""The demo shop breaks in the ways it is meant to, and recovers. Needs Docker."""

import sys
from pathlib import Path

import httpx
import psycopg
import pytest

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
