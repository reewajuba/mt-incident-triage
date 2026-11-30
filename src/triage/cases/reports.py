"""The Report store: approved Reports, searchable by their words (SQLite FTS5, tier 3).

Reports cite customer data, so the database lives outside the repo
(~/.triage/reports.db), readable by the owner only.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

REPORTS_DB = Path.home() / ".triage" / "reports.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY,
    case_id TEXT NOT NULL,
    created TEXT NOT NULL,
    title TEXT NOT NULL,
    gap TEXT NOT NULL,
    root_cause TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS reports_fts USING fts5(
    title, gap, root_cause, body, content='reports', content_rowid='id'
);
"""


@dataclass(frozen=True)
class Report:
    """One approved Report."""

    case_id: str
    title: str
    gap: str  # e.g. "BEACON_SENT missing after DISPATCH_INBOUND"; "" when none
    root_cause: str  # the Hypothesis checking confirmed, or "" when none was
    body: str  # the whole Report, markdown
    created: str = ""


class ReportStore:
    """Approved Reports in SQLite, with a full-text index over title, Gap, cause and body."""

    def __init__(self, path: Path = REPORTS_DB) -> None:
        """Open (or create) the store.

        @param path - The database file
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.executescript(_SCHEMA)
        path.chmod(0o600)

    def save(self, report: Report) -> int:
        """Store an approved Report.

        @param report - The Report
        @returns Its id in the store
        """
        created = report.created or datetime.now(UTC).isoformat(timespec="seconds")
        with self._db:
            cur = self._db.execute(
                "INSERT INTO reports (case_id, created, title, gap, root_cause, body) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (report.case_id, created, report.title, report.gap, report.root_cause, report.body),
            )
            rowid = cur.lastrowid
            assert rowid is not None
            self._db.execute(
                "INSERT INTO reports_fts (rowid, title, gap, root_cause, body) "
                "VALUES (?, ?, ?, ?, ?)",
                (rowid, report.title, report.gap, report.root_cause, report.body),
            )
        return rowid

    def search(self, text: str, *, limit: int = 5) -> list[Report]:
        """Reports sharing words with `text`, best match first (BM25).

        @param text - Words of the new Case: Gap, trigger code, headlines
        @param limit - Most Reports returned
        @returns The Reports; empty when none shares a word
        """
        # Each word is quoted: FTS5 reads "B-2" or "NOT" as query syntax otherwise.
        words = [w.replace('"', '""') for w in text.split() if w.strip('"')]
        if not words:
            return []
        query = " OR ".join(f'"{w}"' for w in words)
        rows = self._db.execute(
            "SELECT r.case_id, r.title, r.gap, r.root_cause, r.body, r.created "
            "FROM reports_fts JOIN reports r ON r.id = reports_fts.rowid "
            "WHERE reports_fts MATCH ? ORDER BY bm25(reports_fts) LIMIT ?",
            (query, limit),
        ).fetchall()
        return [
            Report(case_id=c, title=t, gap=g, root_cause=rc, body=b, created=cr)
            for c, t, g, rc, b, cr in rows
        ]

    def close(self) -> None:
        """Close the database."""
        self._db.close()
