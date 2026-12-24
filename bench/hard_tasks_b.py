"""Hard tasks, second half. See hard_tasks_a.py."""

B = [
    dict(
        id="resolve-versions",
        typed="implement resolve() so our plugin installer picks versions that work together",
        files={
            "resolver.py": '''class Conflict(Exception):
    """No set of versions satisfies everything."""


def resolve(index, wanted):
    """Choose one version of every package needed. Returns {name: version}.

    index: {name: {version: {dependency: constraint}}}, wanted: {name: constraint}
    - Versions are "major.minor.patch", compared as numbers.
    - A constraint is comma-separated parts that must all hold: "*", "1.2.3" (exactly), ">=", ">",
      "<=", "<", "!=" and "^1.2.3" (same leftmost non-zero part, and not lower:
      ^1.2.3 is <2.0.0, ^0.2.3 is <0.3.0, ^0.0.3 is only 0.0.3). Spaces are allowed around parts.
    - The result holds exactly the packages reachable from `wanted` through the chosen versions.
    - If a choice fails, try others: raise Conflict only if no combination works. Dependencies may
      be circular. A package missing from the index can never be chosen.
    - Among valid answers, prefer the highest version of the first package in `wanted`, then of the
      second, and so on. Dependencies of any solution to that may be any valid versions.
    """
    raise NotImplementedError
'''
        },
        tests="""
import time
from resolver import resolve, Conflict
def bad(i, w):
    try: r = resolve(i, w)
    except Conflict: return
    raise AssertionError(r)
I = {"a": {"1.0.0": {}, "1.10.0": {}, "1.9.0": {}, "2.0.0": {}}}
assert resolve(I, {"a": "^1.0.0"}) == {"a": "1.10.0"}
assert resolve(I, {"a": ">=1.0.0 , <1.10.0"}) == {"a": "1.9.0"}
assert resolve(I, {"a": "1.0.0"}) == {"a": "1.0.0"} and resolve(I, {"a": "*,!=2.0.0"}) == {"a": "1.10.0"}
bad(I, {"a": ">2.0.0"}); bad(I, {"b": "*"}); assert resolve(I, {}) == {}
Z = {"z": {"0.2.3": {}, "0.2.9": {}, "0.3.0": {}, "0.0.3": {}, "0.0.4": {}}}
assert resolve(Z, {"z": "^0.2.3"}) == {"z": "0.2.9"} and resolve(Z, {"z": "^0.0.3"}) == {"z": "0.0.3"}
D = {"app": {"2.0.0": {"lib": "^2.0.0"}, "1.0.0": {"lib": "^1.0.0"}}, "ui": {"1.0.0": {"lib": "<2.0.0"}},
     "lib": {"1.5.0": {}, "2.1.0": {"extra": "*"}}, "extra": {"1.0.0": {}}}
assert resolve(D, {"app": "*"}) == {"app": "2.0.0", "lib": "2.1.0", "extra": "1.0.0"}
assert resolve(D, {"app": "*", "ui": "*"}) == {"app": "1.0.0", "ui": "1.0.0", "lib": "1.5.0"}
C = {"x": {"1.0.0": {"y": "1.0.0"}, "2.0.0": {"y": "2.0.0"}}, "y": {"1.0.0": {"x": "1.0.0"}, "2.0.0": {"x": "1.0.0"}}}
assert resolve(C, {"x": "*"}) == {"x": "1.0.0", "y": "1.0.0"}
M = {"m": {"2.0.0": {"gone": "*"}, "1.0.0": {}}}
assert resolve(M, {"m": "*"}) == {"m": "1.0.0"}
P = {"p": {"1.0.0": {"q": "1.0.0"}, "2.0.0": {"q": "1.0.0"}}, "q": {"1.0.0": {}, "3.0.0": {}}}
assert resolve(P, {"q": "*", "p": "*"} if False else {"p": "*", "q": "*"}) == {"p": "2.0.0", "q": "1.0.0"}
bad(P, {"q": "3.0.0", "p": "*"})
W = {f"k{n}": {f"{v}.0.0": ({f"k{n+1}": "*"} if n < 40 else {}) for v in range(1, 9)} for n in range(41)}
t = time.time(); assert resolve(W, {"k0": "*"})["k0"] == "8.0.0"; assert time.time() - t < 3
""",
        solution={
            "resolver.py": """class Conflict(Exception):
    pass


def num(text):
    return tuple(map(int, text.strip().split(".")))


def ok(version, constraint):
    v = num(version)
    for part in constraint.split(","):
        part = part.strip()
        if part == "*":
            continue
        for op in (">=", "<=", "!=", ">", "<", "^"):
            if part.startswith(op):
                w = num(part[len(op):])
                break
        else:
            op, w = "==", num(part)
        if op == "^":
            i = next((i for i, x in enumerate(w) if x), 2)
            top = (*w[:i], w[i] + 1, *([0] * (2 - i)))
            good = w <= v < top
        else:
            good = {">=": v >= w, "<=": v <= w, "!=": v != w, ">": v > w, "<": v < w,
                    "==": v == w}[op]
        if not good:
            return False
    return True


def resolve(index, wanted):
    def search(chosen, rules, todo):
        todo = [n for n in todo if n not in chosen]
        if not todo:
            return chosen
        name = todo[0]
        for version in sorted(index.get(name, {}), key=num, reverse=True):
            if not all(ok(version, c) for c in rules[name]):
                continue
            needs = index[name][version]
            now = {**chosen, name: version}
            if any(n in now and not ok(now[n], c) for n, c in needs.items()):
                continue
            more = dict(rules)
            for n, c in needs.items():
                more[n] = [*more.get(n, []), c]
            if found := search(now, more, [*todo[1:], *needs]):
                return found
        return None

    if not wanted:
        return {}
    found = search({}, {n: [c] for n, c in wanted.items()}, list(wanted))
    if found is None:
        raise Conflict(wanted)
    return found
"""
        },
    ),
    dict(
        id="ignore-rules",
        typed="our backup tool needs gitignore style patterns, write the matcher (RULES.md)",
        files={
            "RULES.md": """ignore.py: ignored(patterns, path, is_dir=False) -> bool.
`patterns` is the text of the ignore file, `path` is relative and uses "/".

- Blank lines and lines starting with # are skipped. Trailing spaces are dropped. A leading
  backslash makes a first # or ! an ordinary character.
- The last matching pattern decides. ! at the start un-ignores.
- A path inside an ignored folder is ignored whatever later patterns say, unless the folder itself
  is un-ignored. (Check each parent folder from the top, as a folder, then the path itself.)
- A trailing / matches folders only.
- A pattern with a / at the start or in the middle is matched against the whole path. Otherwise it
  is matched against the last name of the path, at any depth.
- * matches anything but /, ? one character but /, [abc] [a-z] [!a] one character but /.
- **/ at the start matches in any folder, including the top. /** at the end matches everything
  inside. /**/ in the middle matches zero or more folders.
- Matching is case-sensitive, and every other character is literal.
""",
            "ignore.py": "def ignored(patterns, path, is_dir=False):\n"
            "    raise NotImplementedError\n",
        },
        tests="""
from ignore import ignored as g
def t(p, path, want, d=False): assert g(p, path, d) is want, (p, path, d, want)
t("*.log", "a.log", True); t("*.log", "x/y/a.log", True); t("*.log", "a.log.txt", False)
t("/a.txt", "a.txt", True); t("/a.txt", "x/a.txt", False)
t("doc/a.txt", "doc/a.txt", True); t("doc/a.txt", "x/doc/a.txt", False); t("doc/*.txt", "doc/x/a.txt", False)
t("build/", "build", False); t("build/", "build", True, True); t("build/", "x/build/a.c", True)
t("build", "build/x/y", True)
t("**/tmp", "tmp", True); t("**/tmp", "a/b/tmp", True); t("**/a/b", "x/a/b", True); t("**/a/b", "a/b", True)
t("logs/**", "logs/a/b", True); t("logs/**", "logs", False, True)
t("a/**/b", "a/b", True); t("a/**/b", "a/x/y/b", True); t("a/**/b", "ab", False); t("a/**/b", "a/xb", False)
t("*.log\\n!keep.log", "keep.log", False); t("!keep.log\\n*.log", "keep.log", True)
t("out/\\n!out/keep", "out/keep", True); t("out/*\\n!out/keep", "out/keep", False)
t("out/*\\n!out/keep/", "out/keep/z", False); t("out\\n!out", "out/a", False)
t("# x\\n\\n   \\n", "x", False); t("\\\\#x", "#x", True); t("\\\\!x", "!x", True); t("a.txt   ", "a.txt", True)
t("a?c", "abc", True); t("a?c", "a/c", False); t("[a-c]1", "b1", True); t("[!a-c]1", "b1", False); t("[!a]", "b", True)
t("x[!a]y", "x/y", False); t("a.c", "abc", False); t("a+(b)", "a+(b)", True); t("A", "a", False); t("a\\nb", "a\\nb".replace("\\n", "/"), True)
t("foo*", "x/foobar/z", True); t("*", "x", True); t("/*\\n!/src", "src/a.c", False); t("/*\\n!/src", "lib/a.c", True)
""",
        solution={
            "ignore.py": """import re


def regex(p):
    out, i = "", 0
    while i < len(p):
        if p.startswith("**/", i) and i == 0:
            out, i = out + "(?:.*/)?", i + 3
        elif p.startswith("/**/", i):
            out, i = out + "/(?:.*/)?", i + 4
        elif p[i:] == "/**":
            out, i = out + "/.+", i + 3
        elif p[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif p[i] == "?":
            out, i = out + "[^/]", i + 1
        elif p[i] == "[" and (end := p.find("]", i + 2)) > 0:
            body = p[i + 1 : end].replace("\\\\", "\\\\\\\\")
            if body[0] == "!":
                body = "^" + body[1:]
            out, i = out + f"(?!/)[{body}]", end + 1
        else:
            out, i = out + re.escape(p[i]), i + 1
    return re.compile(out, re.DOTALL)


def rules(text):
    for line in text.split("\\n"):
        line = line.rstrip(" ")
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        if negate or line.startswith(("\\\\#", "\\\\!")):
            line = line[1:]
        folder = line.endswith("/")
        line = line.rstrip("/") if folder else line
        whole = "/" in line
        yield negate, folder, whole, regex(line.removeprefix("/"))


def ignored(patterns, path, is_dir=False):
    parts = path.split("/")
    known = list(rules(patterns))
    for n in range(1, len(parts) + 1):
        here, state = "/".join(parts[:n]), False
        for negate, folder, whole, pattern in known:
            if folder and n == len(parts) and not is_dir:
                continue
            if pattern.fullmatch(here if whole else parts[n - 1]):
                state = not negate
        if state:
            return True
    return False
"""
        },
    ),
    dict(
        id="slow-report",
        typed="the overlap report takes minutes on real data. make it fast without changing the "
        "result",
        files={
            "report.py": '''def overlaps(bookings):
    """bookings: list of (room, start, end), ends exclusive, in any order, maybe repeated.

    For each booking, in input order: how many OTHER bookings of the same room overlap it.
    A booking with start == end covers nothing and overlaps nothing.
    """
    out = []
    for i, (room, start, end) in enumerate(bookings):
        count = 0
        for j, (other, s, e) in enumerate(bookings):
            if i != j and room == other and max(start, s) < min(end, e):
                count += 1
        out.append(count)
    return out


def busiest(bookings):
    """The (room, start, end) of the longest stretch during which that room has its highest number
    of simultaneous bookings, over all rooms. The highest number wins, then the longest stretch,
    then the smallest room, then the earliest start. None if nothing is booked."""
    best = None
    rooms = sorted({b[0] for b in bookings})
    for room in rooms:
        mine = [b for b in bookings if b[0] == room and b[1] < b[2]]
        points = sorted({p for b in mine for p in b[1:]})
        stretch = None
        for a, b in zip(points, points[1:]):
            n = sum(1 for x in mine if x[1] <= a and b <= x[2])
            if n == 0:
                stretch = None
                continue
            if stretch and stretch[0] == n:
                stretch = (n, stretch[1], b)
            else:
                stretch = (n, a, b)
            key = (-n, stretch[1] - b, room, stretch[1])
            if best is None or key < best[0]:
                best = (key, (room, stretch[1], b))
    return best and best[1]
'''
        },
        tests="""
import random, time
import report
def overlaps(bk):
    return [sum(1 for j, (o, s, e) in enumerate(bk) if i != j and r == o and max(a, s) < min(b, e)) for i, (r, a, b) in enumerate(bk)]
def busiest(bk):
    best = None
    for room in sorted({b[0] for b in bk}):
        mine = [b for b in bk if b[0] == room and b[1] < b[2]]; pts = sorted({p for b in mine for p in b[1:]}); st = None
        for a, b in zip(pts, pts[1:]):
            n = sum(1 for x in mine if x[1] <= a and b <= x[2])
            if n == 0: st = None; continue
            st = (n, st[1], b) if st and st[0] == n else (n, a, b)
            key = (-n, st[1] - b, room, st[1])
            if best is None or key < best[0]: best = (key, (room, st[1], b))
    return best and best[1]
rnd = random.Random(3)
for k in range(400):
    bk = []
    for _ in range(rnd.randrange(14)):
        a = rnd.randrange(12); bk.append((rnd.choice("AB"), a, a + rnd.randrange(0, 6)))
    assert report.overlaps(list(bk)) == overlaps(bk), bk
    assert report.busiest(list(bk)) == busiest(bk), bk
big = []
for _ in range(60000):
    a = rnd.randrange(10**6); big.append((rnd.choice(["r1", "r2"]), a, a + rnd.randrange(50000)))
t = time.time(); x = report.overlaps(big); report.busiest(big); took = time.time() - t
assert took < 5, took
i = 17; assert x[i] == sum(1 for j, b in enumerate(big) if j != i and b[0] == big[i][0] and max(b[1], big[i][1]) < min(b[2], big[i][2]))
""",
        solution={
            "report.py": """from bisect import bisect_left, bisect_right
from collections import defaultdict


def overlaps(bookings):
    starts, ends = defaultdict(list), defaultdict(list)
    for room, s, e in bookings:
        if s < e:
            starts[room].append(s)
            ends[room].append(e)
    for table in (starts, ends):
        for values in table.values():
            values.sort()
    return [
        bisect_left(starts[r], e) - bisect_right(ends[r], s) - 1 if s < e else 0
        for r, s, e in bookings
    ]


def busiest(bookings):
    change = defaultdict(lambda: defaultdict(int))
    for room, s, e in bookings:
        if s < e:
            change[room][s] += 1
            change[room][e] -= 1
    best = None
    for room in sorted(change):
        points = sorted(change[room])
        n, stretch = 0, None
        for a, b in zip(points, points[1:]):
            n += change[room][a]
            if n == 0:
                stretch = None
                continue
            stretch = (n, stretch[1], b) if stretch and stretch[0] == n else (n, a, b)
            key = (-n, stretch[1] - b, room, stretch[1])
            if best is None or key < best[0]:
                best = (key, (room, stretch[1], b))
    return best and best[1]
"""
        },
    ),
    dict(
        id="undo-history",
        typed="add undo and redo to the editor document, the behaviour we agreed is in the "
        "class docstring",
        files={
            "document.py": '''class Document:
    """Text with undo and redo.

    insert(at, text) and delete(at, count) change `text`; bad positions raise IndexError and change
    nothing. A change of nothing (empty text, count 0) is not a step.
    undo() and redo() return True if they did something. A new change clears redo.

    - Typing: consecutive inserts, each starting where the last one ended, are one step. A new step
      starts after a newline was inserted, after mark(), after any undo or redo, and after a delete.
    - Deleting: consecutive deletes are one step if each removes text just before the last deleted
      place (backspace) or at the same place (delete key).
    - with doc.group(): everything inside is one step, even if groups are nested. If the block
      raises, its changes are taken back, redo is as it was before, and the error continues.
      An empty group is not a step. undo() or redo() inside a group raises RuntimeError.
    - Only the last `limit` steps can be undone.
    """

    def __init__(self, text="", limit=100):
        self.text = text
        self.limit = limit

    def insert(self, at, text):
        raise NotImplementedError

    def delete(self, at, count):
        raise NotImplementedError

    def mark(self):
        raise NotImplementedError

    def group(self):
        raise NotImplementedError

    def undo(self):
        raise NotImplementedError

    def redo(self):
        raise NotImplementedError
'''
        },
        tests="""
from document import Document as D
def boom(f, kind):
    try: f()
    except kind: return
    raise AssertionError(kind)
d = D()
for i, c in enumerate("hello"): d.insert(i, c)
assert d.undo() and d.text == "" and not d.undo(); assert d.redo() and d.text == "hello" and not d.redo()
d.insert(5, "!"); assert d.undo() and d.text == "hello"
d = D(); d.insert(0, "ab"); d.insert(0, "x"); d.undo(); assert d.text == "ab"
d = D(); d.insert(0, "a"); d.insert(1, "\\n"); d.insert(2, "b"); d.undo(); assert d.text == "a\\n"; d.undo(); assert d.text == ""
d = D(); d.insert(0, "a"); d.mark(); d.insert(1, "b"); d.undo(); assert d.text == "a"
d = D("abcdef"); d.delete(5, 1); d.delete(4, 1); d.delete(3, 1); assert d.text == "abc"; d.undo(); assert d.text == "abcdef"
d = D("abcdef"); d.delete(1, 1); d.delete(1, 2); assert d.text == "aef"; d.undo(); assert d.text == "abcdef"
d = D("abcdef"); d.delete(0, 1); d.delete(3, 1); d.undo(); assert d.text == "bcdef"
d = D("ab"); d.insert(2, "c"); d.delete(2, 1); d.insert(2, "d"); d.undo(); assert d.text == "ab"; d.undo(); assert d.text == "abc"
d = D("ab"); boom(lambda: d.insert(3, "x"), IndexError); boom(lambda: d.insert(-1, "x"), IndexError)
boom(lambda: d.delete(1, 2), IndexError); boom(lambda: d.delete(-1, 1), IndexError); boom(lambda: d.delete(0, -1), IndexError)
assert d.text == "ab" and not d.undo()
d.insert(0, "x"); d.undo(); d.insert(0, ""); d.delete(0, 0); assert d.redo() and d.text == "xab"
d = D("ab")
with d.group():
    d.insert(2, "c")
    with d.group(): d.delete(0, 1)
    d.insert(0, "Z")
    boom(d.undo, RuntimeError); boom(d.redo, RuntimeError)
assert d.text == "Zbc"; d.undo(); assert d.text == "ab"; d.redo(); assert d.text == "Zbc"
with d.group(): pass
d.undo(); assert d.text == "ab"
with d.group(): pass
assert d.redo() and d.text == "Zbc"; d.undo()
try:
    with d.group(): d.insert(0, "q"); d.delete(1, 1); raise KeyError
except KeyError: pass
assert d.text == "ab" and d.redo() and d.text == "Zbc"
d = D(); d.insert(0, "a")
with d.group(): d.insert(1, "b")
d.insert(2, "c"); d.undo(); assert d.text == "ab"; d.undo(); assert d.text == "a"
d = D(limit=2)
for i in range(4): d.insert(i, "x"); d.mark()
assert d.undo() and d.undo() and not d.undo() and d.text == "xx"; assert d.redo() and d.redo() and not d.redo() and d.text == "xxxx"
""",
        solution={
            "document.py": """from contextlib import contextmanager


class Document:
    def __init__(self, text="", limit=100):
        self.text = text
        self.limit = limit
        self.done, self.undone = [], []
        self.open = False
        self.depth = 0
        self.step = None

    def _change(self, at, old, new):
        self.text = self.text[:at] + new + self.text[at + len(old):]
        change = (at, old, new)
        if self.depth:
            self.step.append(change)
            return
        self.undone.clear()
        if self.open and self.done and self._follows(self.done[-1][-1], change):
            self.done[-1].append(change)
        else:
            self._push([change])
        self.open = "\\n" not in new

    def _push(self, step):
        self.done.append(step)
        del self.done[: -self.limit or None]
        if self.limit <= 0:
            self.done.clear()

    @staticmethod
    def _follows(last, now):
        if last[2] and now[2]:
            return now[0] == last[0] + len(last[2])
        if last[1] and now[1]:
            return now[0] == last[0] or now[0] + len(now[1]) == last[0]
        return False

    def insert(self, at, text):
        if not 0 <= at <= len(self.text):
            raise IndexError(at)
        if text:
            self._change(at, "", text)

    def delete(self, at, count):
        if at < 0 or count < 0 or at + count > len(self.text):
            raise IndexError(at)
        if count:
            self._change(at, self.text[at : at + count], "")

    def mark(self):
        self.open = False

    @contextmanager
    def group(self):
        if self.depth:
            mine = len(self.step)
        else:
            self.step, mine = [], 0
        self.depth += 1
        try:
            yield self
        except BaseException:
            for at, old, new in reversed(self.step[mine:]):
                self.text = self.text[:at] + old + self.text[at + len(new):]
            del self.step[mine:]
            raise
        finally:
            self.depth -= 1
            if not self.depth:
                if self.step:
                    self.undone.clear()
                    self._push(self.step)
                    self.open = False
                self.step = None

    def undo(self):
        if self.depth:
            raise RuntimeError("in a group")
        if not self.done:
            return False
        step = self.done.pop()
        for at, old, new in reversed(step):
            self.text = self.text[:at] + old + self.text[at + len(new):]
        self.undone.append(step)
        self.open = False
        return True

    def redo(self):
        if self.depth:
            raise RuntimeError("in a group")
        if not self.undone:
            return False
        step = self.undone.pop()
        for at, old, new in step:
            self.text = self.text[:at] + new + self.text[at + len(old):]
        self.done.append(step)
        self.open = False
        return True
"""
        },
    ),
    dict(
        id="calculator",
        typed="write the formula evaluator for our spreadsheet, FORMULAS.md says what it must do",
        files={
            "FORMULAS.md": """formula.py: evaluate(sheet, cell) -> number, str or bool. sheet is a
dict such as {"A1": 5, "B2": "=A1*2", "C1": "text"}. Values that do not start with = are returned as
they are. An empty or missing cell counts as 0.

- Numbers (12, .5, 1e3), strings "a ""quoted"" b", TRUE, FALSE, cells, functions, parentheses.
- From loosest to tightest: comparisons = <> < <= > >= ; & joins text ; + - ; * / ; unary + - ;
  ^ ; % after a value divides by 100. Unary minus is looser than ^: -2^2 is -4, and 2^-1 is 0.5.
  All binary operators, ^ included, group from the left: 2^3^2 is 64.
- Names and functions ignore case. Spaces are allowed between tokens.
- SUM, MIN, MAX, COUNT, AVERAGE take values and ranges such as A1:B3 (any corner order), and skip
  text, booleans and empty cells inside ranges. MIN and MAX of nothing are 0.
- IF(test, a, b) works out only the branch it needs; b may be left out and is then FALSE.
- & turns whole floats into text without ".0", and booleans into TRUE / FALSE.
- Errors are raised as FormulaError(code) with .code: "#DIV/0!", "#NAME?" (unknown function or name),
  "#VALUE!" (arithmetic on text), "#CYCLE!" (a cell that needs itself), "#SYNTAX!".
""",
            "formula.py": "class FormulaError(Exception):\n    def __init__(self, code):\n"
            "        super().__init__(code)\n        self.code = code\n\n\n"
            "def evaluate(sheet, cell):\n    raise NotImplementedError\n",
        },
        tests="""
from formula import evaluate, FormulaError
def ev(f, **s): return evaluate({"Z9": f, **s}, "Z9")
def eq(f, want, **s):
    got = ev(f, **s); assert type(got) is bool if type(want) is bool else type(got) is not bool, (f, got)
    assert got == want or (isinstance(want, float) and abs(got - want) < 1e-9), (f, got, want)
def er(f, code, **s):
    try: got = ev(f, **s)
    except FormulaError as e: assert e.code == code, (f, e.code, code); return
    raise AssertionError((f, got, code))
eq("=1+2*3", 7); eq("=(1+2)*3", 9); eq("=-2^2", -4); eq("=2^-1", 0.5); eq("=2^3^2", 64); eq("=10-3-2", 5); eq("=50%", 0.5)
eq("=200*10%", 20); eq("=2^200%", 4); eq("=8/2/2", 2); eq("=.5+1e3", 1000.5); eq("=--3", 3); eq("text", "text"); eq(5, 5)
eq('="a ""q"" b"&1', 'a "q" b1'); eq('=1+1&"x"', "2x"); eq('=4/2&""', "2"); eq('=TRUE&""', "TRUE"); eq('=1/4&""', "0.25")
eq("=1+1=2", True); eq("=1<>1", False); eq("=2>=3", False); eq('="a"="a"', True)
eq("=a1 * 2", 10, A1=5); eq("=A1+1", 1); eq("=B2", 10, A1=5, B2="=A1*2")
eq("=sum(A1:B2, 10)", 16, A1=1, A2=2, B1=3, B2="x"); eq("=SUM(B2:A1)", 6, A1=1, A2=2, B1=3); eq("=COUNT(A1:C1)", 1, A1=1, B1=True, C1="s")
eq("=AVERAGE(A1:A3)", 3, A1=2, A3=4); eq("=MIN(A1:A2)", 0); eq("=MAX(-5,A1:A2)", -3, A1=-3)
eq("=SUM(AA1:AB1)", 3, AA1=1, AB1=2)
eq('=IF(1<2,"y",1/0)', "y"); eq("=IF(FALSE,1)", False); eq("=IF(A1,1,2)", 2)
er("=1/0", "#DIV/0!"); er("=AVERAGE(A1:A2)", "#DIV/0!"); er("=FOO(1)", "#NAME?"); er("=bar", "#NAME?"); er('="a"+1', "#VALUE!"); er("=A1*2", "#VALUE!", A1="t")
er("=A1", "#CYCLE!", A1="=B1", B1="=A1"); er("=SUM(Z1:Z9)", "#CYCLE!"); eq("=IF(TRUE,1,Z9)", 1); eq("=A1+A1+B1", 9, A1="=B1", B1=3)
for bad in ("=", "=1+", "=(1", "=1 2", "=1)", '="a', "=SUM(1,", "=1**2", "=$"): er(bad, "#SYNTAX!")
""",
        solution={
            "formula.py": """import re


class FormulaError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


TOKEN = re.compile(
    r\'\\s*(?:(?P<num>(?:\\d+\\.?\\d*|\\.\\d+)(?:[eE][+-]?\\d+)?)|(?P<str>"(?:[^"]|"")*")\'
    r"|(?P<name>[A-Za-z_][A-Za-z0-9_]*)|(?P<op><>|<=|>=|[-+*/^%&=<>(),:]))"
)
CELL = re.compile(r"([A-Z]+)([1-9][0-9]*)$")


def tokens(text):
    out, at = [], 0
    text = text.rstrip()
    while at < len(text):
        m = TOKEN.match(text, at)
        if not m:
            raise FormulaError("#SYNTAX!")
        out.append((m.lastgroup, m.group(m.lastgroup)))
        at = m.end()
    return [*out, ("end", "")]


LEVELS = [("=", "<>", "<", "<=", ">", ">="), ("&",), ("+", "-"), ("*", "/")]


class Parser:
    def __init__(self, text):
        self.t, self.i = tokens(text), 0

    def take(self, *ops):
        kind, value = self.t[self.i]
        if kind == "op" and value in ops:
            self.i += 1
            return value
        return None

    def need(self, op):
        if not self.take(op):
            raise FormulaError("#SYNTAX!")

    def whole(self):
        tree = self.binary(0)
        if self.t[self.i][0] != "end":
            raise FormulaError("#SYNTAX!")
        return tree

    def binary(self, level):
        if level == len(LEVELS):
            return self.unary()
        left = self.binary(level + 1)
        while op := self.take(*LEVELS[level]):
            left = ("bin", op, left, self.binary(level + 1))
        return left

    def unary(self):
        if op := self.take("+", "-"):
            return ("neg" if op == "-" else "pos", self.unary())
        return self.power()

    def power(self):
        left = self.percent()
        while self.take("^"):
            signs = []
            while op := self.take("+", "-"):
                signs.append(op)
            right = self.percent()
            for op in reversed(signs):
                right = ("neg" if op == "-" else "pos", right)
            left = ("bin", "^", left, right)
        return left

    def percent(self):
        tree = self.atom()
        while self.take("%"):
            tree = ("bin", "/", tree, ("lit", 100))
        return tree

    def atom(self):
        if self.take("("):
            tree = self.binary(0)
            self.need(")")
            return tree
        kind, value = self.t[self.i]
        self.i += 1
        if kind == "num":
            return ("lit", float(value) if re.search("[.eE]", value) else int(value))
        if kind == "str":
            return ("lit", value[1:-1].replace(\'""\', \'"\'))
        if kind != "name":
            raise FormulaError("#SYNTAX!")
        name = value.upper()
        if self.take("("):
            args = []
            if not self.take(")"):
                args.append(self.binary(0))
                while self.take(","):
                    args.append(self.binary(0))
                self.need(")")
            return ("call", name, args)
        if name in ("TRUE", "FALSE"):
            return ("lit", name == "TRUE")
        if CELL.match(name):
            if self.take(":"):
                kind, other = self.t[self.i]
                self.i += 1
                if kind != "name" or not CELL.match(other.upper()):
                    raise FormulaError("#SYNTAX!")
                return ("range", name, other.upper())
            return ("cell", name)
        return ("name", name)


def column(letters):
    n = 0
    for c in letters:
        n = n * 26 + ord(c) - 64
    return n


def letters(n):
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def number(v):
    if v is None:
        return 0
    if isinstance(v, str):
        raise FormulaError("#VALUE!")
    return v + 0


def text(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def evaluate(sheet, cell):
    sheet = {k.upper(): v for k, v in sheet.items()}
    busy, known = set(), {}

    def get(name):
        if name in known:
            return known[name]
        if name in busy:
            raise FormulaError("#CYCLE!")
        value = sheet.get(name)
        if value == "" and isinstance(value, str):
            value = None
        if isinstance(value, str) and value.startswith("="):
            busy.add(name)
            try:
                value = run(Parser(value[1:]).whole())
                value = 0 if value is None else value
            finally:
                busy.discard(name)
        known[name] = value
        return value

    def cells(a, b):
        (ca, ra), (cb, rb) = CELL.match(a).groups(), CELL.match(b).groups()
        xs, ys = sorted((column(ca), column(cb))), sorted((int(ra), int(rb)))
        return [get(f"{letters(x)}{y}") for y in range(ys[0], ys[1] + 1)
                for x in range(xs[0], xs[1] + 1)]

    def values(args):
        out = []
        for arg in args:
            if arg[0] == "range":
                out += [v for v in cells(arg[1], arg[2])
                        if isinstance(v, (int, float)) and not isinstance(v, bool)]
            else:
                out.append(number(run(arg)))
        return out

    def run(tree):
        kind = tree[0]
        if kind == "lit":
            return tree[1]
        if kind == "cell":
            return get(tree[1])
        if kind == "name":
            raise FormulaError("#NAME?")
        if kind == "range":
            raise FormulaError("#VALUE!")
        if kind == "neg":
            return -number(run(tree[1]))
        if kind == "pos":
            return number(run(tree[1]))
        if kind == "call":
            return call(tree[1], tree[2])
        op, a, b = tree[1], run(tree[2]), run(tree[3])
        if op == "&":
            return text(a) + text(b)
        if op in LEVELS[0]:
            a, b = (0 if v is None else v for v in (a, b))
            if op in ("=", "<>"):
                same = isinstance(a, str) == isinstance(b, str) and a == b
                return same == (op == "=")
            if isinstance(a, str) != isinstance(b, str):
                raise FormulaError("#VALUE!")
            return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
        a, b = number(a), number(b)
        try:
            return {"+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b,
                    "/": lambda: a / b, "^": lambda: a**b}[op]()
        except ZeroDivisionError:
            raise FormulaError("#DIV/0!") from None

    def call(name, args):
        if name == "IF":
            if not 2 <= len(args) <= 3:
                raise FormulaError("#SYNTAX!")
            if number(run(args[0])):
                return run(args[1])
            return run(args[2]) if len(args) == 3 else False
        if name not in ("SUM", "MIN", "MAX", "COUNT", "AVERAGE"):
            raise FormulaError("#NAME?")
        got = values(args)
        if name == "SUM":
            return sum(got)
        if name == "COUNT":
            return len(got)
        if name == "AVERAGE":
            if not got:
                raise FormulaError("#DIV/0!")
            return sum(got) / len(got)
        return (min if name == "MIN" else max)(got, default=0)

    value = get(cell.upper())
    return 0 if value is None else value
"""
        },
    ),
    dict(
        id="log-detective",
        typed="orders failed last night around 2. what started it? which deploy, and which "
        "setting should we change back?",
        files={
            "deploys.txt": """23:10 deploy 811 (search): index_refresh_s 30 -> 5
23:40 deploy 812 (mailer): retries 3 -> 10, timeout_s 5 -> 30
00:55 deploy 813 (stock): db_pool 20 -> 40
01:20 deploy 814 (orders): stock_timeout_s 2 -> 3
01:30 deploy 815 (pricing): cache_ttl_s 600 -> 60
""",
            "notes.txt": """postgres max_connections = 100, 10 of them reserved for admins
orders keeps up to 30 connections, pricing up to 25, mailer 5, search has its own database
connections are opened when needed and are kept until the service restarts
stock opens more connections only when its queries are waiting
pricing asks stock on every cache miss; orders asks pricing, then stock, for every order
""",
            "log.txt": """00:56 stock restarted, db connections 4
01:15 stock db connections 6, p95 20 ms
01:21 orders restarted
01:31 pricing restarted, cache empty
01:33 pricing cache hit rate 41% (was 97%)
01:40 stock requests 9x normal, db connections 22, p95 90 ms
01:52 stock db connections 31, p95 240 ms
01:58 postgres: 88 connections in use
02:01 stock db connections 35
02:01 postgres: FATAL: remaining connection slots are reserved
02:01 orders: ERROR could not open a database connection
02:02 orders: ERROR stock timed out after 3 s
02:02 mailer: WARN send failed, retry 4 of 10
02:03 orders: 63% of orders failing
""",
        },
        answer=r".*815.*cache_ttl_s.*",
        solution="deploy 815, cache_ttl_s",
    ),
    dict(
        id="expiring-cache",
        typed="the cache grows forever and sometimes returns expired entries, please track it "
        "down and fix it properly",
        files={
            "cache.py": '''import threading
import time


class Cache:
    """Least recently used cache whose entries also expire. Safe to use from several threads.

    - get(key, default) counts as use; peek(key, default) does not. Expired entries are never
      returned, and an entry has expired once `ttl` seconds have passed.
    - Setting a key again renews its value, its time and its place in the order.
    - len() counts live entries only.
    - Never more than `size` entries are held. Expired entries go before live ones are dropped.
    - load(key, make) returns the entry, or calls make() once, even if several threads ask at the
      same time, and stores the result. Loading one key must not block others. If make() raises,
      every waiting caller gets that error and nothing is stored.
    """

    def __init__(self, size, ttl, clock=time.monotonic):
        self.size, self.ttl, self.clock = size, ttl, clock
        self.items = {}
        self.lock = threading.Lock()

    def get(self, key, default=None):
        value, at = self.items.get(key, (default, 0))
        if self.clock() - at > self.ttl:
            return value
        return value

    def peek(self, key, default=None):
        return self.get(key, default)

    def set(self, key, value):
        with self.lock:
            if len(self.items) > self.size:
                self.items.pop(next(iter(self.items)))
            self.items[key] = (value, self.clock())

    def __len__(self):
        return len(self.items)

    def load(self, key, make):
        with self.lock:
            if key not in self.items:
                self.set(key, make())
            return self.get(key)
'''
        },
        tests="""
import threading, time
from cache import Cache
now = [100.0]
def C(size=3, ttl=10): return Cache(size, ttl, clock=lambda: now[0])
c = C(); [c.set(k, k * 2) for k in "abc"]
assert c.get("a") == "aa"; c.set("d", 1); assert c.get("b", "no") == "no" and len(c) == 3
assert c.peek("c") == "cc"; c.set("e", 1); assert c.peek("c") is None and c.peek("a") == "aa"
now[0] += 9.99; assert c.get("e") == 1; now[0] += 0.01
assert c.get("e") is None and c.peek("a", 7) == 7 and len(c) == 0
c = C(); c.set("old", 1); now[0] += 6; c.set("x", 1); c.set("y", 1); c.get("old"); now[0] += 5; c.set("z", 1)
assert [c.peek(k) for k in ("old", "x", "y", "z")] == [None, 1, 1, 1]
c = C(2); c.set("a", 1); c.set("b", 1); c.set("a", 2); c.set("c", 1); assert c.peek("a") == 2 and c.peek("b") is None
c = C(2); c.set("a", 1); c.set("b", 1); c.set("b", 2); assert c.peek("a") == 1
c = C(); c.set("a", 1); now[0] += 6; c.set("a", 1); now[0] += 6; assert c.get("a") == 1
c = C(); c.set("n", None); assert c.get("n", "d") is None and c.load("n", lambda: 5) is None
c = C(50, 1000); calls = []
def make(): calls.append(1); time.sleep(0.05); return 42
got = []; ts = [threading.Thread(target=lambda: got.append(c.load("k", make)), daemon=True) for _ in range(8)]
[t.start() for t in ts]; [t.join(3) for t in ts]; assert got == [42] * 8 and len(calls) == 1, (got, calls)
gate = threading.Event(); t = threading.Thread(target=lambda: c.load("slow", lambda: gate.wait(3)), daemon=True); t.start(); time.sleep(0.05)
t0 = time.time(); assert c.load("fast", lambda: 1) == 1 and c.get("k") == 42; c.set("m", 1); assert time.time() - t0 < 0.5; gate.set(); t.join(3)
bad = ValueError("x"); errors = []; n = []
def fail(): n.append(1); time.sleep(0.05); raise bad
def ask():
    try: c.load("f", fail)
    except ValueError as e: errors.append(e)
ts = [threading.Thread(target=ask, daemon=True) for _ in range(5)]; [t.start() for t in ts]; [t.join(3) for t in ts]
assert len(errors) == 5 and len(n) == 1 and c.load("f", lambda: 3) == 3, (errors, n)
def nested(): return c.load("in", lambda: 1) + 1
r = []; t = threading.Thread(target=lambda: r.append(c.load("out", nested)), daemon=True); t.start(); t.join(2); assert r == [2], "deadlock"
""",
        solution={
            "cache.py": """import threading
import time
from concurrent.futures import Future


class Cache:
    def __init__(self, size, ttl, clock=time.monotonic):
        self.size, self.ttl, self.clock = size, ttl, clock
        self.items, self.loading = {}, {}
        self.lock = threading.RLock()

    def _live(self, key):
        item = self.items.get(key)
        if item and self.clock() - item[1] >= self.ttl:
            del self.items[key]
            return None
        return item

    def _sweep(self):
        for key in list(self.items):
            self._live(key)

    def get(self, key, default=None):
        with self.lock:
            item = self._live(key)
            if not item:
                return default
            self.items[key] = self.items.pop(key)
            return item[0]

    def peek(self, key, default=None):
        with self.lock:
            item = self._live(key)
            return item[0] if item else default

    def set(self, key, value):
        with self.lock:
            self.items.pop(key, None)
            if len(self.items) >= self.size:
                self._sweep()
            while self.items and len(self.items) >= self.size:
                del self.items[next(iter(self.items))]
            if self.size > 0:
                self.items[key] = (value, self.clock())

    def __len__(self):
        with self.lock:
            self._sweep()
            return len(self.items)

    def load(self, key, make):
        with self.lock:
            item = self._live(key)
            if item:
                self.items[key] = self.items.pop(key)
                return item[0]
            future = self.loading.get(key)
            mine = future is None
            if mine:
                future = self.loading[key] = Future()
        if not mine:
            return future.result()
        try:
            value = make()
        except BaseException as error:
            with self.lock:
                del self.loading[key]
            future.set_exception(error)
            raise
        with self.lock:
            self.set(key, value)
            del self.loading[key]
        future.set_result(value)
        return value
"""
        },
    ),
]
