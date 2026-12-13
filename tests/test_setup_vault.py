import json

from nctasks.setup_vault import date_regex, main


def make_vault(tmp_path):
    v = tmp_path / "vault"
    (v / ".obsidian").mkdir(parents=True)
    (v / ".obsidian/daily-notes.json").write_text(json.dumps(
        {"folder": "Life/Journal", "template": "Meta/Templates/Daily", "format": "YYYY-MM-DD"}))
    (v / ".obsidian/types.json").write_text(json.dumps({"types": {"topics": "multitext", "done": "text"}}))
    (v / "Meta/Templates").mkdir(parents=True)
    (v / "Meta/Templates/Daily.md").write_text("---\ntype: daily\n---\n## Notes\n")
    (v / "Life/Journal").mkdir(parents=True)
    (v / "Life/Journal/2026-12-12.md").write_text("journal")
    (v / "Life/Journal/God's faithfulness.md").write_text("not a daily note")
    return v


def test_setup_installs_everything_once(tmp_path, capsys):
    v = make_vault(tmp_path)
    main([str(v), "--base-dir", "Meta", "--backfill"])
    assert (v / "Meta/Tasks.base").exists()
    types = json.loads((v / ".obsidian/types.json").read_text())["types"]
    assert types["topics"] == "multitext" and types["done"] == "text"  # user's types win
    assert types["completed"] == "date"
    assert "Tasks.base#Created this day" in (v / "Meta/Templates/Daily.md").read_text()
    assert (v / "Life/Journal/2026-12-12.md").read_text().startswith("journal\n\n## Tasks")
    assert (v / "Life/Journal/God's faithfulness.md").read_text() == "not a daily note"
    capsys.readouterr()
    main([str(v), "--base-dir", "Meta", "--backfill"])
    assert "0 change(s)" in capsys.readouterr().out


def test_dry_run_changes_nothing(tmp_path):
    v = make_vault(tmp_path)
    main([str(v), "--backfill", "--dry-run"])
    assert not (v / "Tasks.base").exists()
    assert (v / "Life/Journal/2026-12-12.md").read_text() == "journal"


def test_date_regex():
    assert date_regex("YYYY-MM-DD").match("2026-12-13")
    assert date_regex("YYYY/MM/YYYY-MM-DD").match("2026/12/2026-12-13")
    assert date_regex("dddd, MMMM Do") is None
