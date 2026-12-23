"""The control page's password."""

from __future__ import annotations

import json
import os
import threading

import httpx
import pytest
from typer.testing import CliRunner

from modelgear.cli import app as command
from modelgear.config import home
from modelgear.door import FREE_TRIES, STAY, Door, Refused, Wait
from modelgear.security import COOKIE, cookie_value, login_codes
from tests.conftest import TOKEN

GOOD, OTHER = "correct horse 1", "another one 22"


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def door(clock):
    return Door(TOKEN, clock)


@pytest.fixture
def page(stack):
    """A browser that opened the address, without the link."""
    with httpx.Client(
        base_url=stack.url, headers={"origin": stack.url}, timeout=15, verify=False
    ) as client:
        yield client


def link(page):
    page.get(f"/login?code={login_codes(TOKEN)[0]}")


def test_set_a_password_sign_out_and_in_again(page):
    assert page.get("/ui/session").json() == {"password": False, "signedIn": False}
    assert page.put("/ui/password", json={"password": GOOD}).status_code == 401, "needs the link"
    link(page)
    assert page.get("/ui/session").json() == {"password": False, "signedIn": True}
    assert page.put("/ui/password", json={"password": "short"}).status_code == 403
    reply = page.put("/ui/password", json={"password": GOOD})
    assert reply.status_code == 200 and "HttpOnly" in reply.headers["set-cookie"]
    assert page.get("/ui/api/state").status_code == 200

    old = page.cookies[COOKIE]
    assert page.delete("/ui/session").status_code == 200
    assert COOKIE not in page.cookies
    assert page.get("/ui/api/state").status_code == 401
    page.cookies.set(COOKIE, old)
    assert page.get("/ui/api/state").status_code == 401, "really signed out"

    page.cookies.clear()
    wrong = page.post("/ui/session", json={"password": OTHER})
    assert wrong.status_code == 403 and "set-cookie" not in wrong.headers
    assert page.post("/ui/session", json={"password": GOOD}).status_code == 200
    assert page.get("/ui/session").json() == {"password": True, "signedIn": True}
    assert page.get("/ui/api/state").status_code == 200


def test_the_link_does_not_get_past_a_password(page, stack):
    link(page)
    before = page.cookies[COOKIE]
    page.put("/ui/password", json={"password": GOOD})
    page.cookies.clear()
    link(page)
    assert COOKIE not in page.cookies
    page.cookies.set(COOKIE, before)
    assert page.get("/ui/api/state").status_code == 401, "a cookie from before must not work"
    assert before == cookie_value(TOKEN)
    # Agents use the token, which the password does not touch.
    assert stack.client.get("/v1/models").status_code == 200


@pytest.mark.parametrize("origin", ["http://127.0.0.1:1", None])
def test_other_pages_cannot_sign_in_or_out(page, origin):
    del page.headers["origin"]
    headers = {"origin": origin} if origin else {}
    for method in ("POST", "DELETE"):
        reply = page.request(method, "/ui/session", json={"password": GOOD}, headers=headers)
        assert reply.status_code == 403


def test_guessing_gets_slower(page):
    link(page)
    page.put("/ui/password", json={"password": GOOD})
    page.cookies.clear()
    codes = [
        page.post("/ui/session", json={"password": "guess"}).status_code for _ in range(FREE_TRIES)
    ]
    assert codes == [403] * (FREE_TRIES - 1) + [429]
    assert page.post("/ui/session", json={"password": GOOD}).status_code == 429


def test_a_guess_does_not_hold_up_other_requests(door, monkeypatch):
    cookie = door.set_password(GOOD)
    started, finish = threading.Event(), threading.Event()

    def slow(*_):
        started.set()
        return b"" if finish.wait(5) else b""

    monkeypatch.setattr("modelgear.door.scrypt", slow)
    guess = threading.Thread(target=lambda: pytest.raises(Refused, door.check, "guess"))
    guess.start()
    assert started.wait(5)
    answers = []
    reader = threading.Thread(target=lambda: answers.append(door.admits(cookie)))
    reader.start()
    reader.join(2)
    finish.set()
    guess.join(5)
    assert answers == [True]


def test_waiting_ends_and_grows(door, clock):
    door.set_password(GOOD)
    for _ in range(FREE_TRIES):
        with pytest.raises(Refused):
            door.check("guess")
    first = door.closed_until - clock.now
    clock.now = door.closed_until + 1
    with pytest.raises(Wait):
        door.check("guess")
    assert door.closed_until - clock.now > first
    clock.now = door.closed_until + 1
    door.check(GOOD)
    with pytest.raises(Refused, match="Wrong password"):
        door.check("guess")


def test_changing_it_needs_the_old_one_and_signs_others_out(door):
    door.set_password(GOOD)
    other = door.sign_in(GOOD)
    with pytest.raises(Refused):
        door.set_password(OTHER)
    with pytest.raises(Refused):
        door.set_password(OTHER, "guess")
    mine = door.set_password(OTHER, GOOD)
    assert door.admits(mine) and not door.admits(other)


def test_signing_in_lasts_a_month(door, clock):
    cookie = door.set_password(GOOD)
    clock.now += STAY - 1
    assert door.admits(cookie) and Door(TOKEN, clock).admits(cookie), "also after a restart"
    clock.now += 2
    assert not door.admits(cookie)


def test_nothing_useful_is_saved(door):
    cookie = door.set_password(GOOD)
    saved = door.path.read_text()
    assert GOOD not in saved and cookie not in saved and TOKEN not in saved
    first = json.loads(saved)
    door.set_password(GOOD, GOOD)
    assert json.loads(door.path.read_text())["hash"] != first["hash"], "salted"
    if os.name == "posix":
        assert door.path.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("text", ["", "{", "[]", "{}", '{"salt": "a"}', "null"])
def test_a_damaged_file_lets_nobody_in(door, text):
    door.path.parent.mkdir(parents=True, exist_ok=True)
    door.path.write_text(text)
    assert door.has_password and not door.admits(cookie_value(TOKEN))
    with pytest.raises(Refused, match="modelgear password"):
        door.sign_in(GOOD)


def test_a_forgotten_password_is_replaced_from_the_terminal(door):
    cookie = door.set_password(GOOD)
    for _ in range(FREE_TRIES):
        with pytest.raises(Refused):
            door.check("guess")
    run = CliRunner().invoke(command, ["password"], input=f"{OTHER}\n{OTHER}\n")
    assert run.exit_code == 0 and OTHER not in run.output
    assert not door.admits(cookie)
    door.check(OTHER)  # the wait is over too
    fresh = Door(TOKEN)
    assert fresh.admits(fresh.sign_in(OTHER)) and (home() / "page.json").exists()
    short = CliRunner().invoke(command, ["password"], input="abc\nabc\n")
    assert short.exit_code == 1 and "at least 8" in short.output
