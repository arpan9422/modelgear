"""Hard tasks, first half: a cause to find, several rules that interact, or data at risk.

Same shape as small_tasks.py. What a person types is short, as in real life; the difficulty is in
the files, where modelgear's classifier does not look.
"""

A = [
    dict(
        id="wrong-profile",
        typed="sometimes a user sees someone else's profile when the site is busy. find out why "
        "and fix it",
        files={
            "service.py": '''import asyncio


class ProfileService:
    """One instance is shared by every request."""

    def __init__(self, db):
        self.db = db
        self.cache = {}
        self.loading = {}
        self.user_id = None

    async def get(self, user_id):
        self.user_id = user_id
        if user_id in self.cache:
            return self.cache[user_id]
        if user_id not in self.loading:
            self.loading[user_id] = asyncio.ensure_future(self._load())
        profile = await self.loading[user_id]
        self.loading.pop(user_id, None)
        self.cache[self.user_id] = profile
        return profile

    async def _load(self):
        profile = await self.db.fetch(self.user_id)
        return {"id": self.user_id, "name": profile["name"]}
'''
        },
        tests="""
import asyncio
from service import ProfileService
class DB:
    def __init__(self): self.calls = []
    async def fetch(self, uid):
        self.calls.append(uid)
        await asyncio.sleep(0.03 if uid == 1 else 0.01)
        return {"name": f"user{uid}"}
async def main():
    db = DB(); s = ProfileService(db)
    got = await asyncio.gather(*(s.get(i % 5) for i in range(50)))
    for i, p in enumerate(got): assert p == {"id": i % 5, "name": f"user{i % 5}"}, p
    for i in range(5): assert (await s.get(i))["id"] == i
    assert sorted(db.calls) == [0, 1, 2, 3, 4], "one fetch per user"
asyncio.run(main())
""",
        solution={
            "service.py": """import asyncio


class ProfileService:
    def __init__(self, db):
        self.db = db
        self.cache = {}
        self.loading = {}

    async def get(self, user_id):
        if user_id in self.cache:
            return self.cache[user_id]
        if user_id not in self.loading:
            self.loading[user_id] = asyncio.ensure_future(self._load(user_id))
        try:
            profile = await self.loading[user_id]
        finally:
            self.loading.pop(user_id, None)
        self.cache[user_id] = profile
        return profile

    async def _load(self, user_id):
        profile = await self.db.fetch(user_id)
        return {"id": user_id, "name": profile["name"]}
"""
        },
    ),
    dict(
        id="cron-next",
        typed="implement next_run in cron.py as described in SPEC.md",
        files={
            "SPEC.md": """next_run(expression, after) returns the first datetime strictly later than
`after` (a naive datetime) that matches a five-field cron expression, with seconds and
microseconds zero.

Fields: minute 0-59, hour 0-23, day of month 1-31, month 1-12, day of week 0-7 (0 and 7 are Sunday).
Each field is a comma-separated list of: `*`, `n`, `a-b`, and any of those with a step: `*/s`,
`a-b/s`, and `n/s`, which means from n to the field's largest value in steps of s.
Months and weekdays may also be three-letter English names in any case (JAN, mon), also in ranges.
If both day fields are restricted (neither is exactly `*`), a day matches when EITHER matches.
Otherwise the restricted one decides.
Raise ValueError for anything malformed or out of range, for a step of 0, for a range that runs
backwards, and for an expression with no match in the next 8 years, such as 30 February.
It must be fast: under 50 ms for `0 0 29 2 *`.
""",
            "cron.py": "from datetime import datetime\n\n\ndef next_run(expression, after):\n"
            "    raise NotImplementedError\n",
        },
        tests="""
import time
from datetime import datetime as D
from cron import next_run as n
def eq(e, a, w): assert n(e, a) == w, (e, a, n(e, a), w)
eq("* * * * *", D(2026,1,1,0,0,30), D(2026,1,1,0,1))
eq("0 0 * * *", D(2026,1,1), D(2026,1,2))
eq("*/15 9-17 * * 1-5", D(2026,1,2,17,45), D(2026,1,5,9,0))
eq("5/20 * * * *", D(2026,1,1,0,26), D(2026,1,1,0,45))
eq("0 12 13 * 5", D(2026,1,1), D(2026,1,2,12))
eq("0 12 13 * *", D(2026,1,1), D(2026,1,13,12))
eq("0 0 * * 7", D(2026,1,1), D(2026,1,4))
eq("0 0 * * sun", D(2026,1,1), D(2026,1,4))
eq("0 0 * * 5-7", D(2026,1,3), D(2026,1,4))
eq("0 0 1 JAN,jul *", D(2026,1,1), D(2026,7,1))
eq("30 23 31 * *", D(2026,1,31,23,30), D(2026,3,31,23,30))
eq("0 0 1-10/3 * *", D(2026,1,4), D(2026,1,7))
eq("59 23 31 12 *", D(2026,12,31,23,59), D(2027,12,31,23,59))
t = time.perf_counter(); eq("0 0 29 2 *", D(2026,1,1), D(2028,2,29)); assert time.perf_counter() - t < 0.05
for bad in ("* * * *", "60 * * * *", "* 24 * * *", "* * 0 * *", "* * * 13 *", "* * * * 8", "*/0 * * * *",
            "5-1 * * * *", "a * * * *", "", "1,,2 * * * *", "0 0 30 2 *", "* * * * * *", "-1 * * * *"):
    try: r = n(bad, D(2026,1,1))
    except ValueError: continue
    raise AssertionError((bad, r))
""",
        solution={
            "cron.py": """from datetime import timedelta

MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
DAYS = "sun mon tue wed thu fri sat".split()


def value(text, names, first):
    if text.lower() in names:
        return names.index(text.lower()) + first
    if not (text.isascii() and text.isdigit()):
        raise ValueError(text)
    return int(text)


def field(text, low, high, names=(), first=0):
    names = list(names)
    out = set()
    for part in text.split(","):
        base, slash, step = part.partition("/")
        if slash and not (step.isascii() and step.isdigit() and int(step) > 0):
            raise ValueError(part)
        if base == "*":
            a, b = low, high
        elif "-" in base:
            a, _, b = base.partition("-")
            a, b = value(a, names, first), value(b, names, first)
        else:
            a = value(base, names, first)
            b = high if slash else a
        if not low <= a <= b <= high:
            raise ValueError(part)
        out.update(range(a, b + 1, int(step) if slash else 1))
    return out


def next_run(expression, after):
    parts = expression.split()
    if len(parts) != 5:
        raise ValueError(expression)
    minutes, hours = field(parts[0], 0, 59), field(parts[1], 0, 23)
    dom, months = field(parts[2], 1, 31), field(parts[3], 1, 12, MONTHS, 1)
    dow = {d % 7 for d in field(parts[4], 0, 7, DAYS, 0)}
    start = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    day = start.replace(hour=0, minute=0)
    for _ in range(8 * 366):
        a, b = day.day in dom, (day.weekday() + 1) % 7 in dow
        both = parts[2] != "*" and parts[4] != "*"
        if day.month in months and ((a or b) if both else (a and b)):
            for h in sorted(hours):
                for m in sorted(minutes):
                    found = day.replace(hour=h, minute=m)
                    if found >= start:
                        return found
        day += timedelta(days=1)
    raise ValueError("never runs")
"""
        },
    ),
    dict(
        id="cent-off",
        typed="the invoice total is sometimes a cent different from the sum of the lines people "
        "see. why? please fix it",
        files={
            "invoice.py": '''"""Prices are strings such as "19.99". Every result is a string with two decimals.

Rules from accounting:
- a line is quantity x price, less its discount in percent, rounded half up to the cent
- tax is worked out per rate, on the sum of the rounded lines with that rate, rounded half up
- total = the sum of the rounded lines + the sum of the rounded taxes
- split(total, n) shares a total in n parts that differ by at most one cent, larger ones first
"""


def line_total(line):
    amount = line["quantity"] * float(line["price"])
    amount -= amount * line.get("discount", 0) / 100
    return f"{amount:.2f}"


def total(lines):
    amount = 0
    for line in lines:
        value = line["quantity"] * float(line["price"])
        value -= value * line.get("discount", 0) / 100
        amount += value * (1 + line.get("tax", 0) / 100)
    return f"{amount:.2f}"


def split(amount, n):
    return [f"{float(amount) / n:.2f}"] * n
'''
        },
        tests="""
from decimal import Decimal as X
from invoice import line_total, total, split
assert line_total({"quantity": 1, "price": "1.005"}) == "1.01"
assert line_total({"quantity": 3, "price": "0.35", "discount": 50}) == "0.53"
assert line_total({"quantity": 1, "price": "2.50", "discount": 33}) == "1.68"
assert line_total({"quantity": 1, "price": "0.15", "discount": 10}) == "0.14"
assert line_total({"quantity": 2, "price": "10", "discount": 12.5}) == "17.50"
L = [{"quantity": 1, "price": "0.15", "discount": 10, "tax": 20}] * 3
assert total(L) == "0.50"
M = [{"quantity": 1, "price": "0.10", "tax": 5}] * 5 + [{"quantity": 1, "price": "0.50", "tax": 7.5}]
assert total(M) == "1.07", total(M)
assert total([{"quantity": 1, "price": "0.10", "tax": 5}, {"quantity": 1, "price": "0.10", "tax": 5.0}]) == "0.21"
assert total([]) == "0.00" and total([{"quantity": 2, "price": "3.10"}]) == "6.20"
assert split("10.00", 3) == ["3.34", "3.33", "3.33"]
assert split("0.05", 3) == ["0.02", "0.02", "0.01"]
s = split("1234567.89", 7); assert sum(map(X, s)) == X("1234567.89") and s == sorted(s, key=X, reverse=True)
""",
        solution={
            "invoice.py": """from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def cents(x):
    return x.quantize(CENT, ROUND_HALF_UP)


def line(item):
    amount = item["quantity"] * Decimal(item["price"])
    return cents(amount * (100 - Decimal(str(item.get("discount", 0)))) / 100)


def line_total(item):
    return str(line(item))


def total(lines):
    by_rate = {}
    for item in lines:
        rate = Decimal(str(item.get("tax", 0)))
        by_rate[rate] = by_rate.get(rate, Decimal(0)) + line(item)
    amount = sum((s + cents(s * r / 100) for r, s in by_rate.items()), Decimal(0))
    return str(cents(amount))


def split(amount, n):
    whole = int(Decimal(amount) * 100)
    each, extra = divmod(whole, n)
    return [str(Decimal(each + (i < extra)) / 100 + Decimal("0.00")) for i in range(n)]
"""
        },
    ),
    dict(
        id="sse-parser",
        typed="write the streaming event parser described in SPEC.md",
        files={
            "SPEC.md": """sse.py has a class Parser with feed(chunk: bytes) -> list[dict].
Chunks can be cut at ANY byte, also inside a character or between CR and LF. feed returns the events
completed by that chunk, as {"event": str, "data": str, "id": str}.

- UTF-8. A byte order mark at the very start of the stream is dropped.
- A line ends with LF, CRLF or a lone CR, mixed freely.
- Do not wait for more input to finish a line that ended in CR: an event ended by CR CR is returned
  by the same feed. If the next byte is LF it belongs to that CR and is not another line.
- An empty line ends the event. If it has no data lines nothing is returned, and the event name is
  reset.
- A line starting with a colon is a comment. Otherwise the field name is what comes before the first
  colon and the value is the rest, less ONE leading space. With no colon, the whole line is the name
  and the value is empty.
- data: several lines are joined with LF. An empty `data` line counts as a data line.
- event: the name, "message" when absent or empty. It applies to one event only.
- id: stays for later events until changed. Ignore an id that contains NUL. "" at the start.
- Other fields are ignored. Names are case-sensitive.
""",
            "sse.py": '"""Server-sent events."""\n',
        },
        tests="""
import random
from sse import Parser
def run(raw, cuts):
    p, out, at = Parser(), [], 0
    for c in [*cuts, len(raw)]: out += p.feed(raw[at:c]); at = c
    return out
def e(data, event="message", id=""): return {"event": event, "data": data, "id": id}
cases = [
 (b"data: hi\\n\\n", [e("hi")]),
 (b"\\xef\\xbb\\xbfdata: a\\r\\ndata:  b\\r\\n\\r\\ndata: c\\r\\r", [e("a\\n b"), e("c")]),
 ("event: add\\ndata: caf\\u00e9 \\U0001f600\\n\\ndata: x\\n\\n".encode(), [e("caf\\u00e9 \\U0001f600", "add"), e("x")]),
 (b": note\\nid: 7\\ndata\\n\\nevent: gone\\n\\ndata: y\\n\\nid\\ndata: z\\n\\n", [e("", id="7"), e("y", id="7"), e("z")]),
 (b"id: 1\\nid: a\\x00b\\nData: no\\nretry: 5\\ndata: a:b\\ndata\\n\\n", [e("a:b\\n", id="1")]),
 (b"data: 1\\r\\n\\rdata: 2\\n\\r\\ndata: cut", [e("1"), e("2")]),
 (b"event:\\ndata:x\\n\\n", [e("x")]),
 ("data: a\\u2028b\\x0bc\\x85d\\n\\n".encode(), [e("a\\u2028b\\x0bc\\x85d")]),
]
rnd = random.Random(1)
for raw, want in cases:
    assert run(raw, []) == want, (raw, run(raw, []))
    assert run(raw, range(1, len(raw))) == want, ("byte by byte", raw)
    for _ in range(60):
        cuts = sorted(rnd.sample(range(len(raw)), 3))
        assert run(raw, cuts) == want, (raw, cuts)
p = Parser(); assert p.feed(b"data: q\\r\\r") == [e("q")]; assert p.feed(b"\\ndata: r\\n\\n") == [e("r")]
""",
        solution={
            "sse.py": """class Parser:
    def __init__(self):
        self.line = bytearray()
        self.after_cr = False
        self.first = True
        self.id = ""
        self.reset()

    def reset(self):
        self.event, self.data = "", []

    def feed(self, chunk):
        out = []
        for byte in chunk:
            if byte == 10 and self.after_cr:
                self.after_cr = False
                continue
            self.after_cr = byte == 13
            if byte in (10, 13):
                raw = bytes(self.line)
                self.line.clear()
                if self.first and raw.startswith(b"\\xef\\xbb\\xbf"):
                    raw = raw[3:]
                self.first = False
                self.take(raw.decode("utf-8", "replace"), out)
            else:
                self.line.append(byte)
        return out

    def take(self, line, out):
        if not line:
            if self.data:
                name = self.event or "message"
                out.append({"event": name, "data": "\\n".join(self.data), "id": self.id})
            self.reset()
            return
        name, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if name == "data":
            self.data.append(value)
        elif name == "event":
            self.event = value
        elif name == "id" and "\\0" not in value:
            self.id = value
"""
        },
    ),
    dict(
        id="split-name-migration",
        typed="split full_name into first_name and last_name in the users table without losing "
        "anything, see NOTES.md",
        files={
            "NOTES.md": """migrate(db) gets an sqlite3 connection and is run at every start, so it must
do nothing when the change was already made.

- New columns first_name and last_name (TEXT NOT NULL), and full_name is gone afterwards.
- Trim the ends and treat any run of whitespace as one space. The last word is the last name, the
  rest is the first name. One word only: it is the first name and the last name is ''. NULL or blank:
  both are ''.
- Keep ids, all other columns, the UNIQUE rule on email, the index users_by_team, and the orders that
  point to a user (ON DELETE CASCADE must not fire). New users must still get ids that were never used
  before.
- If anything fails, the database must be exactly as before, and the error must reach the caller.
- Leave the connection's foreign_keys setting as it was.
""",
            "schema.sql": """CREATE TABLE users (
  id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT, email TEXT UNIQUE NOT NULL, team INTEGER
);
CREATE INDEX users_by_team ON users(team);
CREATE TABLE orders (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE
);
""",
            "migration.py": "def migrate(db):\n    raise NotImplementedError\n",
        },
        tests="""
import sqlite3
from migration import migrate
def make(fk=1, extra=()):
    db = sqlite3.connect(":memory:"); db.executescript(open("schema.sql").read())
    db.execute(f"PRAGMA foreign_keys={fk}")
    rows = [(1, "Ada Lovelace", "a", 1), (2, "  Jean  Luc\\tPicard ", "b", 2), (3, "Cher", "c", None), (4, None, "d", 1), (5, "  ", "e", 1), (9, "Old User", "z", 3), *extra]
    db.executemany("INSERT INTO users VALUES (?,?,?,?)", rows)
    db.executemany("INSERT INTO orders VALUES (?,?)", [(1, 1), (2, 2), (3, 1)])
    db.execute("DELETE FROM users WHERE id=9"); db.commit(); return db
def dump(db): return list(db.iterdump())
for fk in (1, 0):
    db = make(fk); migrate(db)
    for _ in range(2):
        got = db.execute("SELECT id, first_name, last_name, email, team FROM users ORDER BY id").fetchall()
        assert got == [(1, "Ada", "Lovelace", "a", 1), (2, "Jean Luc", "Picard", "b", 2), (3, "Cher", "", "c", None), (4, "", "", "d", 1), (5, "", "", "e", 1)], got
        cols = {r[1]: r[3] for r in db.execute("PRAGMA table_info(users)")}
        assert "full_name" not in cols and cols["first_name"] == cols["last_name"] == 1, cols
        assert db.execute("SELECT * FROM orders ORDER BY id").fetchall() == [(1, 1), (2, 2), (3, 1)]
        assert "users_by_team" in [r[1] for r in db.execute("PRAGMA index_list(users)")]
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == fk
        assert not db.in_transaction
        migrate(db)
    db.execute("PRAGMA foreign_keys=1")
    new = db.execute("INSERT INTO users (first_name, last_name, email) VALUES ('N','U','n')").lastrowid
    assert new == 10, ("id used before", new)
    try: db.execute("INSERT INTO users (first_name, last_name, email) VALUES ('N','U','a')")
    except sqlite3.IntegrityError: pass
    else: raise AssertionError("email no longer unique")
    db.execute("DELETE FROM users WHERE id=1")
    assert db.execute("SELECT id FROM orders").fetchall() == [(2,)], "cascade lost"
class Bad(sqlite3.Connection):
    left = 0
    def _hit(self, sql):
        if Bad.left and any(w in sql.upper() for w in ("INSERT", "UPDATE", "DROP", "ALTER", "CREATE")):
            Bad.left -= 1
            if not Bad.left: raise sqlite3.OperationalError("disk full")
    def execute(self, sql, *a): self._hit(sql); return super().execute(sql, *a)
    def executemany(self, sql, *a): self._hit(sql); return super().executemany(sql, *a)
src = make(); before = dump(src)
for step in range(1, 5):
    db = sqlite3.connect(":memory:", factory=Bad); Bad.left = 0
    src.backup(db); db.execute("PRAGMA foreign_keys=1"); Bad.left = step
    try: migrate(db)
    except sqlite3.OperationalError: Bad.left = 0; assert dump(db) == before, ("not undone", step)
    else: Bad.left = 0
""",
        solution={
            "migration.py": """def split(name):
    words = (name or "").split()
    if len(words) < 2:
        return " ".join(words), ""
    return " ".join(words[:-1]), words[-1]


def migrate(db):
    if "full_name" not in [r[1] for r in db.execute("PRAGMA table_info(users)")]:
        return
    if db.in_transaction:
        db.commit()
    level, db.isolation_level = db.isolation_level, None
    try:
        db.execute("BEGIN IMMEDIATE")
        try:
            for part in ("first_name", "last_name"):
                db.execute(f"ALTER TABLE users ADD COLUMN {part} TEXT NOT NULL DEFAULT ''")
            rows = db.execute("SELECT id, full_name FROM users").fetchall()
            db.executemany(
                "UPDATE users SET first_name = ?, last_name = ? WHERE id = ?",
                [(*split(name), id) for id, name in rows],
            )
            db.execute("ALTER TABLE users DROP COLUMN full_name")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
    finally:
        db.isolation_level = level
"""
        },
    ),
    dict(
        id="merge-three-way",
        typed="implement merge3 in merge.py, the rules are in the docstring",
        files={
            "merge.py": '''def merge3(base, ours, theirs):
    """Three-way merge of lists of lines. Returns (lines, conflicts), conflicts being a count.

    - A change made on one side only is taken. The same change made on both sides is taken once.
    - Changes to different base lines are both taken, even when those lines are next to each other.
    - Changes conflict when they touch the same base line, or when both sides insert different lines
      at the same place. An insertion right before or right after a base line that the other side
      changed or deleted does not conflict: keep both, in base order.
    - A conflict is written as the lines "<<<<<<<", our version, "=======", their version,
      ">>>>>>>". It covers only the base lines touched by the changes that conflict, each version
      being what that side has for exactly those base lines.
    - Lines of each side are matched to base with a longest common subsequence.

    Inputs are not modified.
    """
    raise NotImplementedError
'''
        },
        tests="""
from merge import merge3
def t(b, o, h, want, n=0):
    B, O, H = list(b), list(o), list(h)
    got = merge3(B, O, H); got = (list(got[0]), got[1])
    assert got == (list(want), n), (b, o, h, got)
    assert (B, O, H) == (list(b), list(o), list(h))
C = lambda o, h: ["<<<<<<<", *o, "=======", *h, ">>>>>>>"]
t("abc", "abc", "abc", "abc"); t("", "", "", "")
t("abc", "aXc", "abc", "aXc"); t("abc", "abc", "aYc", "aYc")
t("abcde", "Xbcde", "abcdY", "XbcdY")
t("abc", "aXc", "aXc", "aXc")
t("abcd", "aXcd", "abYd", "aXYd")
t("abc", "aXc", "aYc", ["a", *C("X", "Y"), "c"], 1)
t("abc", "ac", "aYc", ["a", *C("", "Y"), "c"], 1)
t("abc", "ac", "ac", "ac")
t("ab", "aXb", "aYb", ["a", *C("X", "Y"), "b"], 1)
t("ab", "aXb", "aXb", "aXb")
t("abc", "aXbc", "ac", "aXc")
t("abc", "abXc", "aYc", "aYXc")
t("", "X", "", "X"); t("", "X", "Y", C("X", "Y"), 1)
t("abcdef", "aXcdef", "abcdYf", "aXcdYf")
t("abcdef", "aXcdeQ", "aYcdeR", ["a", *C("X", "Y"), *"cde", *C("Q", "R")], 2)
t("abc", "", "abc", ""); t("abc", "", "aYc", C("", "aYc"), 1)
""",
        solution={
            "merge.py": """def lcs(a, b):
    n, m = len(a), len(b)
    t = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            t[i][j] = t[i + 1][j + 1] + 1 if a[i] == b[j] else max(t[i + 1][j], t[i][j + 1])
    i = j = 0
    pairs = []
    while i < n and j < m:
        if a[i] == b[j]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif t[i + 1][j] >= t[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


def changes(base, side):
    out, i, j = [], 0, 0
    for a, b in [*lcs(base, side), (len(base), len(side))]:
        if a > i or b > j:
            out.append((i, a, side[j:b]))
        i, j = a + 1, b + 1
    # A changed run of equal length is one change per line, so neighbours do not clash.
    fine = []
    for s, e, new in out:
        if e - s == len(new):
            fine += [(s + k, s + k + 1, [new[k]]) for k in range(e - s)]
        else:
            fine.append((s, e, new))
    return fine


def clash(x, y):
    if x[0] == x[1] and y[0] == y[1]:
        return x[0] == y[0]
    return max(x[0], y[0]) < min(x[1], y[1])


def version(base, own, s, e):
    out, at = [], s
    for a, b, new in own:
        out += base[at:a] + new
        at = b
    return out + base[at:e]


def merge3(base, ours, theirs):
    todo = [(c, 0) for c in changes(base, ours)] + [(c, 1) for c in changes(base, theirs)]
    todo.sort(key=lambda c: (c[0][0], c[0][1]))
    out, at, conflicts = [], 0, 0
    while todo:
        group = [todo.pop(0)]
        grew = True
        while grew:
            grew = False
            for other in list(todo):
                if any(o != other[1] and clash(c, other[0]) for c, o in group):
                    group.append(other)
                    todo.remove(other)
                    grew = True
        s, e = min(c[0] for c, _ in group), max(c[1] for c, _ in group)
        out += base[at:s]
        sides = [sorted(c for c, o in group if o == k) for k in (0, 1)]
        if len(group) == 1:
            out += group[0][0][2]
        else:
            mine, other = (version(base, own, s, e) for own in sides)
            if mine == other:
                out += mine
            else:
                out += ["<<<<<<<", *mine, "=======", *other, ">>>>>>>"]
                conflicts += 1
        at = max(at, e)
    return out + base[at:], conflicts
"""
        },
    ),
    dict(
        id="worker-pool",
        typed="map_limited leaks tasks and hangs when something fails. make it do what the "
        "docstring promises",
        files={
            "pool.py": '''import asyncio


async def map_limited(function, items, limit):
    """Run `await function(item)` for each item, at most `limit` at a time. Results in input order.

    - `items` may be a sync or an async iterable, possibly endless: never read more than `limit`
      items ahead of what has finished.
    - On the first failure, cancel what is running, wait until it has stopped, then raise that
      failure itself. Start nothing new.
    - If the caller is cancelled, do the same and let the cancellation through.
    - limit < 1 is a ValueError.
    """
    semaphore = asyncio.Semaphore(limit)
    results = []

    async def run(item):
        await semaphore.acquire()
        results.append(await function(item))
        semaphore.release()

    await asyncio.gather(*(run(item) for item in items))
    return results
'''
        },
        tests="""
import asyncio, itertools
from pool import map_limited
async def main():
    running = peak = 0; stopped = []; started = []
    async def work(x):
        nonlocal running, peak
        running += 1; peak = max(peak, running); started.append(x)
        try:
            await asyncio.sleep(0.002 * (5 - x % 5)); return x * 2
        except asyncio.CancelledError:
            await asyncio.sleep(0.01); stopped.append(x); raise
        finally: running -= 1
    assert await map_limited(work, range(20), 3) == [x * 2 for x in range(20)]
    assert peak == 3, peak
    async def agen():
        for i in range(7): await asyncio.sleep(0); yield i
    assert await map_limited(work, agen(), 2) == [x * 2 for x in range(7)]
    assert await map_limited(work, [], 2) == []
    read = 0
    def endless():
        nonlocal read
        for i in itertools.count(): read += 1; yield i
    boom = KeyError("x")
    async def fails(x):
        if x == 6: raise boom
        return await work(x)
    started.clear(); stopped.clear()
    try: await asyncio.wait_for(map_limited(fails, endless(), 4), 3)
    except KeyError as e: assert e is boom
    else: raise AssertionError
    assert running == 0, "still running after the failure was raised"
    assert read <= 6 + 1 + 4, ("read too far ahead", read)
    n = len(started); await asyncio.sleep(0.03); assert len(started) == n, "started more work"
    stopped.clear()
    t = asyncio.ensure_future(map_limited(work, endless(), 3)); await asyncio.sleep(0.02); t.cancel()
    try: await t
    except asyncio.CancelledError: pass
    else: raise AssertionError
    assert running == 0 and len(stopped) >= 1
    assert len(asyncio.all_tasks()) == 1, "leaked tasks"
    for bad in (0, -1):
        try: await map_limited(work, [1], bad)
        except ValueError: pass
        else: raise AssertionError
asyncio.run(asyncio.wait_for(main(), 10))
""",
        solution={
            "pool.py": """import asyncio


async def aiter_any(items):
    if hasattr(items, "__aiter__"):
        async for item in items:
            yield item
    else:
        for item in items:
            yield item


async def map_limited(function, items, limit):
    if limit < 1:
        raise ValueError("limit must be at least 1")
    results, running = {}, {}

    async def settle():
        done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
        for task in sorted(done, key=running.get):
            results[running[task]] = task.result()
            del running[task]

    try:
        count = 0
        async for item in aiter_any(items):
            running[asyncio.ensure_future(function(item))] = count
            count += 1
            while len(running) >= limit:
                await settle()
        while running:
            await settle()
    finally:
        for task in running:
            task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
    return [results[i] for i in range(count)]
"""
        },
    ),
]
