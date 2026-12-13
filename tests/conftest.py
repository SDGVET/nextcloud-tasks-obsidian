from __future__ import annotations

import itertools
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from nctasks.caldav import CalDAVError, PreconditionFailed, RemoteObject, TaskList
from nctasks.config import Config
from nctasks.engine import Engine
from nctasks.state import State

_counter = itertools.count(1)


class FakeServer:
    """In-memory stand-in for Nextcloud's CalDAV endpoint."""

    def __init__(self):
        self.lists: dict[str, dict] = {}

    def add_list(self, name: str) -> str:
        href = f"/remote.php/dav/calendars/me/{name.lower()}/"
        self.lists[href] = {"name": name, "ctag": "1", "objects": {}}
        return href

    def _bump(self, list_href: str) -> None:
        self.lists[list_href]["ctag"] = str(next(_counter))

    def _list_of(self, href: str) -> str:
        return href.rsplit("/", 1)[0] + "/"

    # server-side edits, as another client would make them
    def store(self, list_href: str, uid: str, ics: str) -> str:
        href = f"{list_href}{uid}.ics"
        self.lists[list_href]["objects"][href] = (f'"{next(_counter)}"', ics)
        self._bump(list_href)
        return href

    def remove(self, href: str) -> None:
        lh = self._list_of(href)
        del self.lists[lh]["objects"][href]
        self._bump(lh)

    def ics(self, href: str) -> str:
        return self.lists[self._list_of(href)]["objects"][href][1]

    # client API used by the engine
    def task_lists(self):
        return [TaskList(h, d["name"], d["ctag"]) for h, d in self.lists.items()]

    def etags(self, list_href):
        return {h: e for h, (e, _) in self.lists[list_href]["objects"].items()}

    def fetch(self, list_href, hrefs):
        objs = self.lists[list_href]["objects"]
        return [RemoteObject(h, objs[h][0], objs[h][1]) for h in hrefs if h in objs]

    def get(self, href):
        e, i = self.lists[self._list_of(href)]["objects"][href]
        return RemoteObject(href, e, i)

    def put(self, href, ics, etag):
        lh = self._list_of(href)
        objs = self.lists[lh]["objects"]
        if etag is None and href in objs:
            raise PreconditionFailed("exists")
        if etag is not None and (href not in objs or objs[href][0] != etag):
            raise PreconditionFailed("etag mismatch")
        new = f'"{next(_counter)}"'
        objs[href] = (new, ics)
        self._bump(lh)
        return new

    def delete(self, href, etag):
        lh = self._list_of(href)
        objs = self.lists[lh]["objects"]
        if href not in objs:
            return
        if etag and objs[href][0] != etag:
            raise PreconditionFailed("etag mismatch")
        del objs[href]
        self._bump(lh)


def vtodo(uid: str, summary: str, **props) -> str:
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN", "BEGIN:VTODO",
        f"UID:{uid}", f"SUMMARY:{summary}", "DTSTAMP:20261213T150000Z", "CREATED:20261213T150000Z",
        "X-APPLE-SORT-ORDER:42",
    ]
    lines += [f"{k.replace('_', '-')}:{v}" for k, v in props.items()]
    lines += ["END:VTODO", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"


@pytest.fixture
def env(tmp_path: Path):
    vault = tmp_path / "vault"
    vault.mkdir()
    cfg = Config(
        nc_url="https://cloud.example", nc_user="me", nc_password="x", vault_path=vault,
        tasks_dir="Life/Tasks", tz=ZoneInfo("America/Chicago"), state_db=tmp_path / "state.db",
    )
    server = FakeServer()
    engine = Engine(cfg, server, State(cfg.state_db))
    return cfg, server, engine
