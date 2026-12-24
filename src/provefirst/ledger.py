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
"""
TABLES = ("cases", "evidence", "shown")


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
        self.db.execute("INSERT INTO cases VALUES (?, ?, ?, ?)", (case_id, symptom, source, _now()))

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

    def _evidence(self, where: str, values: tuple) -> Evidence | None:
        row = self.db.execute(
            f"SELECT id, tool, arguments, status, kind, output FROM evidence WHERE {where}", values
        ).fetchone()
        if row is None:
            return None
        id_, tool, arguments, status, kind, output = row
        return Evidence(id_, tool, json.loads(arguments), Status(status), kind, output)

    def evidence(self, case_id: str, evidence_id: str) -> Evidence | None:
        return self._evidence("case_id = ? AND id = ?", (case_id, evidence_id))

    def same_call(self, case_id: str, tool: str, arguments: dict) -> Evidence | None:
        return self._evidence(
            "case_id = ? AND tool = ? AND arguments = ?", (case_id, tool, _canonical(arguments))
        )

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
