"""The normalized task shape shared by the CalDAV and Obsidian sides."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date

# Fields compared and merged field by field during sync.
# `created` is metadata: shown in Obsidian, never pushed back as an edit.
SYNC_FIELDS = ("title", "done", "completed", "due", "priority", "labels", "parent", "description", "list")

PRIORITIES = ("high", "medium", "low")


@dataclass
class Task:
    uid: str
    title: str = ""
    done: bool = False
    list: str = ""
    created: date | None = None
    completed: date | None = None
    due: str | None = None  # "YYYY-MM-DD" or "YYYY-MM-DDTHH:MM" in local time
    priority: str | None = None  # high | medium | low
    labels: list[str] = field(default_factory=list)
    parent: str | None = None  # UID of the parent task
    description: str = ""

    def to_json(self) -> dict:
        d = asdict(self)
        for key in ("created", "completed"):
            if d[key] is not None:
                d[key] = d[key].isoformat()
        return d

    @classmethod
    def from_json(cls, d: dict) -> "Task":
        d = dict(d)
        for key in ("created", "completed"):
            if d.get(key):
                d[key] = date.fromisoformat(d[key])
        d["labels"] = list(d.get("labels") or [])
        return cls(**d)

    def get(self, name: str):
        return getattr(self, name)


def priority_from_ical(value: int | None) -> str | None:
    if not value:
        return None
    if value <= 4:
        return "high"
    if value == 5:
        return "medium"
    return "low"


def priority_to_ical(value: str | None) -> int:
    return {"high": 1, "medium": 5, "low": 9}.get(value or "", 0)
