"""Small tasks: one obvious step each, by the guide in training/README.md.

Written, labelled and checked before looking at where modelgear sends them. `typed` is what a
person would type; `files` are what an agent would have read. `solution` proves the tests can pass.
"""

SMALL = [
    dict(
        id="rename-field",
        typed="rename qty to quantity in the OrderLine class and everywhere it's used",
        files={
            "orders.py": """from dataclasses import dataclass


@dataclass
class OrderLine:
    sku: str
    qty: int
    price: int  # in cents

    def total(self):
        return self.qty * self.price


def count_items(lines):
    return sum(line.qty for line in lines)


def describe(line):
    return f"{line.qty} x {line.sku}"
"""
        },
        tests="""
from orders import OrderLine, count_items, describe
a = OrderLine(sku="A1", quantity=3, price=250)
assert a.total() == 750 and not hasattr(a, "qty")
assert count_items([a, OrderLine("B2", 2, 10)]) == 5
assert describe(a) == "3 x A1"
""",
        solution=lambda f: {"orders.py": f["orders.py"].replace("qty", "quantity")},
    ),
    dict(
        id="dry-run-flag",
        typed="add a --dry-run flag to cleanup.py that prints the files it would delete, one per "
        "line, without deleting them",
        files={
            "cleanup.py": """import argparse
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("folder")
    parser.add_argument("--suffix", default=".tmp")
    args = parser.parse_args(argv)
    for path in sorted(Path(args.folder).iterdir()):
        if path.suffix == args.suffix:
            path.unlink()


if __name__ == "__main__":
    main()
"""
        },
        tests="""
import contextlib, io, pathlib, tempfile
from cleanup import main
d = pathlib.Path(tempfile.mkdtemp())
for n in ("a.tmp", "b.tmp", "c.txt"): (d / n).write_text("x")
out = io.StringIO()
with contextlib.redirect_stdout(out): main([str(d), "--dry-run"])
assert len(list(d.iterdir())) == 3
lines = out.getvalue().strip().splitlines()
assert len(lines) == 2 and "a.tmp" in lines[0] and "b.tmp" in lines[1]
main([str(d)])
assert [p.name for p in d.iterdir()] == ["c.txt"]
""",
        solution=lambda f: {
            "cleanup.py": f["cleanup.py"]
            .replace(
                "    args = parser",
                '    parser.add_argument("--dry-run", action="store_true")\n    args = parser',
            )
            .replace(
                "            path.unlink()",
                "            if args.dry_run:\n                print(path)\n"
                "            else:\n                path.unlink()",
            )
        },
    ),
    dict(
        id="which-port",
        typed="which port does staging listen on?",
        files={
            "settings.py": """BASE = {"host": "0.0.0.0", "port": 8080, "workers": 2}
OVERRIDES = {
    "dev": {"port": 3000},
    "staging": {"port": 8443, "workers": 4},
    "production": {"port": 443, "workers": 16},
}


def settings(name):
    return {**BASE, **OVERRIDES.get(name, {})}
"""
        },
        answer=r"8443",
        solution="8443",
    ),
    dict(
        id="what-returned",
        typed="what does chunks([1,2,3,4,5], 2) return?",
        files={
            "util.py": """def chunks(items, size):
    out = []
    for start in range(0, len(items), size):
        out.append(items[start:start + size])
    return out
"""
        },
        answer=r"\[\[1,2\],\[3,4\],\[5\]\]",
        solution="[[1, 2], [3, 4], [5]]",
    ),
    dict(
        id="iso-date",
        typed="write iso_date(text) in dates.py that turns '23 Dec 2026' into '2026-12-23'",
        files={"dates.py": '"""Date helpers."""\n'},
        tests="""
from dates import iso_date
assert iso_date("23 Dec 2026") == "2026-12-23"
assert iso_date("1 Jan 1999") == "1999-01-01"
assert iso_date("09 Sep 2020") == "2020-09-09"
""",
        solution={
            "dates.py": "from datetime import datetime\n\n\ndef iso_date(text):\n"
            '    return datetime.strptime(text, "%d %b %Y").date().isoformat()\n'
        },
    ),
    dict(
        id="fix-typo",
        typed="fix the spelling mistake in the error message",
        files={
            "upload.py": """LIMIT = 10


class TooLarge(Exception):
    pass


def check(size):
    if size > LIMIT:
        raise TooLarge(f"File not recieved: {size} MB is over the {LIMIT} MB limit")
    return True
"""
        },
        tests="""
from upload import check, TooLarge
assert check(10) is True
try: check(11)
except TooLarge as e: assert str(e) == "File not received: 11 MB is over the 10 MB limit", e
else: raise AssertionError
""",
        solution=lambda f: {"upload.py": f["upload.py"].replace("recieved", "received")},
    ),
    dict(
        id="sort-scores",
        typed="sort the leaderboard by score, highest first, and by name when scores are equal",
        files={
            "board.py": '''def leaderboard(players):
    """players: list of {"name": str, "score": int}"""
    return players
'''
        },
        tests="""
from board import leaderboard
p = [dict(name=n, score=s) for n, s in (("Zoe", 5), ("Al", 9), ("Bo", 5), ("Cy", 0))]
assert [x["name"] for x in leaderboard(p)] == ["Al", "Bo", "Zoe", "Cy"]
assert leaderboard([]) == []
""",
        solution={
            "board.py": "def leaderboard(players):\n"
            '    return sorted(players, key=lambda p: (-p["score"], p["name"]))\n'
        },
    ),
    dict(
        id="guest-greeting",
        typed="make greet() say 'Hello, guest' when the name is missing or blank",
        files={"greet.py": 'def greet(name=None):\n    return f"Hello, {name}"\n'},
        tests="""
from greet import greet
assert greet("Mina") == "Hello, Mina"
for blank in (None, "", "   "): assert greet(blank) == "Hello, guest"
assert greet() == "Hello, guest"
""",
        solution={
            "greet.py": "def greet(name=None):\n    if not name or not name.strip():\n"
            '        name = "guest"\n    return f"Hello, {name}"\n'
        },
    ),
    dict(
        id="change-constants",
        typed="set the retry limit to 5 and the timeout to 30 seconds",
        files={
            "client.py": """RETRY_LIMIT = 3
TIMEOUT_MS = 10_000
BACKOFF_MS = 250


def worst_case_ms():
    return RETRY_LIMIT * (TIMEOUT_MS + BACKOFF_MS)
"""
        },
        tests="""
import client
assert (client.RETRY_LIMIT, client.TIMEOUT_MS, client.BACKOFF_MS) == (5, 30_000, 250)
assert client.worst_case_ms() == 151_250
""",
        solution=lambda f: {
            "client.py": f["client.py"].replace("= 3\n", "= 5\n").replace("10_000", "30_000")
        },
    ),
    dict(
        id="env-variable",
        typed="read the API url from the API_URL env var, keeping the current one as the default",
        files={
            "api.py": """API_URL = "https://api.example.com/v1"


def endpoint(path):
    return f"{API_URL}/{path}"
"""
        },
        tests="""
import importlib, os
os.environ.pop("API_URL", None)
import api
assert api.endpoint("users") == "https://api.example.com/v1/users"
os.environ["API_URL"] = "http://localhost:9"
importlib.reload(api)
assert api.endpoint("users") == "http://localhost:9/users"
""",
        solution=lambda f: {
            "api.py": "import os\n\n"
            + f["api.py"].replace(
                '"https://api.example.com/v1"',
                'os.environ.get("API_URL", "https://api.example.com/v1")',
            )
        },
    ),
    dict(
        id="slugify",
        typed="write slugify(title) in text.py: lowercase letters and digits, words joined by "
        "single dashes, no dashes at the ends",
        files={"text.py": '"""Text helpers."""\n'},
        tests="""
from text import slugify
assert slugify("Hello, World!") == "hello-world"
assert slugify("  10 Tips -- for   Python 3 ") == "10-tips-for-python-3"
assert slugify("!!!") == ""
""",
        solution={
            "text.py": "import re\n\n\ndef slugify(title):\n"
            '    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")\n'
        },
    ),
    dict(
        id="who-calls",
        typed="which functions call release_lock()? just list their names",
        files={
            "jobs.py": """def release_lock(job):
    job.locked = False


def finish(job):
    job.done = True
    release_lock(job)


def pause(job):
    job.paused = True


def cancel(job):
    job.cancelled = True
    release_lock(job)


def retry(job):
    # release_lock is called by cancel
    cancel(job)
    job.tries += 1
"""
        },
        answer=r"(finish(\(\))?,(and)?cancel(\(\))?|cancel(\(\))?,(and)?finish(\(\))?)",
        solution="finish, cancel",
    ),
    dict(
        id="status-404",
        typed="return a 404 instead of a 500 when the user doesn't exist",
        files={
            "views.py": '''USERS = {"1": {"name": "Ada"}}


def get_user(user_id):
    """Returns (status, body)."""
    try:
        return 200, USERS[user_id]
    except Exception as error:
        return 500, {"error": str(error)}
'''
        },
        tests="""
import views
assert views.get_user("1") == (200, {"name": "Ada"})
assert views.get_user("2")[0] == 404
class Broken(dict):
    def __getitem__(self, k): raise RuntimeError("db down")
    def get(self, *a): raise RuntimeError("db down")
    def __contains__(self, k): raise RuntimeError("db down")
views.USERS = Broken()
assert views.get_user("1")[0] == 500
""",
        solution=lambda f: {
            "views.py": f["views.py"].replace(
                "    except Exception",
                '    except KeyError:\n        return 404, {"error": "not found"}\n'
                "    except Exception",
            )
        },
    ),
    dict(
        id="read-csv",
        typed="add load_people(path) to people.py: read the csv into a list of dicts, with age as "
        "a number",
        files={
            "people.py": '"""Reads people.csv."""\n',
            "people.csv": "name,age,city\nAda,36,London\nLin,29,Taipei\n",
        },
        tests="""
from people import load_people
assert load_people("people.csv") == [
    {"name": "Ada", "age": 36, "city": "London"}, {"name": "Lin", "age": 29, "city": "Taipei"}]
open("q.csv", "w").write('name,age,city\\n"Lee, Jo",40,Oslo\\n')
assert load_people("q.csv") == [{"name": "Lee, Jo", "age": 40, "city": "Oslo"}]
""",
        solution={
            "people.py": "import csv\n\n\ndef load_people(path):\n"
            '    with open(path, newline="") as file:\n'
            '        return [{**row, "age": int(row["age"])} for row in csv.DictReader(file)]\n'
        },
    ),
]
