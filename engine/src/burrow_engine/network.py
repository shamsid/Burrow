"""The network gate: the one way the engine reaches the internet.

Every outgoing request names a purpose. Offline mode (on by default) refuses
all of them (M1-18), and each purpose may only reach its own hosts. Milestone 1
has two purposes: ``model_download`` (model files from Hugging Face and the
storage hosts it redirects to) and ``update_check`` (M1-23: the signed update
feed the desktop shell was built with). Addresses on this computer (used by the
test suite's file server) are always allowed, since they never leave the machine.

M1-19: a purpose also needs the person's consent, given after the screens
show its notice: where the request goes and what it sends. Until then the
gate refuses with ``NoticeNeeded``. Every request that would leave the
computer, allowed or refused, is written to ``network_log``.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx
from sqlalchemy import text

from burrow_engine.ids import now_ms, uuid7

log = logging.getLogger(__name__)

USER_AGENT = "Burrow (model download)"
RECENT_LOG = 20


@dataclass(frozen=True)
class Purpose:
    id: str
    label: str
    destination: str
    hosts: tuple[str, ...]
    sends: str


# Hugging Face serves files from huggingface.co, then redirects large ones to
# its storage hosts. Matched on the host name or any subdomain of it.
MODEL_DOWNLOAD = Purpose(
    id="model_download",
    label="Model downloads",
    destination="Hugging Face",
    hosts=("huggingface.co", "hf.co"),
    sends=(
        "The name of the model file and your computer's internet address. "
        "Never your files, their text, your questions or your answers."
    ),
)

# M1-23. The desktop shell knows its update feed from the release build and
# passes the feed's host names in BURROW_UPDATE_HOSTS when it starts the
# engine. Builds without a feed (development, tests) have no update purpose.
UPDATE_HOSTS_ENV = "BURROW_UPDATE_HOSTS"
_HOST_NAME = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
UPDATE_SENDS = (
    "The Burrow version you have, your operating system and processor type, and your "
    "computer's internet address. Never your files, their text, your questions or your answers."
)


def update_hosts() -> tuple[str, ...]:
    raw = os.environ.get(UPDATE_HOSTS_ENV, "")
    hosts = (h.strip().lower() for h in raw.split(","))
    return tuple(dict.fromkeys(h for h in hosts if _HOST_NAME.match(h)))


def purposes() -> dict[str, Purpose]:
    """Every purpose this build can use, read fresh so tests can set the update hosts."""
    found = {MODEL_DOWNLOAD.id: MODEL_DOWNLOAD}
    hosts = update_hosts()
    if hosts:
        found["update_check"] = Purpose(
            id="update_check",
            label="Update checks",
            destination="Burrow's update server",
            hosts=hosts,
            sends=UPDATE_SENDS,
        )
    return found


class OfflineModeOn(RuntimeError):
    """Offline mode is on, so nothing may leave this computer."""


class HostNotAllowed(RuntimeError):
    """The address isn't one this purpose may reach."""


class NoticeNeeded(RuntimeError):
    """The person hasn't yet seen and accepted this purpose's notice (M1-19)."""

    def __init__(self, purpose: str):
        super().__init__(f"The notice for {purpose} hasn't been accepted")
        self.purpose = purpose


def is_loopback(url: str) -> bool:
    host = urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _address(url: str) -> str:
    """The address to name in a message: its host, or the URL without its query
    (which can hold a download token) when there is no host."""
    parsed = urlparse(url)
    if parsed.hostname:
        return parsed.hostname.lower()
    return url.split("?", 1)[0] or "an empty address"


def host_allowed(purpose: str, url: str) -> bool:
    parsed = urlparse(url)
    if is_loopback(url):
        return True
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    known = purposes().get(purpose)
    hosts = known.hosts if known else ()
    return any(host == h or host.endswith("." + h) for h in hosts)


class NetworkGate:
    def __init__(
        self,
        offline_mode: Callable[[], bool],
        consented: Callable[[str], bool] | None = None,
        record: Callable[[str, str, bool], None] | None = None,
        db=None,
    ):
        self._offline_mode = offline_mode
        self._consented = consented or (lambda _purpose: False)
        self._record = record
        self._db = db

    @classmethod
    def from_db(cls, db) -> NetworkGate:
        def offline() -> bool:
            with db.connect() as conn:
                value = conn.execute(
                    text("SELECT value FROM settings WHERE key = 'offline_mode'")
                ).scalar()
            return True if value is None else bool(json.loads(value))

        def consented(purpose: str) -> bool:
            with db.connect() as conn:
                return bool(
                    conn.execute(
                        text("SELECT 1 FROM consents WHERE purpose = :p AND revoked_at IS NULL"),
                        {"p": purpose},
                    ).first()
                )

        def record(purpose: str, host: str, allowed: bool) -> None:
            try:
                with db.begin() as conn:
                    conn.execute(
                        text(
                            "INSERT INTO network_log (id, purpose, host, allowed, at)"
                            " VALUES (:id, :p, :h, :a, :at)"
                        ),
                        {"id": uuid7(), "p": purpose, "h": host, "a": int(allowed), "at": now_ms()},
                    )
            except Exception:  # the log must never stop or allow a request by itself
                log.exception("Couldn't write the network log")

        return cls(offline, consented, record, db)

    def offline(self) -> bool:
        return self._offline_mode()

    def consented(self, purpose: str) -> bool:
        return self._consented(purpose)

    def check(self, purpose: str, url: str) -> None:
        if purpose not in purposes():
            raise HostNotAllowed(f"Unknown network purpose {purpose!r}")
        if is_loopback(url):
            return  # never leaves this computer
        host = (urlparse(url).hostname or "").lower()
        try:
            if self.offline():
                raise OfflineModeOn("Offline mode is on")
            if not host_allowed(purpose, url):
                raise HostNotAllowed(f"{_address(url)} isn't allowed for {purpose}")
            if not self.consented(purpose):
                raise NoticeNeeded(purpose)
        except (OfflineModeOn, HostNotAllowed, NoticeNeeded):
            self._log(purpose, host, False)
            raise
        self._log(purpose, host, True)

    def _log(self, purpose: str, host: str, allowed: bool) -> None:
        if self._record is not None:
            self._record(purpose, host, allowed)

    # Notices and consents (M1-19), for the screens ------------------------------

    def grant(self, purpose: str) -> None:
        known = purposes()
        if purpose not in known:
            raise KeyError(purpose)
        if self.consented(purpose):
            return
        with self._db.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO consents (id, purpose, provider, granted_at)"
                    " VALUES (:id, :p, :provider, :now)"
                ),
                {
                    "id": uuid7(),
                    "p": purpose,
                    "provider": known[purpose].destination,
                    "now": now_ms(),
                },
            )

    def revoke(self, purpose: str) -> None:
        if purpose not in purposes():
            raise KeyError(purpose)
        with self._db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE consents SET revoked_at = :now"
                    " WHERE purpose = :p AND revoked_at IS NULL"
                ),
                {"p": purpose, "now": now_ms()},
            )

    def summary(self) -> dict:
        """Offline mode, each purpose with its notice and consent, and recent requests."""
        with self._db.connect() as conn:
            granted = {
                r.purpose: r.granted_at
                for r in conn.execute(
                    text(
                        "SELECT purpose, MAX(granted_at) AS granted_at FROM consents"
                        " WHERE revoked_at IS NULL GROUP BY purpose"
                    )
                )
            }
            recent = [
                {"purpose": r.purpose, "host": r.host, "allowed": bool(r.allowed), "at": r.at}
                for r in conn.execute(
                    text(
                        "SELECT purpose, host, allowed, at FROM network_log"
                        " ORDER BY at DESC, rowid DESC LIMIT :n"
                    ),
                    {"n": RECENT_LOG},
                )
            ]
        return {
            "offline_mode": self.offline(),
            "purposes": [
                {
                    "id": p.id,
                    "label": p.label,
                    "destination": p.destination,
                    "hosts": list(p.hosts),
                    "sends": p.sends,
                    "allowed_since": granted.get(p.id),
                }
                for p in purposes().values()
            ],
            "recent": recent,
        }

    def client(self, purpose: str, url: str, timeout: httpx.Timeout) -> httpx.Client:
        """A client for one request. Redirects are checked against the same rules."""
        self.check(purpose, url)
        checked = [url]

        # Every request the client sends after the first is a redirect. The
        # request hook sees its URL already resolved against the one before, so
        # a relative Location such as "/x" is checked as the address it really is.
        # (A response hook runs before httpx has built the next request.)
        def on_request(request: httpx.Request) -> None:
            target = str(request.url)
            if checked:
                first = checked.pop()
                if target == first:
                    return
            self.check(purpose, target)

        return httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
            # Proxies set on this computer apply to internet downloads, not loopback.
            trust_env=not is_loopback(url),
            event_hooks={"request": [on_request]},
        )
