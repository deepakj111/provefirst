"""The record of each case. Rows are added and never changed."""

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY, symptom TEXT NOT NULL, source TEXT NOT NULL, opened_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence (
    case_id TEXT NOT NULL REFERENCES cases (id), id TEXT NOT NULL,
    tool TEXT NOT NULL, arguments TEXT NOT NULL,
    status TEXT NOT NULL, kind TEXT NOT NULL, output TEXT NOT NULL, collected_at TEXT NOT NULL,
    PRIMARY KEY (case_id, id)
);
CREATE TABLE IF NOT EXISTS shown (
    case_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
    start INTEGER NOT NULL, stop INTEGER NOT NULL, shown_at TEXT NOT NULL,
    FOREIGN KEY (case_id, evidence_id) REFERENCES evidence (case_id, id)
);
CREATE TABLE IF NOT EXISTS diagnoses (
    case_id TEXT NOT NULL REFERENCES cases (id), call INTEGER NOT NULL,
    diagnosis TEXT NOT NULL, problem TEXT NOT NULL, checked_at TEXT NOT NULL,
    PRIMARY KEY (case_id, call)
);
CREATE TABLE IF NOT EXISTS tests (
    case_id TEXT NOT NULL REFERENCES cases (id), attempt INTEGER NOT NULL,
    test TEXT NOT NULL, written_at TEXT NOT NULL,
    PRIMARY KEY (case_id, attempt)
);
CREATE TABLE IF NOT EXISTS test_results (
    case_id TEXT NOT NULL, attempt INTEGER NOT NULL,
    result TEXT NOT NULL, reason TEXT NOT NULL, decided_at TEXT NOT NULL,
    PRIMARY KEY (case_id, attempt), FOREIGN KEY (case_id, attempt) REFERENCES tests
);
CREATE TABLE IF NOT EXISTS closed (
    case_id TEXT PRIMARY KEY REFERENCES cases (id),
    result TEXT NOT NULL, reason TEXT NOT NULL, note TEXT NOT NULL, closed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY, case_id TEXT NOT NULL UNIQUE REFERENCES cases (id),
    kind TEXT NOT NULL, target TEXT NOT NULL,
    current INTEGER NOT NULL, replacement INTEGER NOT NULL, proposed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    action_id TEXT PRIMARY KEY REFERENCES actions (id),
    decision TEXT NOT NULL, who TEXT NOT NULL, expires_at TEXT NOT NULL,
    signature TEXT NOT NULL, decided_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outcomes (
    action_id TEXT NOT NULL REFERENCES actions (id), phase TEXT NOT NULL,
    result TEXT NOT NULL, detail TEXT NOT NULL, at TEXT NOT NULL,
    PRIMARY KEY (action_id, phase)
);
"""
TABLES = (
    *("cases", "evidence", "shown", "diagnoses", "tests", "test_results"),
    *("closed", "actions", "approvals", "outcomes"),
)


class Status(StrEnum):
    DATA = "data"
    EMPTY = "empty"
    NOT_RECORDED = "not recorded"
    ERROR = "error"


@dataclass(frozen=True)
class Evidence:
    id: str
    tool: str
    arguments: dict
    status: Status
    kind: str
    output: str


@dataclass(frozen=True)
class Action:
    """One exact change: replace the current revision of the target with an earlier one."""

    id: str
    case_id: str
    kind: str
    target: str
    current: int
    replacement: int


@dataclass(frozen=True)
class Approval:
    decision: str
    who: str
    expires_at: str
    signature: str


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _canonical(arguments: dict) -> str:
    return json.dumps(arguments, sort_keys=True)


class Ledger:
    def __init__(self, path: Path | str):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)
        for table in TABLES:
            for change in ("UPDATE", "DELETE"):
                self.db.execute(
                    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{change.lower()} BEFORE {change} "
                    f"ON {table} BEGIN SELECT RAISE(ABORT, 'ledger rows are never changed'); END"
                )

    def open_case(self, case_id: str, symptom: str, source: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO cases VALUES (?, ?, ?, ?)", (case_id, symptom, source, _now())
        )

    def symptom(self, case_id: str) -> str:
        return self.db.execute("SELECT symptom FROM cases WHERE id = ?", (case_id,)).fetchone()[0]

    def add_evidence(
        self, case_id: str, tool: str, arguments: dict, status: Status, kind: str, output: str
    ) -> Evidence:
        # The ID is chosen and used in one statement, so two writers can't pick the same one.
        row = self.db.execute(
            "INSERT INTO evidence SELECT ?, 'E' || (COUNT(*) + 1), ?, ?, ?, ?, ?, ? "
            "FROM evidence WHERE case_id = ? RETURNING id",
            (case_id, tool, _canonical(arguments), status, kind, output, _now(), case_id),
        ).fetchone()
        return Evidence(row[0], tool, arguments, status, kind, output)

    def all_evidence(self, case_id: str) -> list[Evidence]:
        rows = self.db.execute(
            "SELECT id, tool, arguments, status, kind, output FROM evidence "
            "WHERE case_id = ? ORDER BY rowid",
            (case_id,),
        )
        return [
            Evidence(id_, tool, json.loads(arguments), Status(status), kind, output)
            for id_, tool, arguments, status, kind, output in rows
        ]

    def evidence(self, case_id: str, evidence_id: str) -> Evidence | None:
        found = (item for item in self.all_evidence(case_id) if item.id == evidence_id)
        return next(found, None)

    def same_call(self, case_id: str, tool: str, arguments: dict) -> Evidence | None:
        for item in self.all_evidence(case_id):
            if item.tool == tool and item.arguments == arguments:
                return item
        return None

    def add_shown(self, case_id: str, evidence_id: str, start: int, stop: int) -> None:
        self.db.execute(
            "INSERT INTO shown VALUES (?, ?, ?, ?, ?)", (case_id, evidence_id, start, stop, _now())
        )

    def shown(self, case_id: str, evidence_id: str) -> list[tuple[int, int]]:
        """The parts of an output the agent has seen, in the order it saw them."""
        return self.db.execute(
            "SELECT start, stop FROM shown WHERE case_id = ? AND evidence_id = ? ORDER BY rowid",
            (case_id, evidence_id),
        ).fetchall()

    # A step that was interrupted runs again. These keep the first row, so it can't count twice.

    def add_diagnosis(self, case_id: str, call: int, diagnosis: str, problem: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO diagnoses VALUES (?, ?, ?, ?, ?)",
            (case_id, call, diagnosis, problem, _now()),
        )

    def diagnoses(self, case_id: str) -> list[tuple[int, str, str]]:
        """Each one submitted: at which call, what it said, and the problem the check found."""
        return self.db.execute(
            "SELECT call, diagnosis, problem FROM diagnoses WHERE case_id = ? ORDER BY call",
            (case_id,),
        ).fetchall()

    def add_test(self, case_id: str, attempt: int, test: str) -> str:
        """Record what a test expects, before it is run."""
        self.db.execute(
            "INSERT OR IGNORE INTO tests VALUES (?, ?, ?, ?)", (case_id, attempt, test, _now())
        )
        return self.test(case_id, attempt)

    def test(self, case_id: str, attempt: int) -> str | None:
        row = self.db.execute(
            "SELECT test FROM tests WHERE case_id = ? AND attempt = ?", (case_id, attempt)
        ).fetchone()
        return row and row[0]

    def add_test_result(self, case_id: str, attempt: int, result: str, reason: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO test_results VALUES (?, ?, ?, ?, ?)",
            (case_id, attempt, result, reason, _now()),
        )

    def test_result(self, case_id: str, attempt: int) -> tuple[str, str] | None:
        return self.db.execute(
            "SELECT result, reason FROM test_results WHERE case_id = ? AND attempt = ?",
            (case_id, attempt),
        ).fetchone()

    def close_case(self, case_id: str, result: str, reason: str, note: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO closed VALUES (?, ?, ?, ?, ?)",
            (case_id, result, reason, note, _now()),
        )

    def closed(self, case_id: str) -> tuple[str, str, str] | None:
        return self.db.execute(
            "SELECT result, reason, note FROM closed WHERE case_id = ?", (case_id,)
        ).fetchone()

    def add_action(self, action: Action) -> Action:
        """Record a proposal. A case has one, so a second is ignored and the first returned."""
        self.db.execute(
            "INSERT OR IGNORE INTO actions VALUES (?, ?, ?, ?, ?, ?, ?)",
            (*vars(action).values(), _now()),
        )
        return self.proposed(action.case_id)

    def proposed(self, case_id: str) -> Action | None:
        return self._action("case_id", case_id)

    def action(self, action_id: str) -> Action | None:
        return self._action("id", action_id)

    def _action(self, column: str, value: str) -> Action | None:
        row = self.db.execute(
            "SELECT id, case_id, kind, target, current, replacement FROM actions "
            f"WHERE {column} = ?",
            (value,),
        ).fetchone()
        return row and Action(*row)

    def add_approval(
        self, action_id: str, decision: str, who: str, expires_at: str, signature: str
    ) -> None:
        self.db.execute(
            "INSERT INTO approvals VALUES (?, ?, ?, ?, ?, ?)",
            (action_id, decision, who, expires_at, signature, _now()),
        )

    def approval(self, action_id: str) -> Approval | None:
        row = self.db.execute(
            "SELECT decision, who, expires_at, signature FROM approvals WHERE action_id = ?",
            (action_id,),
        ).fetchone()
        return row and Approval(*row)

    def add_outcome(self, action_id: str, phase: str, result: str, detail: str) -> tuple[str, str]:
        """Record how a phase went. The first record stands and is returned."""
        self.db.execute(
            "INSERT OR IGNORE INTO outcomes VALUES (?, ?, ?, ?, ?)",
            (action_id, phase, result, detail, _now()),
        )
        return self.outcome(action_id, phase)

    def outcome(self, action_id: str, phase: str) -> tuple[str, str] | None:
        return self.db.execute(
            "SELECT result, detail FROM outcomes WHERE action_id = ? AND phase = ?",
            (action_id, phase),
        ).fetchone()

    def unfinished(self) -> list[str]:
        """Actions that were started and have no recorded end."""
        rows = self.db.execute(
            "SELECT action_id FROM outcomes GROUP BY action_id "
            "HAVING count(*) = 1 AND min(phase) = 'begin'"
        )
        return [action_id for (action_id,) in rows]
