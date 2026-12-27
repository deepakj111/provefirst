"""Kill the action server at the worst moments and count what happened to the target. Needs Docker."""

import multiprocessing
import os
import signal
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from psycopg.types.json import Jsonb

from provefirst import actions
from provefirst.approval import decide, sign
from provefirst.gate import changed_at, propose_restore
from provefirst.ledger import Ledger

sys.path.insert(0, str(Path(__file__).parent.parent / "shop"))
import shop

pytestmark = pytest.mark.docker

KEY = b"only the approver and the action server have this"
FIXER = shop.CONFIG_DB.replace("postgres:postgres", "fixer:fixer")
READER = shop.CONFIG_DB.replace("postgres:postgres", "reader:reader")
GOOD, BAD = {"pool_size": 10}, {"pool_size": 1}
processes = multiprocessing.get_context("fork")


@pytest.fixture(scope="module", autouse=True)
def config_db():
    shop.stop()
    shop.compose("up", "--detach", "--wait", "config-db")
    yield
    shop.stop()


@pytest.fixture
def target():
    """A service of its own for each test: revision 1 is good and revision 2 is running."""
    service = f"service-{uuid.uuid4().hex[:8]}"
    with psycopg.connect(shop.CONFIG_DB) as db:
        for revision, content in enumerate((GOOD, BAD), 1):
            db.execute(
                "INSERT INTO history (service, revision, content, good) VALUES (%s, %s, %s, %s)",
                (service, revision, Jsonb(content), revision == 1),
            )
        db.execute("INSERT INTO current VALUES (%s, 2)", (service,))
    return service


@pytest.fixture
def approved(tmp_path, target):
    """The path of a ledger holding one approved action, and the action."""
    path = tmp_path / "ledger.db"
    ledger = Ledger(path)
    ledger.open_case("a", "orders fail", "test")
    action = propose_restore(ledger, READER, "a", target, "pool_size")
    decide(ledger, KEY, action.id, "approved", "test")
    return path, action


def revisions(service):
    """Every configuration the service has been given, oldest first, and the one it runs."""
    with psycopg.connect(shop.CONFIG_DB) as db:
        rows = db.execute(
            "SELECT revision, content FROM history WHERE service = %s ORDER BY revision", (service,)
        ).fetchall()
        (running,) = db.execute(
            "SELECT revision FROM current WHERE service = %s", (service,)
        ).fetchone()
    return [content for _, content in rows], running


def assert_restored_once(path, action):
    assert revisions(action.target) == ([GOOD, BAD, GOOD], 3)
    assert Ledger(path).outcome(action.id, "end") == ("done", "revision 3")


def apply(path, action):
    return actions.apply(Ledger(path), FIXER, KEY, action.id)


def start(function, *args):
    process = processes.Process(target=function, args=args)
    process.start()
    return process


def killed(process):
    process.join(20)
    assert process.exitcode == -signal.SIGKILL


def die(*_):
    os.kill(os.getpid(), signal.SIGKILL)


def apply_and_die(path, action, phase, after):
    """Die just before or after an outcome is written to the ledger."""
    original = Ledger.add_outcome

    def add_outcome(self, action_id, this_phase, *rest):
        if this_phase == phase and not after:
            die()
        written = original(self, action_id, this_phase, *rest)
        if this_phase == phase:
            die()
        return written

    Ledger.add_outcome = add_outcome
    apply(path, action)


def die_before_commit(path, action):
    psycopg.Connection.commit = die
    apply(path, action)


def die_while_committing(path, action):
    """Leave Postgres still committing for a second after the action server is dead."""
    with psycopg.connect(shop.CONFIG_DB) as db:
        db.execute(
            "CREATE OR REPLACE FUNCTION wait() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN PERFORM pg_sleep(1); RETURN NULL; END $$"
        )
        db.execute(
            f"CREATE CONSTRAINT TRIGGER slow_commit AFTER INSERT ON history "
            f"DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.service = '{action.target}') "
            f"EXECUTE FUNCTION wait()"
        )
    server = start(apply, path, action)
    waiting = "SELECT count(*) FROM pg_stat_activity WHERE usename = 'fixer' AND query = 'COMMIT' "
    waiting += "AND wait_event = 'PgSleep'"
    with psycopg.connect(shop.CONFIG_DB, autocommit=True) as db:
        deadline = time.monotonic() + 10
        while not db.execute(waiting).fetchone()[0]:
            assert time.monotonic() < deadline
        os.kill(server.pid, signal.SIGKILL)
        killed(server)
        assert db.execute(waiting).fetchone()[0], "the commit should still be running"
    assert revisions(action.target)[1] == 2


CRASHES = {
    "before the start record": lambda p, a: killed(start(apply_and_die, p, a, "begin", False)),
    "after the start record": lambda p, a: killed(start(apply_and_die, p, a, "begin", True)),
    "before the change is committed": lambda p, a: killed(start(die_before_commit, p, a)),
    "while the change is committed": die_while_committing,
    "after the change": lambda p, a: killed(start(apply_and_die, p, a, "end", False)),
    "after the end record": lambda p, a: killed(start(apply_and_die, p, a, "end", True)),
}


@pytest.fixture(autouse=True)
def no_slow_commits():
    yield
    with psycopg.connect(shop.CONFIG_DB) as db:
        db.execute("DROP TRIGGER IF EXISTS slow_commit ON history")


@pytest.mark.parametrize("crash", CRASHES)
def test_one_retry_after_a_crash(approved, crash):
    CRASHES[crash](*approved)
    assert apply(*approved) == ("done", "revision 3")
    assert_restored_once(*approved)


@pytest.mark.parametrize("crash", CRASHES)
def test_two_retries_at_once_after_a_crash(approved, crash):
    CRASHES[crash](*approved)
    retries = [start(apply, *approved) for _ in range(2)]
    for retry in retries:
        retry.join(20)
        assert retry.exitcode == 0
    assert_restored_once(*approved)


def test_a_restarted_server_finishes_what_it_started(approved):
    path, action = approved
    CRASHES["after the start record"](path, action)
    environment = os.environ | {
        "PROVEFIRST_APPROVAL_KEY": KEY.decode(),
        "PROVEFIRST_CONFIG_DB": FIXER,
    }
    server = subprocess.Popen(
        [sys.executable, "-m", "provefirst.actions", path, "18101"],
        env=environment,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert server.stdout.readline() == f"{action.id} done revision 3\n"
    finally:
        server.kill()
        server.wait()
    assert_restored_once(path, action)


def expired_since(path, action):
    """The same action in another ledger, where its approval has run out."""
    ledger = Ledger(path.with_name("later.db"))
    ledger.open_case(action.case_id, "orders fail", "test")
    ledger.add_action(action)
    decide(ledger, KEY, action.id, "approved", "test", timedelta(seconds=-1))
    return path.with_name("later.db"), action


def test_an_approval_that_expired_after_the_crash_is_not_used(approved):
    CRASHES["after the start record"](*approved)
    later = expired_since(*approved)
    assert apply(*later) == ("not_applied", "the approval has expired")
    assert revisions(approved[1].target) == ([GOOD, BAD], 2)


def test_a_change_that_landed_counts_even_if_the_approval_has_expired_since(approved):
    CRASHES["after the change"](*approved)
    later = expired_since(*approved)
    assert apply(*later) == ("done", "revision 3")
    assert_restored_once(*later)


def test_someone_elses_change_is_left_alone(approved):
    path, action = approved
    CRASHES["after the start record"](path, action)
    shop.deploy(action.target, pool_size=5)
    assert apply(path, action)[0] == "not_applied"
    assert revisions(action.target) == ([GOOD, BAD, {"pool_size": 5}], 3)


def test_a_fix_is_not_repeated_after_someone_changes_it_again(approved):
    path, action = approved
    CRASHES["after the change"](path, action)
    shop.deploy(action.target, pool_size=5)
    assert apply(path, action) == ("done", "revision 3")
    assert revisions(action.target)[1] == 4


def test_an_unreachable_target_is_unknown_and_can_be_tried_again(approved):
    path, action = approved
    nowhere = FIXER.replace("15432", "1")
    assert actions.apply(Ledger(path), nowhere, KEY, action.id)[0] == "unknown"
    assert apply(path, action) == ("done", "revision 3")
    assert_restored_once(path, action)


def test_the_agent_cannot_skip_approval_by_writing_to_the_ledger(tmp_path, target):
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.open_case("a", "orders fail", "test")
    action = propose_restore(ledger, READER, "a", target, "pool_size")
    expires = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
    forged = sign(b"a guess", action, "approved", "test", expires)
    ledger.add_approval(action.id, "approved", "test", expires, forged)
    ledger.add_outcome(action.id, "begin", "started", "")
    assert apply(tmp_path / "ledger.db", action)[0] == "refused"
    assert revisions(target) == ([GOOD, BAD], 2)


def test_a_good_configuration_is_never_replaced(tmp_path, approved):
    path, action = approved
    apply(path, action)
    ledger = Ledger(tmp_path / "second.db")
    ledger.open_case("b", "orders fail", "test")
    assert propose_restore(ledger, READER, "b", action.target, "pool_size") is None


def test_an_unrelated_change_is_not_a_reason_to_restore(tmp_path, target):
    """The pool size changed, so a diagnosis of a wrong port doesn't hold."""
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.open_case("a", "orders fail", "test")
    assert propose_restore(ledger, READER, "a", target, "port") is None


def test_a_setting_is_dated_from_when_it_got_its_present_value(target):
    # The pool goes from 10 to 1 at 10:00, to 10 at 11:00 and to 1 at 12:00. At 13:00 only the port changes.
    later = [({"pool_size": 10}, 11), ({"pool_size": 1}, 12), ({"pool_size": 1, "port": 1}, 13)]
    with psycopg.connect(shop.CONFIG_DB) as db:
        for revision, (content, hour) in enumerate(later, 3):
            db.execute(
                "INSERT INTO history (service, revision, content, changed_at) "
                "VALUES (%s, %s, %s, %s)",
                (target, revision, Jsonb(content), datetime(2026, 1, 1, hour, tzinfo=UTC)),
            )
        db.execute("UPDATE current SET revision = 5 WHERE service = %s", (target,))
    assert changed_at(READER, target, "pool_size").hour == 12
    assert changed_at(READER, target, "port").hour == 13
    assert changed_at(READER, target, "release") is None


def test_the_agent_login_cannot_change_configuration(target):
    with psycopg.connect(READER) as db, pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.execute("UPDATE current SET revision = 1 WHERE service = %s", (target,))


def test_the_fixer_login_cannot_mark_a_configuration_as_good(target):
    with psycopg.connect(FIXER) as db, pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.execute("UPDATE history SET good = true WHERE service = %s", (target,))
