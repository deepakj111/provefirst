"""A person's decision on one exact action, signed with a key the agent doesn't have.

Usage: python -m provefirst.approval LEDGER ACTION_ID
The key is read from PROVEFIRST_APPROVAL_KEY.
"""

import getpass
import hashlib
import hmac
import json
import os
import sys
from datetime import UTC, datetime, timedelta

from provefirst.handover import write_note
from provefirst.ledger import Action, Approval, Ledger

VALID_FOR = timedelta(minutes=10)


def sign(key: bytes, action: Action, decision: str, who: str, expires_at: str) -> str:
    signed = json.dumps([vars(action), decision, who, expires_at], sort_keys=True)
    return hmac.new(key, signed.encode(), hashlib.sha256).hexdigest()


def genuine(key: bytes, action: Action, approval: Approval) -> bool:
    expected = sign(key, action, approval.decision, approval.who, approval.expires_at)
    return hmac.compare_digest(expected, approval.signature)


def decide(
    ledger: Ledger,
    key: bytes,
    action_id: str,
    decision: str,
    who: str,
    valid_for: timedelta = VALID_FOR,
) -> None:
    expires_at = (datetime.now(UTC) + valid_for).isoformat()
    signature = sign(key, ledger.action(action_id), decision, who, expires_at)
    ledger.add_approval(action_id, decision, who, expires_at, signature)


def main() -> None:
    ledger, action_id = Ledger(sys.argv[1]), sys.argv[2]
    key = os.environ["PROVEFIRST_APPROVAL_KEY"].encode()
    action = ledger.action(action_id)
    if action is None:
        sys.exit(f"There is no action {action_id}.")
    print(
        f"Restore {action.target} from revision {action.current} to the configuration of "
        f"revision {action.replacement}, which was marked good."
    )
    note = write_note(ledger, action.case_id, "proposed", f"restore {action.target}")
    # A log line can hold control codes that would rewrite what the approver has just read.
    note = "".join(c for c in note if c.isprintable() or c == "\n")
    print(f"\nThe agent's case for it, quoting text from the system:\n\n{note}\n")
    minutes = int(VALID_FOR.total_seconds() // 60)
    answer = input(f"Type yes to approve this for the next {minutes} minutes: ")
    decision = "approved" if answer.strip().lower() == "yes" else "rejected"
    decide(ledger, key, action_id, decision, getpass.getuser())
    print(decision)


if __name__ == "__main__":
    main()
