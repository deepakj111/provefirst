"""Whether requests kept working after a change. The queries are tested on the shop, with Docker."""

import json
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from provefirst import gate
from provefirst.gate import Live, longest_run, refusal
from provefirst.ledger import Ledger, Status


@pytest.mark.parametrize(
    ("samples", "longest"),
    [
        ([], 0),
        ([(50, 0)], 0),
        ([(0, 0), (40, 0), (80, 0), (120, 0)], 120),
        # What was counted before the first sample says nothing about the time since.
        ([(500, 9), (540, 9)], 40),
        ([(0, 0), (60, 0), (100, 1), (160, 1)], 60),
        ([(0, 0), (60, 0), (5, 0), (45, 0)], 60),
        ([(90, 0), (90, 40), (90, 80)], 0),
    ],
    ids=["none", "one", "all well", "old counts", "a failure", "a restart", "only failures"],
)
def test_the_longest_run_without_a_failure(samples, longest):
    assert longest_run(samples) == longest


@pytest.fixture
def check(tmp_path, monkeypatch):
    """A case that blames checkout's pool, checked against a Prometheus that gives a fixed answer."""
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.open_case("a", "orders fail", "test")
    citation = {"evidence_id": "E1", "quote": "x"}
    diagnosis = {"component": "service/checkout", "cause": "pool_too_small"}
    diagnosis |= {"symptom": citation, "state": citation}
    ledger.add_diagnosis("a", 1, json.dumps(diagnosis), "")
    monkeypatch.setattr(gate, "changed_at", lambda *_: datetime.now(UTC) - timedelta(minutes=2))
    answers = []

    class Prometheus(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"data": {"result": answers}}).encode())

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Prometheus)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def run(address=f"http://127.0.0.1:{server.server_port}", **counts):
        now = time.time()
        for outcome, values in counts.items():
            values = [[now + n, str(value)] for n, value in enumerate(values)]
            answers.append({"metric": {"outcome": outcome}, "values": values})
        reason = refusal(ledger, Live("", address, "requests_total"), "a")
        return reason, ledger.all_evidence("a")[-1].status

    yield run
    server.shutdown()
    server.server_close()


def test_a_change_that_worked_for_a_while_is_not_undone(check):
    reason, _ = check(ok=[0, 60, 120, 120], error=[0, 0, 0, 40])
    assert reason.startswith("120 requests in a row succeeded after pool_size of checkout changed")


def test_a_change_that_failed_from_the_start_can_be_undone(check):
    assert check(ok=[0, 30, 50], error=[0, 5, 40]) == ("", Status.DATA)


def test_no_metrics_and_no_answer_are_not_taken_as_failure(check):
    reason, status = check()
    assert (reason, status) == (
        "there is no record of requests after pool_size changed",
        Status.NOT_RECORDED,
    )
    reason, status = check("http://127.0.0.1:1")
    assert (reason, status) == (
        "it couldn't be checked whether requests worked after pool_size changed",
        Status.ERROR,
    )
