"""Entry point: `python -m nctasks [--once] [--dry-run]`."""

from __future__ import annotations

import argparse
import logging
import signal
import threading
import time

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from .caldav import CalDAVClient
from .config import Config
from .engine import Engine
from .note import TMP_SUFFIX
from .state import State

log = logging.getLogger("nctasks")


class _Changes(FileSystemEventHandler):
    """Records when the tasks folder last changed, ignoring our own temp files."""

    def __init__(self) -> None:
        self.last_change = 0.0
        self.event = threading.Event()

    def on_any_event(self, event) -> None:
        paths = [getattr(event, "src_path", ""), getattr(event, "dest_path", "")]
        if all(not p or p.endswith(TMP_SUFFIX) or not p.endswith(".md") for p in paths):
            return
        self.last_change = time.monotonic()
        self.event.set()


def main() -> None:
    parser = argparse.ArgumentParser(prog="nctasks", description="Sync Nextcloud Tasks with Obsidian notes.")
    parser.add_argument("--once", action="store_true", help="run one sync cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="log changes without writing anything")
    args = parser.parse_args()

    cfg = Config.from_env()
    if args.dry_run:
        cfg.dry_run = True
    logging.basicConfig(level=cfg.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if not cfg.vault_path.is_dir():
        raise SystemExit(f"VAULT_PATH {cfg.vault_path} is not a directory")
    if not cfg.dry_run:
        cfg.tasks_path.mkdir(parents=True, exist_ok=True)

    client = CalDAVClient(cfg.calendar_home, cfg.nc_user, cfg.nc_password, verify=cfg.verify_tls)
    state = State(":memory:" if cfg.dry_run else cfg.state_db)
    engine = Engine(cfg, client, state)
    log.info("Syncing %s <-> %s every %ss%s", cfg.nc_url, cfg.tasks_path, cfg.poll_interval,
             " (dry run)" if cfg.dry_run else "")

    if args.once:
        engine.sync_once()
        return

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())

    changes = _Changes()
    observer = Observer()
    if cfg.tasks_path.exists():
        observer.schedule(changes, str(cfg.tasks_path), recursive=True)
        observer.start()

    engine.migrate_paths()
    engine._migrated = True
    next_pull = 0.0
    while not stop.is_set():
        now = time.monotonic()
        try:
            if now >= next_pull:
                engine.pull()
                engine.push()
                next_pull = now + cfg.poll_interval
                changes.event.clear()
            elif changes.event.is_set() and now - changes.last_change >= cfg.debounce:
                changes.event.clear()
                engine.push()
        except Exception:
            log.exception("Sync cycle failed; retrying next cycle")
            next_pull = time.monotonic() + cfg.poll_interval
        stop.wait(1.0)

    if observer.is_alive():
        observer.stop()
        observer.join()
    log.info("Stopped")


if __name__ == "__main__":
    main()
