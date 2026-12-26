"""What tools there are, read from the source of the tool modules (#875).

Importing every tool module takes seconds. Their source says the same: a tool is a
function under ``@mcp.tool()``, or a name in a module's ``_TOOLS`` tuple, in
``silkrein/server/tools/`` or the openEMS server. ``test_command_line_875`` holds this
list equal to the registry.
"""
from __future__ import annotations

import ast
import difflib
from dataclasses import dataclass
from pathlib import Path

from silkrein.server.tool_descriptions import as_sent

TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
OPENEMS = "silkrein.em.openems.server"
Function = ast.FunctionDef | ast.AsyncFunctionDef

#: Tools whose partner lives in the process that called the one before. A command is a
#: process of its own, so they cannot do their work from a shell.
SESSION_ONLY = {
    **dict.fromkeys(("ipc_begin_batch", "ipc_end_batch", "ipc_batch_status",
                     "ipc_rollback_batch"),
                    "a batch lives in the server that began it"),
    **dict.fromkeys(("start_library_server", "stop_library_server"),
                    "the library server lives and ends with the process that started it"),
}


@dataclass(frozen=True)
class Entry:
    """One tool: its name, the module that registers it, and its description."""

    name: str
    module: str
    description: str

    @property
    def group(self) -> str:
        return "openems" if self.module == OPENEMS else self.module.rpartition(".")[2]

    @property
    def summary(self) -> str:
        """The first sentence of the description, on one line."""
        text = " ".join(self.description.split("\n\n")[0].split())
        return text.split(". ")[0].rstrip(".")


def _is_tool(node: ast.expr) -> bool:
    call = node.func if isinstance(node, ast.Call) else node
    return isinstance(call, ast.Attribute) and call.attr == "tool"


def _functions(tree: ast.Module) -> dict[str, Function]:
    return {n.name: n for n in tree.body if isinstance(n, Function)}


def _table(tree: ast.Module) -> list[str]:
    """The functions in the module's ``_TOOLS`` tuple, bare or as a wrapper's argument."""
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Tuple) and any(
                isinstance(t, ast.Name) and t.id == "_TOOLS" for t in node.targets):
            inner = [a for e in node.value.elts
                     for a in (e.args if isinstance(e, ast.Call) else [e])]
            return [n.id for n in inner if isinstance(n, ast.Name)]
    return []


def _file_of(module: str) -> Path | None:
    """The source of a ``silkrein`` module, found without importing its parents."""
    import silkrein
    top, *rest = module.split(".")
    if top != "silkrein":
        return None
    for root in silkrein.__path__:
        base = Path(root).joinpath(*rest)
        for path in (base.with_suffix(".py"), base / "__init__.py"):
            if path.is_file():
                return path
    return None


def _parsed(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _imported(tree: ast.Module, module: str, name: str) -> Function | None:
    """The function ``name`` that ``module`` imports, from the file that defines it."""
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and any(
                (a.asname or a.name) == name for a in node.names):
            up = module.split(".")[:-node.level] if node.level else []
            home = ".".join([*up, *([node.module] if node.module else [])])
            path = _file_of(home)
            return _functions(_parsed(path)).get(name) if path else None
    return None


def _entries(path: Path, module: str) -> list[Entry]:
    tree = _parsed(path)
    own = _functions(tree)
    tools = {n: f for n, f in own.items() if any(map(_is_tool, f.decorator_list))}
    tools |= {n: own.get(n) or _imported(tree, module, n) for n in _table(tree)}
    return [Entry(n, module, as_sent(ast.get_docstring(f, clean=False)) if f else "")
            for n, f in tools.items()]


def _sources() -> list[tuple[Path, str]]:
    out = [(p, f"silkrein.server.tools.{p.stem}")
           for p in sorted(TOOLS_DIR.glob("*.py")) if p.stem != "__init__"]
    openems = _file_of(OPENEMS)
    if openems is not None:
        out.append((openems, OPENEMS))
    return out


def load() -> dict[str, Entry]:
    """Every tool by name."""
    return {e.name: e for path, module in _sources() for e in _entries(path, module)}


def module_of(name: str) -> str | None:
    """The module that registers ``name``; parses only files that can."""
    for path, module in _sources():
        text = path.read_text(encoding="utf-8")
        if f"def {name}(" in text or ("\n_TOOLS = " in text and name in text):
            tree = ast.parse(text)
            made = _functions(tree).get(name)
            if name in _table(tree) or (made and any(map(_is_tool, made.decorator_list))):
                return module
    return None


def near(name: str) -> list[str]:
    """Registered names close to a misspelt one."""
    names = load()
    close = difflib.get_close_matches(name, names, 4, 0.6)
    return close or [e.name for e in search(name.split("_"), names)[:4]]


def search(words: list[str], entries: dict[str, Entry]) -> list[Entry]:
    """The entries that fit ``words``, best first: a word in the name counts most, then
    one in the first sentence, then one anywhere in the description."""
    wanted = [w.lower() for w in words if w]

    def fit(e: Entry) -> tuple[int, int]:
        name, first, rest = e.name.lower(), e.summary.lower(), e.description.lower()
        points = [9 if w in name.split("_") else 6 if w in name else 3 if w in first
                  else 1 if w in rest else 0 for w in wanted]
        return sum(p > 0 for p in points), sum(points)

    ranked = sorted(((fit(e), e) for e in entries.values()),
                    key=lambda r: (-r[0][0], -r[0][1], r[1].name))
    best = ranked[0][0][0] if ranked else 0
    return [e for (hits, points), e in ranked if hits == best and points > 0]
