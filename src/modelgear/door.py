"""The control page's password, and who is signed in.

Kept in page.json in modelgear's folder: a salted scrypt hash of the password, and a hash of each
signed-in browser's cookie. Neither can be turned back into what the person typed or the browser
holds. Agents are not affected: they use the local token.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path

from modelgear.config import ConfigError, home, write_private
from modelgear.security import cookie_value, same

log = logging.getLogger("modelgear")

SHORTEST, LONGEST = 8, 200
STAY = 30 * 86400  # how long a browser stays signed in
BROWSERS = 20  # signed in at once; the oldest is dropped
FREE_TRIES = 5
LONGEST_WAIT = 900
# 32 MB of memory and a noticeable part of a second for each guess.
COST = {"n": 2**15, "r": 8, "p": 1}


class Refused(Exception):
    """Shown to the person as it is."""


class Wait(Refused):
    """Too many wrong passwords."""


def scrypt(password: str, salt: bytes, cost: dict[str, int]) -> bytes:
    room = 256 * cost["n"] * cost["r"]
    return hashlib.scrypt(password.encode(), salt=salt, maxmem=room, dklen=32, **cost)


def fingerprint(cookie: str) -> str:
    return hashlib.sha256(cookie.encode()).hexdigest()


class Door:
    def __init__(self, token: str, clock: Callable[[], float] = time.time) -> None:
        self.path: Path = home() / "page.json"
        self.token = token
        self.clock = clock
        self.lock = threading.RLock()  # one sign-in or change at a time
        # Held only for a moment, as every request from the page needs it.
        self.reading = threading.Lock()
        self.wrong = 0
        self.closed_until = 0.0
        self.seen: tuple[int, int] | None = None
        self.data: dict = {}

    def read(self) -> dict:
        """The file as it is now, as `modelgear password` can change it while the router runs."""
        with self.reading:
            try:
                stat = self.path.stat()
            except FileNotFoundError:
                self.seen, self.data = None, {}
                return self.data
            mark = stat.st_mtime_ns, stat.st_size
            if mark != self.seen:
                try:
                    data = json.loads(self.path.read_text("utf-8"))
                    base64.b64decode(data["salt"], validate=True)
                    base64.b64decode(data["hash"], validate=True)
                    if not isinstance(data["cost"], dict) or not isinstance(data["browsers"], dict):
                        raise ValueError
                except (ValueError, KeyError, TypeError):
                    # Never treat a damaged file as "no password".
                    log.warning("%s is damaged. Set a new password: modelgear password", self.path)
                    data = {"damaged": True, "browsers": {}}
                if data.get("hash") != self.data.get("hash"):
                    self.wrong, self.closed_until = 0, 0.0  # a new password starts afresh
                self.seen, self.data = mark, data
            return self.data

    def write(self, data: dict) -> None:
        write_private(self.path, json.dumps(data, indent=1).encode())
        with self.reading:
            self.seen = None

    @property
    def has_password(self) -> bool:
        return bool(self.read())

    def admits(self, cookie: str) -> bool:
        if not cookie:
            return False
        data = self.read()
        if not data:  # the link from `modelgear ui` lets the person in to set one
            return same(cookie, cookie_value(self.token))
        until = data["browsers"].get(fingerprint(cookie))
        return isinstance(until, int | float) and until > self.clock()

    def matches(self, password: str) -> bool:
        data = self.read()
        if data.get("damaged"):
            raise Refused(
                "The saved password cannot be read. Set a new one: run modelgear password"
            )
        found = scrypt(password, base64.b64decode(data["salt"]), data["cost"])
        return secrets.compare_digest(found, base64.b64decode(data["hash"]))

    def check(self, password: str) -> None:
        """Raises Refused unless this is the password. Slower after each wrong one."""
        with self.lock:  # one guess at a time, so many at once gain nothing
            wait = self.closed_until - self.clock()
            if wait > 0:
                raise Wait(f"Too many wrong passwords. Try again in {spoken(wait)}.")
            if len(password) <= LONGEST and self.matches(password):
                self.wrong = 0
                return
            self.wrong += 1
            if self.wrong >= FREE_TRIES:
                pause = min(30 * 2 ** (self.wrong - FREE_TRIES), LONGEST_WAIT)
                self.closed_until = self.clock() + pause
                raise Wait(f"Wrong password. Try again in {spoken(pause)}.")
            raise Refused("Wrong password.")

    def sign_in(self, password: str) -> str:
        """Gives the browser's new cookie."""
        with self.lock:
            if not self.has_password:
                raise Refused("There is no password yet. Run: modelgear ui")
            self.check(password)
            return self.remember(dict(self.read()))

    def remember(self, data: dict) -> str:
        now = self.clock()
        cookie = secrets.token_urlsafe(32)
        browsers = {k: v for k, v in data["browsers"].items() if v > now}
        browsers[fingerprint(cookie)] = int(now + STAY)
        data["browsers"] = dict(list(browsers.items())[-BROWSERS:])
        self.write(data)
        return cookie

    def sign_out(self, cookie: str) -> None:
        with self.lock:
            data = dict(self.read())
            if data and fingerprint(cookie) in data["browsers"]:
                data["browsers"] = {
                    k: v for k, v in data["browsers"].items() if k != fingerprint(cookie)
                }
                self.write(data)

    def set_password(self, password: str, current: str | None = None, *, force=False) -> str:
        """Signs every other browser out. Gives this one's new cookie."""
        with self.lock:
            if self.has_password and not force:
                self.check(current or "")
            if len(password) < SHORTEST:
                raise Refused(f"Use at least {SHORTEST} characters.")
            if len(password) > LONGEST:
                raise Refused(f"Use at most {LONGEST} characters.")
            salt = secrets.token_bytes(16)
            data = {
                "salt": base64.b64encode(salt).decode(),
                "hash": base64.b64encode(scrypt(password, salt, COST)).decode(),
                "cost": COST,
                "browsers": {},
            }
            try:
                cookie = self.remember(data)
            except OSError as error:
                raise ConfigError(f"The password could not be saved: {error}") from None
            self.wrong, self.closed_until = 0, 0.0
            return cookie


def spoken(seconds: float) -> str:
    if seconds > 90:
        return f"{round(seconds / 60)} minutes"
    return f"{max(1, round(seconds))} seconds"
