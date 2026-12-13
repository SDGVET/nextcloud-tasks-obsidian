"""The sync engine: pull (Nextcloud -> notes), push (notes -> Nextcloud), three-way merge."""

from __future__ import annotations

import logging
import os
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from . import ical, note
from .caldav import CalDAVClient, PreconditionFailed, RemoteObject, TaskList
from .config import Config
from .model import SYNC_FIELDS, Task
from .state import Record, State

log = logging.getLogger(__name__)

MAX_RETRIES = 3


def merge3(base: Task, local: Task, remote: Task, local_wins: bool = False) -> tuple[Task, set[str], list[str]]:
    """Merge field by field. Returns (merged, fields that differ from remote, conflicting fields)."""
    merged = replace(remote)
    conflicts: list[str] = []
    for f in SYNC_FIELDS:
        b, l, r = base.get(f), local.get(f), remote.get(f)
        if l == r or l == b:
            value = r
        elif r == b:
            value = l
        else:
            conflicts.append(f)
            value = l if local_wins else r
        setattr(merged, f, value)
    if not merged.done:
        merged.completed = None
    merged.created = remote.created or base.created or local.created
    to_remote = {f for f in SYNC_FIELDS if merged.get(f) != remote.get(f)}
    return merged, to_remote, conflicts


class Engine:
    def __init__(self, cfg: Config, client: CalDAVClient, state: State):
        self.cfg = cfg
        self.client = client
        self.state = state
        self.lists: dict[str, TaskList] = {}
        self._scan_cache: dict[str, tuple[float, int, str]] = {}
        self._server_hrefs: dict[str, set[str] | None] = {}
        self._note_uids: dict[str, str] | None = None
        self._dupes_logged: set[tuple[str, str]] = set()
        self._migrated = False
        self._unresolved: set[str] = set()

    # ------------------------------------------------------------------ utils

    @property
    def root(self) -> Path:
        return self.cfg.tasks_path

    def rel(self, path: Path) -> str:
        return path.relative_to(self.cfg.vault_path).as_posix()

    def abs(self, rel: str) -> Path:
        return self.cfg.vault_path / rel

    def today(self):
        return datetime.now(self.cfg.tz).date()

    def wanted(self, tl: TaskList) -> bool:
        if not self.cfg.include_deck and "/app-generated--deck--" in tl.href:
            return False
        excluded = {n.lower() for n in self.cfg.exclude_lists}
        return tl.name.lower() not in excluded

    def list_by_name(self, name: str) -> TaskList | None:
        for tl in self.lists.values():
            if tl.name == name:
                return tl
        for tl in self.lists.values():
            if tl.name.lower() == name.lower():
                return tl
        return None

    def default_list(self) -> TaskList | None:
        if self.cfg.default_list:
            found = self.list_by_name(self.cfg.default_list)
            if found:
                return found
        return next(iter(self.lists.values()), None)

    def uid_to_title(self, uid: str | None) -> str | None:
        if not uid:
            return None
        rec = self.state.get(uid)
        if rec is None:
            return None
        return Path(rec.note_path).stem if rec.note_path else rec.base.title

    def title_to_uid(self, title: str | None) -> str | None:
        if not title:
            return None
        for rec in self.state.all():
            if rec.note_path and Path(rec.note_path).stem == title:
                return rec.uid
        for rec in self.state.all():
            if rec.base.title == title:
                return rec.uid
        return None

    def scan(self) -> dict[str, str]:
        """rel path -> content hash of every markdown file under the tasks folder."""
        out: dict[str, str] = {}
        if not self.root.exists():
            return out
        for path in self.root.rglob("*.md"):
            if not note.is_task_note(path) or any(p.startswith(".") for p in path.relative_to(self.root).parts):
                continue
            rel = self.rel(path)
            try:
                st = path.stat()
            except FileNotFoundError:
                continue
            cached = self._scan_cache.get(rel)
            if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
                out[rel] = cached[2]
                continue
            h = note.file_hash(path.read_bytes())
            self._scan_cache[rel] = (st.st_mtime, st.st_size, h)
            out[rel] = h
        return out

    def read_note(self, rel: str) -> note.NoteTask | None:
        try:
            return note.read(self.abs(rel))
        except FileNotFoundError:
            return None
        except (note.NoteError, UnicodeDecodeError) as exc:
            log.warning("Skipping %s: %s", rel, exc)
            return None

    def note_mtime(self, rel: str | None) -> datetime | None:
        if not rel:
            return None
        try:
            return datetime.fromtimestamp(self.abs(rel).stat().st_mtime, timezone.utc)
        except FileNotFoundError:
            return None

    # ----------------------------------------------------------------- notes

    def target_path(self, task: Task, current: str | None) -> str:
        folder = Path(current).parent if current else Path(self.cfg.tasks_dir)
        name = note.safe_filename(task.title)
        candidate = (folder / f"{name}.md").as_posix()
        other = self.state.by_note(candidate)
        exists = self.abs(candidate).exists()
        if candidate == current or (not exists and (other is None or other.uid == task.uid)):
            return candidate
        return (folder / f"{name} ({task.uid[:6]}).md").as_posix()

    def write_note(self, task: Task, current: str | None) -> tuple[str, str]:
        """Write the note for `task`, renaming if the title changed. Returns (rel path, hash)."""
        target = self.target_path(task, current)
        existing = None
        if current and self.abs(current).exists():
            existing = self.abs(current).read_text(encoding="utf-8")
        parent_title = self.uid_to_title(task.parent)
        if task.parent and parent_title is None:
            self._unresolved.add(task.uid)  # parent not written yet; fixed at the end of the pull
        text = note.render(task, parent_title, existing)
        new_hash = note.file_hash(text.encode("utf-8"))
        if target == current and existing is not None and note.file_hash(existing.encode("utf-8")) == new_hash:
            return target, new_hash
        if self.cfg.dry_run:
            log.info("[dry-run] would write note %s", target)
            return target, new_hash
        note.write_atomic(self.abs(target), text)
        if current and current != target and self.abs(current).exists():
            os.remove(self.abs(current))
            log.info("Renamed note %s -> %s", current, target)
        else:
            log.info("Wrote note %s", target)
        return target, new_hash

    def remove_note(self, rel: str) -> None:
        if self.cfg.dry_run:
            log.info("[dry-run] would delete note %s", rel)
            return
        try:
            os.remove(self.abs(rel))
            log.info("Deleted note %s", rel)
        except FileNotFoundError:
            pass

    def local_task(self, nt: note.NoteTask, rec: Record | None) -> Task:
        """Turn a parsed note into a Task comparable with the base snapshot."""
        t = replace(nt.task)
        rel = self.rel(nt.path)
        if rec is not None:
            t.uid = rec.uid
            if rec.note_path == rel:
                t.title = rec.base.title  # unchanged filename: keep the exact title (sanitizing is lossy)
            parent_title = t.parent
            t.parent = rec.base.parent if parent_title == self.uid_to_title(rec.base.parent) else self.title_to_uid(parent_title)
            if t.done and t.completed is None:
                t.completed = rec.base.completed if rec.base.done else self.today()
            if not t.list:
                t.list = rec.base.list
            t.created = rec.base.created
        else:
            t.parent = self.title_to_uid(t.parent)
            if t.done and t.completed is None:
                t.completed = self.today()
        return t

    # ------------------------------------------------------------- reconcile

    def reconcile(self, rec: Record, local: Task, remote_obj: RemoteObject, remote: Task,
                  note_rel: str | None, local_changed: bool) -> None:
        """Merge local and remote against rec.base, write both sides as needed, save state."""
        list_href = rec.list_href
        for attempt in range(MAX_RETRIES):
            local_wins = False
            if local_changed:
                lm = self.note_mtime(note_rel)
                rm = _last_modified(remote_obj.ics)
                local_wins = lm is not None and (rm is None or lm >= rm)
            merged, to_remote, conflicts = merge3(rec.base, local, remote, local_wins)
            if conflicts:
                log.warning("Conflict on %r fields %s: %s wins", merged.title, conflicts, "Obsidian" if local_wins else "Nextcloud")

            if "list" in to_remote and not self.list_by_name(merged.list):
                log.warning("Unknown list %r for %r; keeping %r", merged.list, merged.title, remote.list)
                merged.list = remote.list
                to_remote.discard("list")

            if not to_remote:
                break
            try:
                remote_obj, list_href = self.push_remote(remote_obj, list_href, merged, to_remote)
                break
            except PreconditionFailed:
                log.info("%r changed on the server meanwhile; re-reading and merging again", merged.title)
                remote_obj = self.client.get(remote_obj.href)
                remote = ical.parse(remote_obj.ics, self.cfg.tz, self.lists[list_href].name)
        else:
            log.error("Giving up on %r after %d conflicting writes; will retry next cycle", local.title, MAX_RETRIES)
            return

        path, h = self.write_note(merged, note_rel)
        self.state.put(Record(
            uid=merged.uid, list_href=list_href, href=remote_obj.href, etag=remote_obj.etag,
            ics=remote_obj.ics, base=merged, note_path=path, note_hash=h,
        ))

    def push_remote(self, remote_obj: RemoteObject, list_href: str, task: Task,
                    fields: set[str]) -> tuple[RemoteObject, str]:
        ics = ical.render(remote_obj.ics, task, fields, self.cfg.tz)
        if "list" in fields:
            target = self.list_by_name(task.list)
            new_href = CalDAVClient.new_href(target.href, task.uid)
            log.info("Moving %r to list %r", task.title, target.name)
            if self.cfg.dry_run:
                return RemoteObject(new_href, "dry-run", ics), target.href
            etag = self.client.put(new_href, ics, None)
            self.client.delete(remote_obj.href, remote_obj.etag)
            return RemoteObject(new_href, etag, ics), target.href
        log.info("Updating %r in Nextcloud (%s)", task.title, ", ".join(sorted(fields)))
        if self.cfg.dry_run:
            return RemoteObject(remote_obj.href, remote_obj.etag, ics), list_href
        etag = self.client.put(remote_obj.href, ics, remote_obj.etag)
        return RemoteObject(remote_obj.href, etag, ics), list_href

    # ------------------------------------------------------------------ pull

    def pull(self) -> None:
        lists = [tl for tl in self.client.task_lists() if self.wanted(tl)]
        known = self.state.list_ctags()
        if not lists and known:
            log.error("Nextcloud returned no task lists; skipping this cycle to be safe")
            return
        self.lists = {tl.href: tl for tl in lists}

        changed = [tl for tl in lists if known.get(tl.href) != tl.ctag or not tl.ctag]
        all_etags = {tl.href: self.client.etags(tl.href) for tl in changed}
        server_hrefs: dict[str, set[str] | None] = {h: set(e) for h, e in all_etags.items()}
        self._server_hrefs = dict(server_hrefs)
        self._note_uids = None
        for tl in changed:
            etags = all_etags[tl.href]
            by_href = {r.href: r for r in self.state.in_list(tl.href)}
            stale = [h for h, e in etags.items() if h not in by_href or by_href[h].etag != e]
            for obj in self.client.fetch(tl.href, stale):
                try:
                    self.apply_remote(tl, obj)
                except Exception:
                    log.exception("Failed to apply %s", obj.href)
                    server_hrefs[tl.href] = None  # do not trust this round; retry next cycle

        # Deletions: after all lists are read, so moves between lists are not seen as deletes.
        removed = [rec for href, hrefs in server_hrefs.items() if hrefs is not None
                   for rec in self.state.in_list(href) if rec.href not in hrefs]
        if removed and self.too_many_deletes(len(removed), "Nextcloud"):
            removed = []
            for href in server_hrefs:
                server_hrefs[href] = None  # don't save ctags: re-check next cycle
        for rec in removed:
            self.remote_deleted(rec)
        for gone in set(known) - set(self.lists):
            log.info("Task list %s no longer exists", gone)
            for rec in self.state.in_list(gone):
                self.remote_deleted(rec)
            self.state.drop_list(gone)

        for tl in changed:
            if server_hrefs.get(tl.href) is not None:
                self.state.save_list(tl.href, tl.name, tl.ctag)
        if self._unresolved:
            pending, self._unresolved = self._unresolved, set()
            self.fix_parent_links(pending)

    def apply_remote(self, tl: TaskList, obj: RemoteObject) -> None:
        remote = ical.parse(obj.ics, self.cfg.tz, tl.name)
        rec = self.state.get(remote.uid)
        if rec is None:
            rec = self.adopt_or_create(tl, obj, remote)
            if rec is None:
                return
        if rec.etag == obj.etag and rec.href == obj.href:
            return
        if rec.href != obj.href and self._still_on_server(rec):
            if (rec.uid, obj.href) not in self._dupes_logged:
                self._dupes_logged.add((rec.uid, obj.href))
                log.warning("%r exists in two lists with the same UID (%s and %s); syncing only the %s copy. "
                            "Delete one of them in Nextcloud to resolve.", remote.title,
                            self.list_name(rec.list_href), tl.name, self.list_name(rec.list_href))
            return
        rec.list_href, rec.href = tl.href, obj.href
        local, changed = rec.base, False
        if rec.note_path:
            nt = self.read_note(rec.note_path)
            if nt is not None and nt.hash != rec.note_hash:
                local, changed = self.local_task(nt, rec), True
        self.reconcile(rec, local, obj, remote, rec.note_path, changed)

    def fix_parent_links(self, uids: set[str] | None = None) -> None:
        """Rewrite notes whose parent link could not be resolved when they were written.

        Only untouched notes are rewritten, so a local edit is never lost; without this an
        empty `parent:` would later be pushed and remove the subtask link in Nextcloud.
        """
        recs = self.state.all() if uids is None else [r for u in uids if (r := self.state.get(u))]
        fixed = 0
        for rec in recs:
            if not rec.base.parent or not rec.note_path:
                continue
            title = self.uid_to_title(rec.base.parent)
            nt = self.read_note(rec.note_path)
            if title is None or nt is None or nt.task.parent == title or nt.hash != rec.note_hash:
                continue
            rec.note_path, rec.note_hash = self.write_note(rec.base, rec.note_path)
            self.state.put(rec)
            fixed += 1
        if fixed:
            log.info("Filled in %d parent link(s)", fixed)

    def too_many_deletes(self, count: int, side: str) -> bool:
        """Refuse a deletion burst that looks like a misconfiguration rather than intent."""
        total = len(self.state.all())
        limit = max(self.cfg.max_deletes, int(total * 0.2))
        if count > limit and not self.cfg.allow_mass_delete:
            log.error("%d tasks look deleted in %s in one cycle (limit %d). Refusing to delete anything. "
                      "If this is intended, set ALLOW_MASS_DELETE=true for one run.", count, side, limit)
            return True
        return False

    def migrate_paths(self) -> None:
        """Move tracked notes into TASKS_DIR if it changed, so a folder change is never read as deletes."""
        prefix = self.cfg.tasks_dir.rstrip("/") + "/"
        moved = lost = 0
        old_dirs: set[Path] = set()
        for rec in self.state.all():
            if not rec.note_path or rec.note_path.startswith(prefix):
                continue
            old = self.abs(rec.note_path)
            new_rel = prefix + Path(rec.note_path).name
            old_dirs.add(old.parent)
            if old.exists() and not self.abs(new_rel).exists():
                if not self.cfg.dry_run:
                    self.abs(new_rel).parent.mkdir(parents=True, exist_ok=True)
                    os.replace(old, self.abs(new_rel))
                rec.note_path = new_rel
                moved += 1
            elif not old.exists() and self.abs(new_rel).exists():
                rec.note_path = new_rel  # already moved by hand or by Syncthing
                moved += 1
            else:  # note is gone: forget it and let the next pull write it fresh
                rec.note_path, rec.note_hash, rec.etag = None, None, ""
                self.state.reset_ctag(rec.list_href)
                lost += 1
            self.state.put(rec)
        # Untracked task notes left in the old folder (e.g. tasks deleted and later restored) move too;
        # the next pull matches them to their task by nc_uid instead of writing duplicates.
        for d in old_dirs:
            if not d.is_dir() or d == self.root:
                continue
            for path in sorted(d.glob("*.md")):
                nt = self.read_note(self.rel(path))
                target = self.root / path.name
                if nt is None or not nt.task.uid or target.exists():
                    continue
                if not self.cfg.dry_run:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(path, target)
                moved += 1
        if moved or lost:
            log.warning("TASKS_DIR is now %r: moved %d notes into it, %d will be re-created from Nextcloud",
                        self.cfg.tasks_dir, moved, lost)
        for d in sorted(old_dirs, key=lambda p: len(p.parts), reverse=True):
            try:
                d.rmdir()  # only if now empty
            except OSError:
                pass

    def list_name(self, href: str) -> str:
        tl = self.lists.get(href)
        return tl.name if tl else href

    def _still_on_server(self, rec: Record) -> bool:
        """Is the object we track still at its old href? (If not, the task was moved, not duplicated.)"""
        if rec.list_href not in self.lists:
            return False
        hrefs = self._server_hrefs.get(rec.list_href)
        if hrefs is None:  # list unchanged since last poll, so nothing was removed from it
            return True
        return rec.href in hrefs

    def note_for_uid(self, uid: str) -> str | None:
        """Untracked note carrying this nc_uid (built once per pull)."""
        if self._note_uids is None:
            tracked = {r.note_path for r in self.state.all()}
            self._note_uids = {}
            for rel in self.scan():
                if rel in tracked:
                    continue
                nt = self.read_note(rel)
                if nt is not None and nt.task.uid:
                    self._note_uids[nt.task.uid] = rel
        return self._note_uids.get(uid)

    def adopt_or_create(self, tl: TaskList, obj: RemoteObject, remote: Task) -> Record | None:
        """First sight of a remote task: reuse a note carrying its nc_uid, else create a note."""
        if remote.created is None:
            remote.created = self.today()
        existing = self.note_for_uid(remote.uid)
        if existing:
            log.info("Adopting existing note %s for %r (Nextcloud version wins)", existing, remote.title)
        path, h = self.write_note(remote, existing)
        self.state.put(Record(
            uid=remote.uid, list_href=tl.href, href=obj.href, etag=obj.etag,
            ics=obj.ics, base=remote, note_path=path, note_hash=h,
        ))
        return None

    def remote_deleted(self, rec: Record) -> None:
        nt = self.read_note(rec.note_path) if rec.note_path else None
        if nt is not None and nt.hash != rec.note_hash:
            log.warning("%r was deleted in Nextcloud but edited in Obsidian; re-creating it", rec.base.title)
            self.create_remote(nt, rec.base.list)
            return
        log.info("%r was deleted in Nextcloud", rec.base.title)
        if rec.note_path:
            self.remove_note(rec.note_path)
        self.state.delete(rec.uid)

    # ------------------------------------------------------------------ push

    def resolve_conflicts(self) -> None:
        """Fold Syncthing conflict copies of task notes back into the real note.

        A conflict copy appears when a note is edited on a device while the server is
        rewriting it. Fields changed only in the copy are applied to the note (and so
        pushed to Nextcloud); where both changed a field, the note wins. The copy is
        then deleted, so it never shows up as a duplicate task.
        """
        if not self.root.exists():
            return
        for path in sorted(self.root.rglob("*.sync-conflict-*.md")):
            rel = self.rel(path)
            try:
                nt = note.read(path)
            except (FileNotFoundError, UnicodeDecodeError, note.NoteError):
                continue
            if nt is None or not nt.task.uid:
                continue
            rec = self.state.get(nt.task.uid)
            main = self.read_note(rec.note_path) if rec and rec.note_path else None
            if rec is None or main is None:
                log.warning("Conflict copy %s has no matching task note; leaving it for you to check", rel)
                continue
            current = self.local_task(main, rec)
            copy = self.local_task(nt, rec)
            copy.title = current.title  # the copy's file name is not a rename
            merged, _, _ = merge3(rec.base, copy, current, local_wins=False)
            applied = [f for f in SYNC_FIELDS if merged.get(f) != current.get(f)]
            if applied:
                log.info("Applying %s from conflict copy %s", ", ".join(applied), rel)
                self.write_note(merged, rec.note_path)  # picked up below as a local edit and pushed
            if self.cfg.dry_run:
                log.info("[dry-run] would delete conflict copy %s", rel)
                continue
            os.remove(path)
            log.info("Resolved Syncthing conflict copy %s", rel)

    def push(self) -> None:
        self.resolve_conflicts()
        files = self.scan()
        records = self.state.all()
        by_path = {r.note_path: r for r in records if r.note_path}
        seen_uids: set[str] = set()

        for rel, h in sorted(files.items()):
            rec = by_path.get(rel)
            if rec is not None and rec.note_hash == h:
                seen_uids.add(rec.uid)
                continue
            nt = self.read_note(rel)
            if nt is None:
                continue
            if rec is None and nt.task.uid:
                rec = self.state.get(nt.task.uid)  # renamed or moved note
                if rec is not None and rec.note_path in files and rec.note_path != rel:
                    log.warning("%s duplicates the nc_uid of %s; treating it as a new task", rel, rec.note_path)
                    nt.task.uid = ""
                    rec = None
            if rec is None:
                self.create_remote(nt, nt.task.list)
                continue
            seen_uids.add(rec.uid)
            local = self.local_task(nt, rec)
            remote_obj = RemoteObject(rec.href, rec.etag, rec.ics)
            remote = replace(rec.base)  # our cached view of the server
            self.reconcile(rec, local, remote_obj, remote, rel, True)

        if self.cfg.dry_run:
            return  # notes are not written in dry-run, so "missing" notes are not deletions
        prefix = self.cfg.tasks_dir.rstrip("/") + "/"
        gone = [rec for rec in records
                if rec.uid not in seen_uids and rec.note_path and rec.note_path not in files
                and rec.note_path.startswith(prefix)]
        if gone and self.too_many_deletes(len(gone), "Obsidian"):
            return
        for rec in gone:
            self.local_deleted(rec)

    def create_remote(self, nt: note.NoteTask, list_name: str) -> None:
        tl = (self.list_by_name(list_name) if list_name else None) or self.default_list()
        if tl is None:
            log.error("No task list available for %s", self.rel(nt.path))
            return
        task = self.local_task(nt, None)
        task.uid = task.uid or str(uuid.uuid4())
        task.list = tl.name
        task.created = task.created or self.today()
        ics = ical.render(None, task, set(), self.cfg.tz)
        href = CalDAVClient.new_href(tl.href, task.uid)
        log.info("Creating %r in Nextcloud list %r", task.title, tl.name)
        etag = "dry-run" if self.cfg.dry_run else self.client.put(href, ics, None)
        rel = self.rel(nt.path)
        path, h = self.write_note(task, rel)
        self.state.put(Record(
            uid=task.uid, list_href=tl.href, href=href, etag=etag, ics=ics,
            base=task, note_path=path, note_hash=h,
        ))

    def local_deleted(self, rec: Record) -> None:
        if not self.cfg.propagate_deletes:
            log.info("Note for %r deleted; PROPAGATE_DELETES is off, restoring it", rec.base.title)
            path, h = self.write_note(rec.base, None)
            rec.note_path, rec.note_hash = path, h
            self.state.put(rec)
            return
        log.info("Note for %r deleted; deleting the task in Nextcloud", rec.base.title)
        if not self.cfg.dry_run:
            try:
                self.client.delete(rec.href, rec.etag)
            except PreconditionFailed:
                log.warning("%r changed in Nextcloud after its note was deleted; keeping the task", rec.base.title)
                self.state.reset_ctag(rec.list_href)
                rec.etag, rec.note_path, rec.note_hash = "", None, None
                self.state.put(rec)
                return
        self.state.delete(rec.uid)

    # ------------------------------------------------------------------ main

    def startup(self) -> None:
        self.migrate_paths()
        self.fix_parent_links()
        self._migrated = True

    def sync_once(self) -> None:
        if not self._migrated:
            self.startup()
        self.pull()
        self.push()


def _last_modified(ics: str) -> datetime | None:
    try:
        from icalendar import Calendar

        for comp in Calendar.from_ical(ics).walk("VTODO"):
            lm = comp.get("LAST-MODIFIED") or comp.get("DTSTAMP")
            if lm is not None and isinstance(lm.dt, datetime):
                dt = lm.dt
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None
    return None
