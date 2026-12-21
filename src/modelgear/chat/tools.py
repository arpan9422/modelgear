"""The chat agent's tools. File tools can only touch one folder, and nothing runs commands."""

from __future__ import annotations

import ast
import math
import operator
from datetime import datetime
from pathlib import Path

MAX_FILE = 100_000
MAX_RESULT = 20_000


class ToolError(Exception):
    """Shown to the model, so it can correct itself."""


OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}
FUNCTIONS = {name: getattr(math, name) for name in ("sqrt", "sin", "cos", "tan", "log", "log10")}
FUNCTIONS |= {"abs": abs, "round": round, "min": min, "max": max}


def calculate(expression: str) -> str:
    def value(node: ast.AST):
        match node:
            case ast.Expression():
                return value(node.body)
            case ast.Constant(value=int() | float() as number) if not isinstance(number, bool):
                return number
            case ast.Name(id="pi" | "e" as name):
                return getattr(math, name)
            case ast.BinOp(op=ast.Pow()):
                base, power = value(node.left), value(node.right)
                if abs(power) > 1000 or abs(base) > 1e100:
                    raise ToolError("That power is too large")
                return base**power
            case ast.BinOp() if type(node.op) in OPERATORS:
                return OPERATORS[type(node.op)](value(node.left), value(node.right))
            case ast.UnaryOp() if type(node.op) in OPERATORS:
                return OPERATORS[type(node.op)](value(node.operand))
            case ast.Call(func=ast.Name(id=name), keywords=[]) if name in FUNCTIONS:
                return FUNCTIONS[name](*(value(a) for a in node.args))
        raise ToolError("Only numbers, + - * / // % **, brackets and basic functions work here")

    if len(expression) > 500:
        raise ToolError("That expression is too long")
    try:
        return str(value(ast.parse(expression.strip(), mode="eval")))
    except (SyntaxError, ArithmeticError, ValueError, TypeError, RecursionError) as error:
        raise ToolError(f"Cannot work that out: {error}") from None


def current_time() -> str:
    return datetime.now().astimezone().strftime("%A %d %B %Y, %H:%M (UTC%z)")


class Workspace:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def path(self, name: str) -> Path:
        root = self.folder.resolve()
        # A colon means a drive or a hidden Windows stream.
        if not name.strip() or ":" in name or "\0" in name:
            raise ToolError("That is not a usable file name")
        path = (root / name).resolve()
        if not path.is_relative_to(root) or path == root:
            raise ToolError("Files outside the chat's folder are off limits")
        return path

    def list_files(self) -> str:
        if not self.folder.exists():
            return "The folder is empty."
        files = [p for p in sorted(self.folder.rglob("*")) if p.is_file()][:200]
        lines = [f"{p.relative_to(self.folder).as_posix()} ({p.stat().st_size} B)" for p in files]
        return "\n".join(lines) or "The folder is empty."

    def read_file(self, name: str) -> str:
        path = self.path(name)
        if not path.is_file():
            raise ToolError(f"There is no file called {name}")
        if path.stat().st_size > MAX_FILE:
            raise ToolError("That file is too large to read")
        try:
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise ToolError("That is not a text file") from None

    def write_file(self, name: str, content: str) -> str:
        path = self.path(name)
        data = content.encode()
        if len(data) > MAX_FILE:
            raise ToolError("That is too much text for one file")
        existed = path.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return f"{'Replaced' if existed else 'Created'} {name} ({len(data)} B)"


def schema(name: str, description: str, fields: dict[str, str] | None = None) -> dict:
    fields = fields or {}
    properties = {key: {"type": "string", "description": text} for key, text in fields.items()}
    return {
        "name": name,
        "description": description,
        "input_schema": {"type": "object", "properties": properties, "required": list(fields)},
    }


TOOLS = [
    schema(
        "calculate",
        "Work out an arithmetic expression exactly. Use it for any sum you are not certain of.",
        {"expression": "For example: (1499 * 12) * 1.18"},
    ),
    schema("current_time", "Get the current date, time and time zone."),
    schema("list_files", "List the files in the chat's own folder."),
    schema("read_file", "Read a text file from the chat's own folder.", {"name": "File name"}),
    schema(
        "write_file",
        "Create or replace a text file in the chat's own folder.",
        {"name": "File name, for example notes.md", "content": "The file's whole new content"},
    ),
]


def run_tool(name: str, arguments: object, workspace: Workspace) -> str:
    tools = {
        "calculate": calculate,
        "current_time": current_time,
        "list_files": workspace.list_files,
        "read_file": workspace.read_file,
        "write_file": workspace.write_file,
    }
    spec = next((t for t in TOOLS if t["name"] == name), None)
    if spec is None:
        raise ToolError(f"There is no tool called {name}")
    fields = spec["input_schema"]["required"]
    if (
        not isinstance(arguments, dict)
        or set(arguments) != set(fields)
        or not all(isinstance(value, str) for value in arguments.values())
    ):
        raise ToolError(f"{name} needs exactly these text fields: {', '.join(fields) or 'none'}")
    try:
        return tools[name](**arguments)[:MAX_RESULT]
    except (OSError, ValueError) as error:
        raise ToolError(f"The file could not be used: {error}") from None
