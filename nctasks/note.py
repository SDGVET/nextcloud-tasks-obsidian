"""Read and write one-note-per-task markdown files.

The note's filename is the task title, the frontmatter carries the task
fields and the body is the task description. Frontmatter keys the sync does
not manage are preserved untouched.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap

from .model import PRIORITIES, Task

NOTE_TYPE = "task"
TMP_SUFFIX = ".nctmp"
_BAD_CHARS = re.compile(r'[\\/:*?"<>|#^\[\]\x00-\x1f]')
_LINK = re.compile(r"^\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]$")

_yaml = YAML()
_yaml.preserve_quotes = True
_yaml.width = 4096


class NoteError(ValueError):
    pass


@dataclass
class NoteTask:
    """A task as read from a note. `parent` holds the linked note title, not a UID."""

    task: Task
    path: Path
    hash: str


def safe_filename(title: str) -> str:
    # Windows (and therefore Syncthing to Windows/Android) rejects names ending in "." or " "
    name = _BAD_CHARS.sub("-", title).strip().lstrip(".").strip()
    return name[:120].rstrip(". ") or "Untitled"


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _split(text: str) -> tuple[str | None, str]:
    if not text.startswith("---"):
        return None, text
    lines = text.split("\n")
    if lines[0].strip() != "---":
        return None, text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "\n".join(lines[1:i]), "\n".join(lines[i + 1 :])
    return None, text


def _to_date(value) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError as exc:
        raise NoteError(f"not a date: {value!r}") from exc


def _to_due(value) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M")
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip().replace(" ", "T")
    try:
        if "T" in s:
            return datetime.fromisoformat(s).strftime("%Y-%m-%dT%H:%M")
        return date.fromisoformat(s).isoformat()
    except ValueError as exc:
        raise NoteError(f"not a date: {value!r}") from exc


def _to_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "yes", "1", "x"}


def _to_list(value) -> list[str]:
    if value in (None, ""):
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [s.strip() for s in str(value).split(",") if s.strip()]


def parent_title(value) -> str | None:
    if value in (None, ""):
        return None
    s = str(value).strip()
    m = _LINK.match(s)
    return (m.group(1) if m else s).strip() or None


def is_task_note(path: Path) -> bool:
    return path.suffix == ".md" and not path.name.startswith(".") and ".sync-conflict-" not in path.name


def read(path: Path) -> NoteTask | None:
    """Parse a task note. Returns None if the file is not a task note."""
    data = path.read_bytes()
    text = data.decode("utf-8")
    fm_text, body = _split(text)
    if fm_text is None:
        return None
    try:
        fm = _yaml.load(fm_text) or {}
    except Exception as exc:  # ruamel raises several error types
        raise NoteError(f"invalid frontmatter: {exc}") from exc
    if not isinstance(fm, dict) or str(fm.get("type", "")).strip() != NOTE_TYPE:
        return None
    priority = fm.get("priority")
    priority = str(priority).strip().lower() if priority not in (None, "") else None
    if priority is not None and priority not in PRIORITIES:
        priority = None
    done = _to_bool(fm.get("done", False))
    task = Task(
        uid=str(fm.get("nc_uid") or "").strip(),
        title=path.stem,
        done=done,
        list=str(fm.get("list") or "").strip(),
        created=_to_date(fm.get("created")),
        completed=_to_date(fm.get("completed")) if done else None,
        due=_to_due(fm.get("due")),
        priority=priority,
        labels=_to_list(fm.get("labels")),
        parent=parent_title(fm.get("parent")),
        description=body.strip(),
    )
    return NoteTask(task=task, path=path, hash=file_hash(data))


def render(task: Task, parent: str | None, existing: str | None = None) -> str:
    """Render a note for `task`. `parent` is the parent note's title.

    If `existing` note text is given, its unmanaged frontmatter keys and key order are kept.
    """
    fm = CommentedMap()
    if existing is not None:
        fm_text, _ = _split(existing)
        if fm_text:
            try:
                loaded = _yaml.load(fm_text)
                if isinstance(loaded, CommentedMap):
                    fm = loaded
            except Exception:
                pass

    values = {
        "type": NOTE_TYPE,
        "done": task.done,
        "list": task.list,
        "created": task.created,
        "completed": task.completed,
        "due": (date.fromisoformat(task.due) if task.due and "T" not in task.due else task.due),
        "priority": task.priority,
        "labels": list(task.labels),
        "parent": f"[[{parent}]]" if parent else None,
        "nc_uid": task.uid,
    }
    for key, value in values.items():
        fm[key] = value

    buf = io.StringIO()
    _yaml.dump(fm, buf)
    body = task.description.strip()
    return f"---\n{buf.getvalue()}---\n" + (f"{body}\n" if body else "")


def write_atomic(path: Path, text: str) -> str:
    """Write text via a temp file and rename, so sync tools never see a partial file. Returns the hash."""
    data = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}{TMP_SUFFIX}")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return file_hash(data)
