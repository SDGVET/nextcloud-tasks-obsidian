"""Convert between iCalendar VTODO objects and Task.

Updates edit the original VCALENDAR in place and touch only the fields that
changed, so properties other clients rely on (alarms, sort order, X- props)
survive a round trip.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from icalendar import Calendar, Todo

from .model import Task, priority_from_ical, priority_to_ical

PRODID = "-//nextcloud-tasks-obsidian//EN"


def _todo(cal: Calendar) -> Todo:
    for comp in cal.walk("VTODO"):
        return comp
    raise ValueError("calendar object has no VTODO")


def _local_date(value, tz: ZoneInfo) -> date | None:
    if value is None:
        return None
    dt = value.dt if hasattr(value, "dt") else value
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            return dt.date()
        return dt.astimezone(tz).date()
    return dt


def _due_str(value, tz: ZoneInfo) -> str | None:
    if value is None:
        return None
    dt = value.dt
    if isinstance(dt, datetime):
        if dt.tzinfo is not None:
            dt = dt.astimezone(tz)
        return dt.strftime("%Y-%m-%dT%H:%M")
    return dt.isoformat()


def _due_value(due: str, tz: ZoneInfo):
    if "T" in due:
        local = datetime.fromisoformat(due)
        if local.tzinfo is None:
            local = local.replace(tzinfo=tz)
        return local.astimezone(timezone.utc)
    return date.fromisoformat(due)


def _parent_uid(todo: Todo) -> str | None:
    rel = todo.get("RELATED-TO")
    if rel is None:
        return None
    rels = rel if isinstance(rel, list) else [rel]
    for r in rels:
        reltype = str(r.params.get("RELTYPE", "PARENT")).upper()
        if reltype == "PARENT":
            return str(r)
    return None


def _categories(todo: Todo) -> list[str]:
    cats = todo.get("CATEGORIES")
    if cats is None:
        return []
    items = cats if isinstance(cats, list) else [cats]
    out: list[str] = []
    for c in items:
        out.extend(str(x) for x in c.cats)
    return out


def parse(ics: str, tz: ZoneInfo, list_name: str = "") -> Task:
    todo = _todo(Calendar.from_ical(ics))
    status = str(todo.get("STATUS", "")).upper()
    created = _local_date(todo.get("CREATED"), tz) or _local_date(todo.get("DTSTAMP"), tz)
    done = status == "COMPLETED" or todo.get("COMPLETED") is not None
    return Task(
        uid=str(todo.get("UID")),
        title=str(todo.get("SUMMARY", "")).strip(),
        done=done,
        list=list_name,
        created=created,
        completed=_local_date(todo.get("COMPLETED"), tz) if done else None,
        due=_due_str(todo.get("DUE"), tz),
        priority=priority_from_ical(int(todo.get("PRIORITY", 0) or 0)),
        labels=_categories(todo),
        parent=_parent_uid(todo),
        description=str(todo.get("DESCRIPTION", "")).strip(),
    )


def _completed_value(day: date, tz: ZoneInfo) -> datetime:
    now = datetime.now(tz)
    if day == now.date():
        local = now
    else:
        local = datetime.combine(day, time(12, 0), tzinfo=tz)
    return local.astimezone(timezone.utc).replace(microsecond=0)


def _set(todo: Todo, name: str, value) -> None:
    if name in todo:
        del todo[name]
    if value is not None and value != "" and value != []:
        todo.add(name, value)


def render(ics: str | None, task: Task, changed: set[str], tz: ZoneInfo) -> str:
    """Return VCALENDAR text with `changed` fields of `task` applied.

    With ics=None a new object is created and every field is written.
    """
    now = datetime.now(timezone.utc).replace(microsecond=0)
    if ics is None:
        cal = Calendar()
        cal.add("PRODID", PRODID)
        cal.add("VERSION", "2.0")
        todo = Todo()
        todo.add("UID", task.uid)
        todo.add("CREATED", now)
        cal.add_component(todo)
        changed = {"title", "done", "completed", "due", "priority", "labels", "parent", "description"}
    else:
        cal = Calendar.from_ical(ics)
        todo = _todo(cal)

    if "title" in changed:
        _set(todo, "SUMMARY", task.title)
    if "description" in changed:
        _set(todo, "DESCRIPTION", task.description or None)
    if "due" in changed:
        _set(todo, "DUE", _due_value(task.due, tz) if task.due else None)
    if "priority" in changed:
        _set(todo, "PRIORITY", priority_to_ical(task.priority) or None)
    if "labels" in changed:
        _set(todo, "CATEGORIES", list(task.labels) or None)
    if "parent" in changed:
        _set(todo, "RELATED-TO", task.parent)
    if changed & {"done", "completed"}:
        if task.done:
            _set(todo, "STATUS", "COMPLETED")
            _set(todo, "PERCENT-COMPLETE", 100)
            _set(todo, "COMPLETED", _completed_value(task.completed or now.astimezone(tz).date(), tz))
        else:
            _set(todo, "STATUS", "NEEDS-ACTION")
            _set(todo, "PERCENT-COMPLETE", None)
            _set(todo, "COMPLETED", None)

    _set(todo, "DTSTAMP", now)
    _set(todo, "LAST-MODIFIED", now)
    seq = int(todo.get("SEQUENCE", 0) or 0)
    _set(todo, "SEQUENCE", seq + 1)
    return cal.to_ical().decode()
