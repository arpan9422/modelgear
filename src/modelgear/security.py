"""Keeps other programs, and web pages, from using the proxy and the keys behind it."""

from __future__ import annotations

import hmac
from datetime import UTC, datetime, timedelta
from http.cookies import CookieError, SimpleCookie
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from modelgear.config import LOOPBACK
from modelgear.keys import is_subscription_token

if TYPE_CHECKING:
    from modelgear.door import Door

OPEN_PATHS = {"/healthz", "/api/hello", "/", "/login"}
COOKIE = "modelgear"
# Where a browser signs in, out, or asks whether it is. Anyone may try, but no other page.
SESSION = "/ui/session"


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def derive(token: str, purpose: str) -> str:
    return hmac.new(token.encode(), purpose.encode(), "sha256").hexdigest()


def cookie_value(token: str) -> str:
    """What a browser holds until there is a password. It cannot be turned back into the token."""
    return derive(token, "browser")


def login_codes(token: str) -> list[str]:
    """Codes for the sign-in link, today's first. They change daily, as links end up in history."""
    today = datetime.now(UTC).date()
    return [derive(token, f"login {today - timedelta(days=n)}") for n in (0, 1)]


def error_response(status: int, kind: str, message: str) -> JSONResponse:
    """An error in the shape Anthropic clients expect."""
    return JSONResponse(
        {"type": "error", "error": {"type": kind, "message": message}}, status_code=status
    )


def hostname(value: str) -> str | None:
    try:
        parts = urlsplit(f"//{value}")
        if parts.username is not None or parts.path:
            return None
        return parts.hostname
    except ValueError:
        return None


def cookie_of(headers: Headers) -> str:
    try:
        cookie = SimpleCookie(headers.get("cookie", "")).get(COOKIE)
    except CookieError:
        return ""
    return cookie.value if cookie else ""


class LocalGuard:
    def __init__(self, app, token: str, door: Door) -> None:
        self.app = app
        self.token = token
        self.door = door

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return
        refusal = self.refuse(Headers(scope=scope), scope["path"], scope["method"])
        await (refusal or self.app)(scope, receive, send)

    def refuse(self, headers: Headers, path: str, method: str) -> JSONResponse | None:
        # A web page can resolve its own domain to 127.0.0.1; the Host header gives it away.
        if hostname(headers.get("host", "")) not in LOOPBACK:
            return error_response(403, "permission_error", "modelgear only answers on localhost")
        origin = headers.get("origin")
        if origin is not None and urlsplit(origin).hostname not in LOOPBACK:
            return error_response(403, "permission_error", "Requests from web pages are refused")
        if path in OPEN_PATHS or path.startswith("/assets/"):
            return None
        if path.startswith("/ui/"):
            return self.refuse_page(headers, path, method)

        scheme, _, bearer = headers.get("authorization", "").partition(" ")
        offered = [headers.get("x-api-key", "")]
        if scheme.lower() == "bearer":
            offered.append(bearer.strip())
        if any(same(o, self.token) for o in offered):
            return None
        if any(map(is_subscription_token, offered)):
            return error_response(
                401,
                "authentication_error",
                "modelgear does not accept Claude subscription logins. "
                "Run `modelgear attach claude-code` to connect with a local token.",
            )
        return error_response(
            401,
            "authentication_error",
            "Wrong or missing modelgear token. Run `modelgear attach claude-code` to reconnect.",
        )

    def refuse_page(self, headers: Headers, path: str, method: str) -> JSONResponse | None:
        """The page signs in with a cookie, which works for these paths only."""
        if path != SESSION and not self.door.admits(cookie_of(headers)):
            return error_response(401, "authentication_error", "Sign in first.")
        # Browsers share cookies between ports, so another local site could send ours.
        own = f"http://{headers['host']}"
        if method not in ("GET", "HEAD") and headers.get("origin") != own:
            return error_response(403, "permission_error", "Requests from other pages are refused")
        return None
