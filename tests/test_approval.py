from dataclasses import replace

import pytest

from provefirst import actions
from provefirst.approval import decide, genuine
from provefirst.ledger import Action, Ledger

KEY = b"only the approver and the action server have this"
NOWHERE = "postgresql://nobody@127.0.0.1:1/none"


@pytest.fixture
def ledger(tmp_path):
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.open_case("a", "orders fail", "test")
    ledger.add_action(Action("A-1", "a", "restore_config", "checkout", 2, 1))
    return ledger


@pytest.mark.parametrize("change", [{"target": "payments"}, {"current": 3}, {"replacement": 2}])
def test_an_approval_covers_one_exact_action(ledger, change):
    decide(ledger, KEY, "A-1", "approved", "test")
    action, approval = ledger.action("A-1"), ledger.approval("A-1")
    assert genuine(KEY, action, approval)
    assert not genuine(KEY, replace(action, **change), approval)


@pytest.mark.parametrize("change", [{"expires_at": "2999-01-01"}, {"who": "someone else"}])
def test_an_approval_cannot_be_edited(ledger, change):
    decide(ledger, KEY, "A-1", "approved", "test")
    assert not genuine(KEY, ledger.action("A-1"), replace(ledger.approval("A-1"), **change))


def test_nothing_is_started_without_an_approval(ledger):
    assert actions.apply(ledger, NOWHERE, KEY, "A-1")[0] == "not_approved"
    assert actions.apply(ledger, NOWHERE, KEY, "A-2")[0] == "not_approved"
    assert ledger.outcome("A-1", "begin") is None


def test_a_rejected_action_is_refused_before_the_target_is_contacted(ledger):
    decide(ledger, KEY, "A-1", "rejected", "test")
    assert actions.apply(ledger, NOWHERE, KEY, "A-1") == ("refused", "rejected by a person")


def test_a_case_has_one_action(ledger):
    second = ledger.add_action(Action("A-2", "a", "restore_config", "payments", 5, 4))
    assert second.id == "A-1"
    assert ledger.action("A-2") is None


def test_unfinished_actions_are_the_ones_with_a_start_and_no_end(ledger):
    assert ledger.unfinished() == []
    ledger.add_outcome("A-1", "begin", "started", "")
    assert ledger.unfinished() == ["A-1"]
    ledger.add_outcome("A-1", "end", "done", "revision 3")
    assert ledger.unfinished() == []
