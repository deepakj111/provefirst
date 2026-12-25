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
CREATE TABLE IF NOT EXISTS closed (
    case_id TEXT PRIMARY KEY REFERENCES cases (id),
    result TEXT NOT NULL, reason TEXT NOT NULL, note TEXT NOT NULL, closed_at TEXT NOT NULL
);
"""
TABLES = ("cases", "evidence", "shown", "diagnoses", "closed")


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

    def close_case(self, case_id: str, result: str, reason: str, note: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO closed VALUES (?, ?, ?, ?, ?)",
            (case_id, result, reason, note, _now()),
        )

    def closed(self, case_id: str) -> tuple[str, str, str] | None:
        return self.db.execute(
            "SELECT result, reason, note FROM closed WHERE case_id = ?", (case_id,)
        ).fetchone()
