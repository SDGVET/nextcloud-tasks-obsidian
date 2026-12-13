"""Install the Obsidian side into a vault: the Tasks base, property types and the daily-note section.

    nctasks-setup /path/to/vault [--base-dir Meta] [--backfill] [--dry-run]

Settings are read from the core Daily notes plugin (.obsidian/daily-notes.json)
when not given. The command never overwrites anything you have: an existing
Tasks.base is left alone, existing property types win, and a note that already
embeds Tasks.base is skipped. It is safe to run again.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from importlib import resources
from pathlib import Path

MARKER = "Tasks.base#"
TYPES_FILE = ".obsidian/types.json"
DAILY_SETTINGS = ".obsidian/daily-notes.json"


def asset(name: str) -> str:
    return resources.files("nctasks").joinpath("obsidian", name).read_text(encoding="utf-8")


def date_regex(moment_format: str) -> re.Pattern | None:
    """Regex for file names in a moment.js date format; None if it uses tokens we don't handle."""
    tokens = {"YYYY": r"\d{4}", "MM": r"\d{2}", "DD": r"\d{2}"}
    out, i = "", 0
    while i < len(moment_format):
        for tok, rx in tokens.items():
            if moment_format.startswith(tok, i):
                out += rx
                i += len(tok)
                break
        else:
            ch = moment_format[i]
            if ch.isalpha():
                return None
            out += re.escape(ch)
            i += 1
    return re.compile(f"^{out}$")


class Setup:
    def __init__(self, vault: Path, dry_run: bool):
        self.vault = vault
        self.dry_run = dry_run
        self.changes: list[str] = []

    def write(self, path: Path, text: str, what: str) -> None:
        self.changes.append(f"{what}: {path.relative_to(self.vault)}")
        if not self.dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def install_base(self, base_dir: str) -> None:
        target = self.vault / base_dir / "Tasks.base"
        existing = list(self.vault.rglob("Tasks.base"))
        if existing:
            print(f"= Tasks.base already exists at {existing[0].relative_to(self.vault)}; leaving it alone")
            return
        self.write(target, asset("Tasks.base"), "add base")

    def install_types(self) -> None:
        path = self.vault / TYPES_FILE
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"types": {}}
        types = data.setdefault("types", {})
        wanted = json.loads(asset("types.json"))["types"]
        added = {k: v for k, v in wanted.items() if k not in types}
        for k, v in wanted.items():
            if k in types and types[k] != v:
                print(f"! property '{k}' is already typed '{types[k]}' in your vault (sync expects '{v}'); kept yours")
        if not added:
            print("= property types already set")
            return
        types.update(added)
        self.write(path, json.dumps(data, indent=2) + "\n", f"set property types {sorted(added)}")

    def add_section(self, path: Path, what: str) -> None:
        text = path.read_text(encoding="utf-8")
        if MARKER in text:
            return
        sep = "" if text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        self.write(path, text + sep + asset("daily-note-section.md"), what)

    def install_template(self, template: str | None) -> None:
        if not template:
            print("! no daily-note template configured; add the section yourself:\n" + asset("daily-note-section.md"))
            return
        path = self.vault / (template if template.endswith(".md") else f"{template}.md")
        if not path.exists():
            print(f"! template {path.relative_to(self.vault)} not found")
            return
        self.add_section(path, "add Tasks section to template")

    def backfill(self, folder: str, fmt: str) -> None:
        rx = date_regex(fmt)
        if rx is None:
            print(f"! daily-note format {fmt!r} is not supported for --backfill; skipping existing notes")
            return
        root = self.vault / folder
        for path in sorted(root.rglob("*.md")):
            rel = path.relative_to(root).with_suffix("").as_posix()
            if rx.match(rel) or rx.match(path.stem):
                self.add_section(path, "add Tasks section to daily note")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="nctasks-setup", description=__doc__.split("\n\n")[0])
    p.add_argument("vault", type=Path)
    p.add_argument("--base-dir", default="", help="vault folder for Tasks.base (default: vault root)")
    p.add_argument("--template", help="daily-note template path (default: from Daily notes settings)")
    p.add_argument("--daily-folder", help="daily notes folder (default: from Daily notes settings)")
    p.add_argument("--date-format", help="daily note file name format (default: from settings, else YYYY-MM-DD)")
    p.add_argument("--backfill", action="store_true", help="also add the Tasks section to existing daily notes")
    p.add_argument("--dry-run", action="store_true", help="show what would change")
    a = p.parse_args(argv)

    vault = a.vault.expanduser().resolve()
    if not (vault / ".obsidian").is_dir():
        sys.exit(f"{vault} does not look like an Obsidian vault (no .obsidian folder)")
    settings_path = vault / DAILY_SETTINGS
    settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}

    s = Setup(vault, a.dry_run)
    s.install_base(a.base_dir)
    s.install_types()
    s.install_template(a.template or settings.get("template"))
    if a.backfill:
        s.backfill(a.daily_folder or settings.get("folder", ""), a.date_format or settings.get("format") or "YYYY-MM-DD")

    head = f"Would make {len(s.changes)} change(s)" if a.dry_run else f"{len(s.changes)} change(s) made"
    print(f"\n{head}" + (":" if s.changes else ""))
    for c in s.changes:
        print(f"  {c}")


if __name__ == "__main__":
    main()
