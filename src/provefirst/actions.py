"""The action server. It has the only login that can change the shop.

It is told an action's ID and nothing else. What to do comes from the ledger, and only if a person
approved exactly that.

Usage: python -m provefirst.actions LEDGER PORT
The key is read from PROVEFIRST_APPROVAL_KEY and the login from PROVEFIRST_CONFIG_DB.
"""

import os
import sys
import uuid

import psycopg
from mcp.server import MCPServer

from provefirst.approval import genuine
from provefirst.ledger import Action, Approval, Ledger


def propose_restore(ledger: Ledger, config_db: str, case_id: str, service: str) -> Action | None:
    """Propose going back to the last good configuration, unless the service already has it."""
    with psycopg.connect(config_db) as db:
        row = db.execute(
            "SELECT c.revision, g.revision FROM current c "
            "JOIN history h USING (service, revision) "
            "JOIN LATERAL (SELECT revision, content FROM history WHERE service = c.service AND good "
            "ORDER BY revision DESC LIMIT 1) g ON g.content <> h.content WHERE c.service = %s",
            (service,),
        ).fetchone()
    if row is None:
        return None
    action_id = f"A-{uuid.uuid4().hex[:12]}"
    return ledger.add_action(Action(action_id, case_id, "restore_config", service, *row))


def apply(ledger: Ledger, config_db: str, key: bytes, action_id: str) -> tuple[str, str]:
    """Carry out an approved action, or find out what became of an earlier attempt."""
    action, approval = ledger.action(action_id), ledger.approval(action_id)
    if action is None or approval is None:
        return "not_approved", ""
    if end := ledger.outcome(action_id, "end"):
        return end
    # Checked on every attempt. The agent can write to the ledger, so a start record proves nothing.
    if not genuine(key, action, approval):
        return ledger.add_outcome(action_id, "end", "refused", "the signature is wrong")
    if approval.decision != "approved":
        return ledger.add_outcome(action_id, "end", "refused", f"{approval.decision} by a person")
    ledger.add_outcome(action_id, "begin", "started", "")
    try:
        result, detail = _restore(config_db, action, approval)
    except psycopg.OperationalError as error:
        # The change may or may not have landed. Another attempt will find out.
        return "unknown", str(error).strip()
    return ledger.add_outcome(action_id, "end", result, detail)


def _restore(config_db: str, action: Action, approval: Approval) -> tuple[str, str]:
    """Restore the approved revision in one transaction, unless that has already happened."""
    with psycopg.connect(config_db, connect_timeout=5, options="-c lock_timeout=10s") as db:
        # The lock waits for an earlier attempt that is still being committed.
        (running,) = db.execute(
            "SELECT revision FROM current WHERE service = %s FOR UPDATE", (action.target,)
        ).fetchone()
        done = db.execute(
            "SELECT revision FROM history WHERE action_id = %s", (action.id,)
        ).fetchone()
        if done:
            return "done", f"revision {done[0]}"
        if running != action.current:
            return "not_applied", f"{action.target} has moved on to revision {running}"
        # clock_timestamp, because now() is when the transaction began, before it waited.
        added = db.execute(
            "INSERT INTO history (service, revision, content, action_id) "
            "SELECT service, %s, content, %s FROM history "
            "WHERE service = %s AND revision = %s AND good AND clock_timestamp() < %s",
            (running + 1, action.id, action.target, action.replacement, approval.expires_at),
        )
        if added.rowcount == 0:
            return "not_applied", "the approval has expired"
        db.execute(
            "UPDATE current SET revision = %s WHERE service = %s", (running + 1, action.target)
        )
    return "done", f"revision {running + 1}"


def main() -> None:
    path, port = sys.argv[1], int(sys.argv[2])
    key = os.environ["PROVEFIRST_APPROVAL_KEY"].encode()
    config_db = os.environ["PROVEFIRST_CONFIG_DB"]
    ledger = Ledger(path)
    for action_id in ledger.unfinished():
        print(action_id, *apply(ledger, config_db, key, action_id), flush=True)

    server = MCPServer("provefirst-actions")

    # Async so that it runs in the thread that opened the ledger.
    @server.tool(name="apply")
    async def apply_tool(action_id: str) -> str:
        """Carry out an action that a person has approved."""
        return ": ".join(apply(ledger, config_db, key, action_id))

    server.run("streamable-http", port=port)


if __name__ == "__main__":
    main()
