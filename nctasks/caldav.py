"""Minimal CalDAV client covering what the sync needs.

Cost per poll when nothing changed: one PROPFIND on the calendar home that
returns every list's CTag. Lists are only re-read when their CTag changes.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from urllib.parse import unquote, urljoin, urlparse
from xml.etree import ElementTree as ET

import requests

log = logging.getLogger(__name__)

NS = {
    "d": "DAV:",
    "c": "urn:ietf:params:xml:ns:caldav",
    "cs": "http://calendarserver.org/ns/",
}


class CalDAVError(RuntimeError):
    pass


class PreconditionFailed(CalDAVError):
    """The object changed on the server since we last read it (HTTP 412)."""


@dataclass
class TaskList:
    href: str
    name: str
    ctag: str


@dataclass
class RemoteObject:
    href: str
    etag: str
    ics: str


def _clean_etag(etag: str | None) -> str:
    return (etag or "").strip()


class CalDAVClient:
    def __init__(self, calendar_home: str, user: str, password: str, verify: bool = True, timeout: float = 30):
        self.home = calendar_home if calendar_home.endswith("/") else calendar_home + "/"
        self.session = requests.Session()
        self.session.auth = (user, password)
        self.session.verify = verify
        self.session.headers["User-Agent"] = "nextcloud-tasks-obsidian"
        self.timeout = timeout
        parsed = urlparse(self.home)
        self.origin = f"{parsed.scheme}://{parsed.netloc}"

    # -- helpers -----------------------------------------------------------

    def _url(self, href: str) -> str:
        return urljoin(self.origin, href)

    def _request(self, method: str, url: str, **kw) -> requests.Response:
        resp = self.session.request(method, url, timeout=self.timeout, **kw)
        if resp.status_code == 412:
            raise PreconditionFailed(f"{method} {url}: precondition failed")
        if resp.status_code >= 400:
            raise CalDAVError(f"{method} {url}: HTTP {resp.status_code} {resp.text[:300]}")
        return resp

    def _xml(self, method: str, url: str, body: str, depth: str) -> ET.Element:
        resp = self._request(
            method,
            url,
            data=body.encode(),
            headers={"Depth": depth, "Content-Type": "application/xml; charset=utf-8"},
        )
        return ET.fromstring(resp.content)

    # -- reads -------------------------------------------------------------

    def task_lists(self) -> list[TaskList]:
        body = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:cs="http://calendarserver.org/ns/">
  <d:prop><d:resourcetype/><d:displayname/><cs:getctag/><c:supported-calendar-component-set/></d:prop>
</d:propfind>"""
        root = self._xml("PROPFIND", self.home, body, "1")
        return parse_task_lists(root)

    def etags(self, list_href: str) -> dict[str, str]:
        """href -> etag for every VTODO in the list."""
        body = """<?xml version="1.0" encoding="utf-8"?>
<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><d:getetag/></d:prop>
  <c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VTODO"/></c:comp-filter></c:filter>
</c:calendar-query>"""
        root = self._xml("REPORT", self._url(list_href), body, "1")
        out: dict[str, str] = {}
        for resp in root.findall("d:response", NS):
            href = unquote(resp.findtext("d:href", default="", namespaces=NS))
            etag = resp.findtext(".//d:getetag", default=None, namespaces=NS)
            if href and etag:
                out[href] = _clean_etag(etag)
        return out

    def fetch(self, list_href: str, hrefs: list[str]) -> list[RemoteObject]:
        if not hrefs:
            return []
        out: list[RemoteObject] = []
        for i in range(0, len(hrefs), 100):
            chunk = hrefs[i : i + 100]
            href_xml = "".join(f"<d:href>{_xml_escape(h)}</d:href>" for h in chunk)
            body = f"""<?xml version="1.0" encoding="utf-8"?>
<c:calendar-multiget xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><d:getetag/><c:calendar-data/></d:prop>{href_xml}
</c:calendar-multiget>"""
            root = self._xml("REPORT", self._url(list_href), body, "1")
            for resp in root.findall("d:response", NS):
                href = unquote(resp.findtext("d:href", default="", namespaces=NS))
                etag = resp.findtext(".//d:getetag", default=None, namespaces=NS)
                data = resp.findtext(".//c:calendar-data", default=None, namespaces=NS)
                if href and etag and data:
                    out.append(RemoteObject(href=href, etag=_clean_etag(etag), ics=data))
        return out

    def get(self, href: str) -> RemoteObject:
        resp = self._request("GET", self._url(href))
        return RemoteObject(href=href, etag=_clean_etag(resp.headers.get("ETag")), ics=resp.text)

    # -- writes ------------------------------------------------------------

    def put(self, href: str, ics: str, etag: str | None) -> str:
        """Update (etag given) or create (etag None) an object. Returns the new etag."""
        headers = {"Content-Type": "text/calendar; charset=utf-8"}
        headers["If-Match" if etag else "If-None-Match"] = etag or "*"
        resp = self._request("PUT", self._url(href), data=ics.encode("utf-8"), headers=headers)
        new_etag = _clean_etag(resp.headers.get("ETag"))
        if not new_etag:  # server may not return one; read it back
            new_etag = self.get(href).etag
        return new_etag

    def delete(self, href: str, etag: str | None) -> None:
        headers = {"If-Match": etag} if etag else {}
        try:
            self._request("DELETE", self._url(href), headers=headers)
        except CalDAVError as exc:
            if "HTTP 404" not in str(exc):
                raise

    @staticmethod
    def new_href(list_href: str, uid: str) -> str:
        safe = "".join(ch for ch in uid if ch.isalnum() or ch in "-_.") or uuid.uuid4().hex
        return f"{list_href.rstrip('/')}/{safe}.ics"


def _xml_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def parse_task_lists(root: ET.Element) -> list[TaskList]:
    lists: list[TaskList] = []
    for resp in root.findall("d:response", NS):
        href = unquote(resp.findtext("d:href", default="", namespaces=NS))
        for propstat in resp.findall("d:propstat", NS):
            status = propstat.findtext("d:status", default="", namespaces=NS)
            if " 200 " not in status:
                continue
            prop = propstat.find("d:prop", NS)
            if prop is None:
                continue
            rtype = prop.find("d:resourcetype", NS)
            if rtype is None or rtype.find("c:calendar", NS) is None:
                continue
            comps = prop.find("c:supported-calendar-component-set", NS)
            if comps is not None:
                names = {c.get("name") for c in comps.findall("c:comp", NS)}
                if "VTODO" not in names:
                    continue
            name = prop.findtext("d:displayname", default="", namespaces=NS) or href.rstrip("/").rsplit("/", 1)[-1]
            ctag = prop.findtext("cs:getctag", default="", namespaces=NS)
            lists.append(TaskList(href=href, name=name.strip(), ctag=ctag))
    return lists
