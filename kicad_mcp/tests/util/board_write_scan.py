"""Every raw file write that a build can reach, found by reading the source (#944).

``raw_writes(roots)`` walks a call graph over ``packages/`` from ``roots`` and returns the
places that write a file without going through ``silkrein.core.authoring.board_record``.
Nothing is imported or run. What it follows and what it cannot is in the docstring of
``tests/test_board_writes_scan_944.py``, the test that uses it.
"""
from __future__ import annotations

import ast
import copy
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
RECORD = "silkrein.core.authoring.board_record"
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
#: Calls of a module's function that write the path they are given: which argument it is.
_CALLS = {"shutil.copy": 1, "shutil.copy2": 1, "shutil.copyfile": 1, "shutil.move": 1,
          "shutil.copytree": 1, "os.replace": 1, "os.rename": 1, "os.renames": 1,
          "os.link": 1, "os.symlink": 1, "os.fdopen": 0, "os.open": 0}
_OPENERS = {"open", "io.open", "codecs.open"}
#: ``p.write_text`` is counted wherever it is named, called or not (``w = p.write_text``).
_METHODS = {"write_text", "write_bytes"}
#: A program told to save the board it reads.
_SAVES = re.compile(r"^--save-board$|\bSaveBoard\(")


@dataclass
class _Module:
    name: str
    is_package: bool
    defs: dict[str, list[ast.AST]] = field(default_factory=lambda: defaultdict(list))
    imports: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    stars: list[str] = field(default_factory=list)


def _imports(nodes: Iterable[ast.AST], mod: _Module) -> dict[str, tuple[str, str | None]]:
    """``{local name: (module, name in it or None for the module itself)}``."""
    out: dict[str, tuple[str, str | None]] = {}
    for n in nodes:
        if isinstance(n, ast.Import):
            for a in n.names:
                out[a.asname or a.name.split(".")[0]] = (
                    a.name if a.asname else a.name.split(".")[0], None)
        elif isinstance(n, ast.ImportFrom):
            src = n.module or ""
            if n.level:
                parts = mod.name.split(".")
                parts = parts[:len(parts) - n.level + mod.is_package]
                src = ".".join([*parts, *([n.module] if n.module else [])])
            for a in n.names:
                if a.name == "*":
                    mod.stars.append(src)
                else:
                    out[a.asname or a.name] = (src, a.name)
    return out


def _top_level(body: list[ast.stmt]) -> Iterable[ast.stmt]:
    """The statements of a module, those under a top-level ``if`` / ``try`` / ``with`` too."""
    for s in body:
        yield s
        for part in ("body", "orelse", "finalbody", "handlers"):
            if not isinstance(s, (*_FUNCS, ast.ClassDef)):
                for sub in getattr(s, part, ()):
                    yield from _top_level(sub.body if isinstance(sub, ast.ExceptHandler)
                                          else [sub])


def _dotted(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (base := _dotted(node.value)):
        return f"{base}.{node.attr}"
    return None


class Tree:
    """The modules under ``packages/``."""

    def __init__(self) -> None:
        self.modules: dict[str, _Module] = {}
        self.text: dict[str, str] = {}
        self._scopes: dict[tuple[str, str], list[_Scope]] = {}
        sys.path.insert(0, str(REPO / ".github"))
        import product_tree
        for root, path in product_tree.iter_py(REPO):
            if root.package is not None:
                self._read(product_tree.module_name(root, path), path.name == "__init__.py",
                           path.read_text(encoding="utf-8"))

    def replaced(self, name: str, text: str) -> Tree:
        """This tree with ``text`` as the source of the module ``name``."""
        new = copy.copy(self)
        new.modules, new.text = dict(self.modules), dict(self.text)
        new._scopes = {at: s for at, s in self._scopes.items() if at[0] != name}
        new._read(name, self.modules[name].is_package, text)
        return new

    def _read(self, name: str, is_package: bool, text: str) -> None:
        mod = self.modules[name] = _Module(name, is_package)
        self.text[name] = text
        top = list(_top_level(ast.parse(text).body))
        mod.imports = _imports(top, mod)
        for s in top:
            if isinstance(s, (*_FUNCS, ast.ClassDef)):
                mod.defs[s.name].append(s)
            elif isinstance(s, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                for t in s.targets if isinstance(s, ast.Assign) else [s.target]:
                    for n in ast.walk(t):
                        if isinstance(n, ast.Name):
                            mod.defs[n.id].append(s)      # a table of functions

    def scopes(self, at: tuple[str, str]) -> list[_Scope]:
        if at not in self._scopes:
            self._scopes[at] = [_Scope(self, at[0], n) for n in self.modules[at[0]].defs[at[1]]]
        return self._scopes[at]

    def resolve(self, module: str, name: str | None, seen=()) -> tuple[str, str | None] | None:
        """Where ``name`` of ``module`` is defined, through re-exports; a module is
        ``(module, None)``; ``None`` for anything outside ``packages/``."""
        if name is None:
            return (module, None) if module in self.modules else None
        if (module, name) in seen:
            return None
        mod = self.modules.get(module)
        if mod is not None:
            if name in mod.defs:
                return module, name
            if name in mod.imports:
                return self.resolve(*mod.imports[name], (*seen, (module, name)))
            for star in mod.stars:
                if found := self.resolve(star, name, (*seen, (module, name))):
                    return found
        sub = f"{module}.{name}"
        return (sub, None) if sub in self.modules else None


@dataclass(frozen=True)
class Write:
    """One raw write. ``key`` names it without a line number, so an edit above it
    changes nothing."""
    module: str
    func: str
    what: str
    line: int

    @property
    def key(self) -> str:
        return f"{self.module}:{self.func}: {self.what}"


class _Scope:
    """What the names in one definition mean."""

    def __init__(self, tree: Tree, module: str, node: ast.AST):
        self.tree, self.mod = tree, tree.modules[module]
        self.nodes = list(ast.walk(node))
        self.imports = {**self.mod.imports, **_imports(self.nodes, self.mod)}
        self.targets = frozenset(self._targets())

    def external(self, node: ast.AST) -> str | None:
        """The full dotted name of a standard-library function, whatever it is called here."""
        dotted = _dotted(node)
        if dotted is None:
            return None
        head, _, rest = dotted.partition(".")
        if head in self.imports:
            src, name = self.imports[head]
            head = f"{src}.{name}" if name else src
        return f"{head}.{rest}" if rest else head

    def _targets(self) -> Iterable[tuple[str, str]]:
        """The product definitions this one names."""
        for n in self.nodes:
            dotted = _dotted(n) if isinstance(n, (ast.Name, ast.Attribute)) else None
            if dotted is None:
                continue
            head, *rest = dotted.split(".")
            at = (self.tree.resolve(*self.imports[head]) if head in self.imports
                  else self.tree.resolve(self.mod.name, head))
            for part in rest:
                if at is None or at[1] is not None:
                    break
                at = self.tree.resolve(at[0], part)
            if at is not None and at[1] is not None:
                yield at

    def writes(self) -> Iterable[tuple[str, int]]:
        for n in self.nodes:
            if isinstance(n, ast.Attribute) and n.attr in _METHODS:
                if self.external(n.value) != RECORD:
                    yield f"{ast.unparse(n.value)}.{n.attr}", n.lineno
            elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                if _SAVES.search(n.value):
                    yield "a program saves the board", n.lineno
            elif isinstance(n, ast.Call) and (what := self._call(n)):
                yield what, n.lineno

    def _call(self, n: ast.Call) -> str | None:
        name, at = self.external(n.func), n.args[0] if n.args else None
        if name in _CALLS:
            dst = [*n.args, *(k.value for k in n.keywords if k.arg in ("dst", "path"))]
            i = min(_CALLS[name], len(dst) - 1)
            return f"{name} -> {ast.unparse(dst[i]) if dst else '?'}"
        if name in _OPENERS:
            return f"open({ast.unparse(at) if at else '?'})" if _writes(n, 1) else None
        return self._method(n, at) if isinstance(n.func, ast.Attribute) else None

    def _method(self, n: ast.Call, at: ast.expr | None) -> str | None:
        on, attr = ast.unparse(n.func.value), n.func.attr
        # ``tarfile.open(path, mode)`` takes the path first, ``path.open(mode)`` has it
        if attr == "open" and _writes(n, int(on in self.imports)):
            return f"{on}.open"
        if attr == "refill_zones" and at:             # kicad-cli saves the board it fills
            return f"refill_zones({ast.unparse(at)})"
        # ``str.replace`` takes two arguments and ``dataclasses.replace`` keywords
        if (attr in ("replace", "rename") and len(n.args) == 1 and not n.keywords
                and on not in self.imports):
            return f"{on}.{attr} -> {ast.unparse(at)}"
        return None


def _writes(call: ast.Call, i: int) -> bool:
    """Whether an ``open`` may write: a mode that is no literal counts."""
    mode = next((k.value for k in call.keywords if k.arg == "mode"),
                call.args[i] if len(call.args) > i else None)
    if mode is None:
        return False
    if isinstance(mode, ast.Constant):
        return isinstance(mode.value, str) and bool(set(mode.value) & set("wax+"))
    return True


def reached(tree: Tree, roots: Iterable[tuple[str, str]]) -> set[tuple[str, str]]:
    """Every definition of ``packages/`` that ``roots`` name, directly or through others."""
    todo, seen = list(roots), set()
    while todo:
        at = todo.pop()
        if at in seen or at[0] == RECORD:
            continue
        seen.add(at)
        for scope in tree.scopes(at):
            todo += scope.targets
    return seen


def raw_writes(tree: Tree, roots: Iterable[tuple[str, str]]) -> list[Write]:
    """The writes in what ``roots`` reach that do not go through ``board_record``."""
    out = [Write(*at, what, line) for at in reached(tree, roots)
           for scope in tree.scopes(at) for what, line in scope.writes()]
    return sorted(out, key=lambda w: (w.module, w.line, w.what))


def counted(writes: Iterable[Write]) -> dict[str, int]:
    """``{key: how many}``: a second write like a listed one is a new write."""
    return dict(sorted(Counter(w.key for w in writes).items()))
