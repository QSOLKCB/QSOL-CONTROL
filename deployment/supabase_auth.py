"""Supabase decides access on every request. No JWT decoding or admin key."""
from __future__ import annotations

import http.client
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from uuid import UUID

BEARER = re.compile(r"Bearer ([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)", re.ASCII | re.I)
COOKIE = "__Host-qsol-session"
LIFETIME = 3600
SESSION_LIMIT = 256


class AuthUnavailable(Exception):
    """The verifier did not return a trustworthy decision."""


class AccessDenied(Exception):
    """A session was refused by Auth or the operator policy."""

    def __init__(self, status: int):
        self.status = status


@dataclass(frozen=True)
class Supabase:
    url: str
    publishable_key: str = field(repr=False)

    def __post_init__(self):
        if not re.fullmatch(r"https://[a-z0-9]{20}\.supabase\.co", self.url):
            raise ValueError("expected a hosted Supabase project URL")
        if not re.fullmatch(r"sb_publishable_[a-zA-Z0-9_-]{20,128}", self.publishable_key):
            raise ValueError("a Supabase publishable key is required")

    def _post(self, path: str, token: str) -> tuple[int, bytes]:
        # Exact HTTPS destination, no redirects, proxies, cookies or client fields.
        conn = http.client.HTTPSConnection(self.url.removeprefix("https://"), timeout=6)
        try:
            conn.request("POST", path, b"{}", {
                "apikey": self.publishable_key, "Authorization": "Bearer " + token,
                "Content-Type": "application/json", "Accept": "application/json",
                "Cache-Control": "no-store",
            })
            response = conn.getresponse()
            return response.status, response.read(512)
        except (OSError, http.client.HTTPException, ValueError):
            raise AuthUnavailable from None
        finally:
            conn.close()

    def verify(self, token: str) -> str:
        status, raw = self._post("/rest/v1/rpc/qsol_current_operator", token)
        if status in (401, 403):
            raise AccessDenied(status)
        if status != 200 or len(raw) >= 512:
            raise AuthUnavailable
        try:
            value = json.loads(raw)
            if value is None:
                raise AccessDenied(403)
            if not isinstance(value, str) or str(UUID(value)) != value:
                raise AuthUnavailable
            return value
        except (ValueError, RecursionError):
            raise AuthUnavailable from None

    def logout(self, token: str) -> bool:
        try:
            status, _ = self._post("/auth/v1/logout?scope=local", token)
            return status in (200, 204)
        except AuthUnavailable:
            return False


class Sessions:
    """Only an opaque random handle reaches the cookie. No persistent token store."""

    def __init__(self):
        self._lock = threading.Lock()
        self._items: dict[str, tuple[float, str]] = {}

    def create(self, token: str, previous: str | None) -> str:
        with self._lock:
            now = time.monotonic()
            self._items = {k: v for k, v in self._items.items()
                           if v[0] > now and k != previous}
            if len(self._items) >= SESSION_LIMIT:
                raise AuthUnavailable
            handle = secrets.token_urlsafe(32)
            self._items[handle] = (now + LIFETIME, token)
            return handle

    def lookup(self, handle: str | None, *, remove: bool = False) -> str | None:
        if handle is None:
            return None
        with self._lock:
            deadline, token = self._items.get(handle, (0, None))
            expired = time.monotonic() >= deadline
            if remove or expired:
                self._items.pop(handle, None)
            return None if expired else token
