from __future__ import annotations

import os
import time

from nctasks import ical, note
from tests.conftest import vtodo


def tasks_dir(cfg):
    return cfg.tasks_path


def read(cfg, name):
    return (tasks_dir(cfg) / f"{name}.md").read_text()


def edit(path, old, new):
    text = path.read_text()
    assert old in text, text
    path.write_text(text.replace(old, new))
    # make sure mtime-based caches see the change and the local edit is "newer"
    t = time.time() + 5
    os.utime(path, (t, t))


def test_remote_task_becomes_note(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    server.store(lh, "u1", vtodo("u1", "Call vet", DUE="20261215", PRIORITY="1", DESCRIPTION="Ask about shots"))
    engine.sync_once()
    text = read(cfg, "Call vet")
    assert "type: task" in text
    assert "list: Personal" in text
    assert "created: 2026-12-13" in text
    assert "due: 2026-12-15\n" in text
    assert "priority: high" in text
    assert "nc_uid: u1" in text
    assert text.rstrip().endswith("Ask about shots")


def test_completed_in_nextcloud_sets_completed_date(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    href = server.store(lh, "u1", vtodo("u1", "Renew domain"))
    engine.sync_once()
    # completed at 02:00 UTC on the 14th = 20:00 on the 13th in Chicago
    server.store(lh, "u1", vtodo("u1", "Renew domain", STATUS="COMPLETED", COMPLETED="20261214T020000Z"))
    engine.sync_once()
    text = read(cfg, "Renew domain")
    assert "done: true" in text
    assert "completed: 2026-12-13" in text
    assert server.ics(href)  # untouched


def test_check_off_in_obsidian_pushes_to_nextcloud(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    href = server.store(lh, "u1", vtodo("u1", "Buy feed"))
    engine.sync_once()
    edit(tasks_dir(cfg) / "Buy feed.md", "done: false", "done: true")
    engine.sync_once()
    t = ical.parse(server.ics(href), cfg.tz)
    assert t.done and t.completed == engine.today()
    assert "X-APPLE-SORT-ORDER:42" in server.ics(href)  # foreign props survive
    assert f"completed: {engine.today().isoformat()}" in read(cfg, "Buy feed")
    # a second cycle is a no-op
    before = server.ics(href)
    engine.sync_once()
    assert server.ics(href) == before


def test_new_note_creates_task(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    server.add_list("Work")
    tasks_dir(cfg).mkdir(parents=True)
    (tasks_dir(cfg) / "Email Bob.md").write_text("---\ntype: task\nlist: Work\ndue: 2026-12-20\n---\nre: invoice\n")
    engine.sync_once()
    work = "/remote.php/dav/calendars/me/work/"
    objs = server.lists[work]["objects"]
    assert len(objs) == 1 and not server.lists[lh]["objects"]
    t = ical.parse(next(iter(objs.values()))[1], cfg.tz)
    assert t.title == "Email Bob" and t.due == "2026-12-20" and t.description == "re: invoice"
    assert f"nc_uid: {t.uid}" in read(cfg, "Email Bob")


def test_note_without_type_task_is_ignored(env):
    cfg, server, engine = env
    server.add_list("Personal")
    tasks_dir(cfg).mkdir(parents=True)
    (tasks_dir(cfg) / "Readme.md").write_text("Just a note\n")
    engine.sync_once()
    assert not server.lists["/remote.php/dav/calendars/me/personal/"]["objects"]


def test_rename_note_renames_task_and_remote_rename_renames_note(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    href = server.store(lh, "u1", vtodo("u1", "Old name"))
    engine.sync_once()
    os.rename(tasks_dir(cfg) / "Old name.md", tasks_dir(cfg) / "New name.md")
    engine.sync_once()
    assert ical.parse(server.ics(href), cfg.tz).title == "New name"
    server.store(lh, "u1", vtodo("u1", "Server name"))
    engine.sync_once()
    assert (tasks_dir(cfg) / "Server name.md").exists()
    assert not (tasks_dir(cfg) / "New name.md").exists()


def test_both_sides_edit_different_fields_merge(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    href = server.store(lh, "u1", vtodo("u1", "Fix fence"))
    engine.sync_once()
    edit(tasks_dir(cfg) / "Fix fence.md", "priority:", "priority: high")
    server.store(lh, "u1", vtodo("u1", "Fix fence", DUE="20261224"))
    engine.sync_once()
    t = ical.parse(server.ics(href), cfg.tz)
    assert t.priority == "high" and t.due == "2026-12-24"
    text = read(cfg, "Fix fence")
    assert "priority: high" in text and "2026-12-24" in text


def test_user_frontmatter_preserved(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    server.store(lh, "u1", vtodo("u1", "Plan trip"))
    engine.sync_once()
    edit(tasks_dir(cfg) / "Plan trip.md", "type: task", "type: task\ntopics: [travel]")
    engine.sync_once()
    server.store(lh, "u1", vtodo("u1", "Plan trip", DESCRIPTION="book hotel"))
    engine.sync_once()
    text = read(cfg, "Plan trip")
    assert "topics: [travel]" in text and "book hotel" in text


def test_deletes_propagate_both_ways(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    h1 = server.store(lh, "u1", vtodo("u1", "One"))
    server.store(lh, "u2", vtodo("u2", "Two"))
    engine.sync_once()
    server.remove(h1)
    engine.sync_once()
    assert not (tasks_dir(cfg) / "One.md").exists()
    os.remove(tasks_dir(cfg) / "Two.md")
    engine.sync_once()
    assert not server.lists[lh]["objects"]


def test_move_between_lists(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    server.add_list("Work")
    server.store(lh, "u1", vtodo("u1", "Report"))
    engine.sync_once()
    edit(tasks_dir(cfg) / "Report.md", "list: Personal", "list: Work")
    engine.sync_once()
    assert not server.lists[lh]["objects"]
    assert len(server.lists["/remote.php/dav/calendars/me/work/"]["objects"]) == 1
    engine.sync_once()
    assert (tasks_dir(cfg) / "Report.md").exists()


def test_subtask_parent_link(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    server.store(lh, "p1", vtodo("p1", "Barn project"))
    server.store(lh, "c1", vtodo("c1", "Buy lumber", RELATED_TO="p1"))
    engine.sync_once()
    assert "parent: '[[Barn project]]'" in read(cfg, "Buy lumber") or 'parent: "[[Barn project]]"' in read(cfg, "Buy lumber")


def test_title_with_unsafe_chars_round_trips(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    href = server.store(lh, "u1", vtodo("u1", "Pay A/C bill"))
    engine.sync_once()
    assert (tasks_dir(cfg) / "Pay A-C bill.md").exists()
    edit(tasks_dir(cfg) / "Pay A-C bill.md", "done: false", "done: true")
    engine.sync_once()
    assert ical.parse(server.ics(href), cfg.tz).title == "Pay A/C bill"


def test_deck_boards_and_excluded_lists_are_skipped(env):
    cfg, server, engine = env
    server.add_list("Personal")
    skip = server.add_list("Groceries")
    server.store(skip, "g1", vtodo("g1", "Milk"))
    href = "/remote.php/dav/calendars/me/app-generated--deck--board-1/"
    server.lists[href] = {"name": "Deck: Welcome", "ctag": "1", "objects": {}}
    server.store(href, "d1", vtodo("d1", "Deck card"))
    cfg.exclude_lists = ("groceries",)
    engine.sync_once()
    assert not tasks_dir(cfg).exists() or not list(tasks_dir(cfg).iterdir())


def test_safe_filename():
    assert note.safe_filename("Run wire before insulation.") == "Run wire before insulation"
    assert note.safe_filename("a/b: c?") == "a-b- c-"
    assert note.safe_filename("...") == "Untitled"


class SpyServer:
    def __init__(self, inner):
        self.inner, self.writes = inner, []

    def __getattr__(self, name):
        attr = getattr(self.inner, name)
        if name in ("put", "delete"):
            def spy(*a, **k):
                self.writes.append((name, a[0]))
                return attr(*a, **k)
            return spy
        return attr


def test_first_run_and_idle_cycles_never_write_to_nextcloud(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    for i in range(5):
        server.store(lh, f"u{i}", vtodo(f"u{i}", f"Task {i}", STATUS="COMPLETED" if i % 2 else "NEEDS-ACTION"))
    spy = SpyServer(server)
    engine.client = spy
    for _ in range(3):
        engine.sync_once()
    assert spy.writes == []


def test_same_field_conflict_newer_side_wins(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    href = server.store(lh, "u1", vtodo("u1", "Water trough"))
    engine.sync_once()
    # Nextcloud edit stamped long ago, Obsidian edit now -> Obsidian wins
    server.store(lh, "u1", vtodo("u1", "Water trough", DUE="20261220", LAST_MODIFIED="20200101T000000Z"))
    edit(tasks_dir(cfg) / "Water trough.md", "due:", "due: 2026-12-31")
    engine.sync_once()
    assert ical.parse(server.ics(href), cfg.tz).due == "2026-12-31"
    assert "2026-12-31" in read(cfg, "Water trough")


def test_empty_list_response_does_not_delete_notes(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    server.store(lh, "u1", vtodo("u1", "Keep me"))
    engine.sync_once()
    saved = server.lists
    server.lists = {}
    engine.sync_once()
    server.lists = saved
    assert (tasks_dir(cfg) / "Keep me.md").exists()


def test_same_uid_in_two_lists_is_not_flip_flopped(env):
    cfg, server, engine = env
    inbox = server.add_list("Inbox")
    personal = server.add_list("Personal")
    h_inbox = server.store(inbox, "u1", vtodo("u1", "Dup task"))
    server.store(personal, "u1", vtodo("u1", "Dup task"))
    engine.sync_once()
    first = engine.state.get("u1").list_href
    server.store(personal, "u1", vtodo("u1", "Dup task", DESCRIPTION="edited"))
    server.store(inbox, "u1", vtodo("u1", "Dup task", DESCRIPTION="edited too"))
    for _ in range(3):
        engine.sync_once()
        assert engine.state.get("u1").list_href == first
    assert len(list(tasks_dir(cfg).iterdir())) == 1
    assert h_inbox in server.lists[inbox]["objects"]


def test_real_move_in_nextcloud_follows(env):
    cfg, server, engine = env
    inbox = server.add_list("Inbox")
    work = server.add_list("Work")
    h = server.store(inbox, "u1", vtodo("u1", "Mover"))
    engine.sync_once()
    server.remove(h)
    server.store(work, "u1", vtodo("u1", "Mover"))
    engine.sync_once()
    assert engine.state.get("u1").list_href == work
    assert "list: Work" in read(cfg, "Mover")


def test_changing_tasks_dir_moves_notes_and_deletes_nothing(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    for i in range(30):
        server.store(lh, f"u{i}", vtodo(f"u{i}", f"Task {i}"))
    cfg.tasks_dir = "Tasks"
    engine.sync_once()
    assert len(list((cfg.vault_path / "Tasks").iterdir())) == 30
    spy = SpyServer(server)
    from nctasks.engine import Engine
    cfg.tasks_dir = "Life/Tasks"
    engine2 = Engine(cfg, spy, engine.state)
    engine2.sync_once()
    engine2.sync_once()
    assert spy.writes == []
    assert len(server.lists[lh]["objects"]) == 30
    assert len(list((cfg.vault_path / "Life/Tasks").iterdir())) == 30
    assert not (cfg.vault_path / "Tasks").exists()


def test_mass_local_delete_is_refused(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    for i in range(30):
        server.store(lh, f"u{i}", vtodo(f"u{i}", f"Task {i}"))
    engine.sync_once()
    for p in tasks_dir(cfg).iterdir():
        p.unlink()
    engine.sync_once()
    assert len(server.lists[lh]["objects"]) == 30


def test_mass_remote_delete_is_refused(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    hrefs = [server.store(lh, f"u{i}", vtodo(f"u{i}", f"Task {i}")) for i in range(30)]
    engine.sync_once()
    for h in hrefs:
        server.remove(h)
    engine.sync_once()
    assert len(list(tasks_dir(cfg).iterdir())) == 30


def test_folder_change_after_partial_delete_adopts_leftover_notes(env):
    """The incident: old build deleted some tasks remotely, they were restored from trash, then TASKS_DIR changed."""
    cfg, server, engine = env
    lh = server.add_list("Personal")
    hrefs = {i: server.store(lh, f"u{i}", vtodo(f"u{i}", f"Task {i}")) for i in range(20)}
    cfg.tasks_dir = "Tasks"
    engine.sync_once()
    saved = {i: server.ics(hrefs[i]) for i in range(5)}
    for i in range(5):  # remote deletes of tracked tasks, state forgets them, notes stay in Tasks/
        server.remove(hrefs[i])
        engine.state.delete(f"u{i}")
    for i in range(5):  # restored from the trash bin
        server.store(lh, f"u{i}", saved[i])
    from nctasks.engine import Engine
    cfg.tasks_dir = "Life/Tasks"
    spy = SpyServer(server)
    e2 = Engine(cfg, spy, engine.state)
    e2.sync_once()
    e2.sync_once()
    names = sorted(p.name for p in (cfg.vault_path / "Life/Tasks").iterdir())
    assert names == sorted(f"Task {i}.md" for i in range(20))
    assert not (cfg.vault_path / "Tasks").exists()
    assert spy.writes == []
    assert len(server.lists[lh]["objects"]) == 20


def test_child_before_parent_gets_link_in_same_cycle(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    server.store(lh, "c1", vtodo("c1", "Child first", RELATED_TO="p9"))
    server.store(lh, "p9", vtodo("p9", "Parent later"))
    engine.sync_once()
    assert "[[Parent later]]" in read(cfg, "Child first")


def test_startup_repairs_missing_parent_links_and_keeps_them(env):
    cfg, server, engine = env
    lh = server.add_list("Personal")
    server.store(lh, "p1", vtodo("p1", "Parent"))
    href = server.store(lh, "c1", vtodo("c1", "Child", RELATED_TO="p1"))
    engine.sync_once()
    # simulate the broken note from the incident: link missing, state agrees with the file
    p = tasks_dir(cfg) / "Child.md"
    from nctasks import note as notemod
    text = p.read_text().replace("parent: '[[Parent]]'", "parent:")
    p.write_text(text)
    rec = engine.state.get("c1"); rec.note_hash = notemod.file_hash(text.encode()); engine.state.put(rec)
    from nctasks.engine import Engine
    e2 = Engine(cfg, server, engine.state)
    e2.sync_once()
    assert "[[Parent]]" in read(cfg, "Child")
    edit(p, "done: false", "done: true")
    e2.sync_once()
    assert ical.parse(server.ics(href), cfg.tz).parent == "p1"


def _conflict_copy(cfg, name, text):
    p = tasks_dir(cfg) / f"{name}.sync-conflict-20261213-135012-XUMPJRZ.md"
    p.write_text(text)
    return p


def test_conflict_copy_edit_is_applied_and_copy_removed(env):
    cfg, server, engine = env
    lh = server.add_list("Inbox")
    href = server.store(lh, "u1", vtodo("u1", "new task"))
    engine.sync_once()
    main = tasks_dir(cfg) / "new task.md"
    copy = _conflict_copy(cfg, "new task", main.read_text().replace("done: false", "done: true"))
    edit(main, "priority:", "priority: medium")  # the server-side version that won the file name
    engine.sync_once()
    assert not copy.exists()
    t = ical.parse(server.ics(href), cfg.tz)
    assert t.done and t.priority == "medium"
    assert "done: true" in read(cfg, "new task")


def test_identical_conflict_copy_is_just_removed(env):
    cfg, server, engine = env
    lh = server.add_list("Inbox")
    href = server.store(lh, "u1", vtodo("u1", "Same"))
    engine.sync_once()
    before = server.ics(href)
    copy = _conflict_copy(cfg, "Same", read(cfg, "Same"))
    engine.sync_once()
    assert not copy.exists() and server.ics(href) == before
    assert sorted(p.name for p in tasks_dir(cfg).iterdir()) == ["Same.md"]


def test_conflict_copy_of_unknown_task_is_left_alone(env):
    cfg, server, engine = env
    server.add_list("Inbox")
    tasks_dir(cfg).mkdir(parents=True)
    copy = _conflict_copy(cfg, "Mystery", "---\ntype: task\nnc_uid: nope\n---\n")
    engine.sync_once()
    assert copy.exists()
