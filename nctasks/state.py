"""SQLite store for the last-synced snapshot of every task.

The snapshot ("base") is what makes a three-way merge possible: comparing
each side against it tells which side changed which field.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .model import Task

SCHEMA = """
CREATE TABLE IF NOT EXISTS lists (
    href TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    ctag TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS tasks (
    uid TEXT PRIMARY KEY,
    list_href TEXT NOT NULL,
    href TEXT NOT NULL,
    etag TEXT NOT NULL,
    ics TEXT NOT NULL,
    base TEXT NOT NULL,
    note_path TEXT,
    note_hash TEXT
);
CREATE INDEX IF NOT EXISTS tasks_href ON tasks(href);
CREATE INDEX IF NOT EXISTS tasks_note ON tasks(note_path);
"""


@dataclass
class Record:
    uid: str
    list_href: str
    href: str
    etag: str
    ics: str
    base: Task
    note_path: str | None
    note_hash: str | None


class State:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # lists
    def list_ctags(self) -> dict[str, str]:
        return {r["href"]: r["ctag"] for r in self.db.execute("SELECT href, ctag FROM lists")}

    def save_list(self, href: str, name: str, ctag: str) -> None:
        self.db.execute(
            "INSERT INTO lists(href, name, ctag) VALUES(?,?,?) "
            "ON CONFLICT(href) DO UPDATE SET name=excluded.name, ctag=excluded.ctag",
            (href, name, ctag),
        )
        self.db.commit()

    def reset_ctag(self, href: str) -> None:
        self.db.execute("UPDATE lists SET ctag='' WHERE href=?", (href,))
        self.db.commit()

    def drop_list(self, href: str) -> None:
        self.db.execute("DELETE FROM lists WHERE href=?", (href,))
        self.db.commit()

    # tasks
    def _rec(self, row) -> Record | None:
        if row is None:
            return None
        return Record(
            uid=row["uid"],
            list_href=row["list_href"],
            href=row["href"],
            etag=row["etag"],
            ics=row["ics"],
            base=Task.from_json(json.loads(row["base"])),
            note_path=row["note_path"],
            note_hash=row["note_hash"],
        )

    def get(self, uid: str) -> Record | None:
        return self._rec(self.db.execute("SELECT * FROM tasks WHERE uid=?", (uid,)).fetchone())

    def by_note(self, note_path: str) -> Record | None:
        return self._rec(self.db.execute("SELECT * FROM tasks WHERE note_path=?", (note_path,)).fetchone())

    def all(self) -> list[Record]:
        return [self._rec(r) for r in self.db.execute("SELECT * FROM tasks")]

    def in_list(self, list_href: str) -> list[Record]:
        return [self._rec(r) for r in self.db.execute("SELECT * FROM tasks WHERE list_href=?", (list_href,))]

    def put(self, rec: Record) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO tasks(uid, list_href, href, etag, ics, base, note_path, note_hash) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                rec.uid,
                rec.list_href,
                rec.href,
                rec.etag,
                rec.ics,
                json.dumps(rec.base.to_json()),
                rec.note_path,
                rec.note_hash,
            ),
        )
        self.db.commit()

    def delete(self, uid: str) -> None:
        self.db.execute("DELETE FROM tasks WHERE uid=?", (uid,))
        self.db.commit()
