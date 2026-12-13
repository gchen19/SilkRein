"""Pinned-digest tests a diff reaches through any number of imports (SR-3124).

``ci_affected.py`` maps a changed module to the test files that import it
DIRECTLY. PR SR-3121 changed ``authoring/impedance_coupon.py`` and the line
models under it; ``tests/test_panel_coupons_side_2711.py`` pins the sha256 of
five emitted panels whose coupon widths that code solves, but imports only
``authoring.panelize`` and ``authoring.panel_coupons`` (``panelize ->
panel_coupons -> impedance_coupon -> analysis.tline``). Neither PR lane ran it.

The full transitive closure is most of the suite (through ``build_project``),
so it is not what the selector runs. This module answers the narrower question
the SR-3124 decision asks for: *which test files that carry a pinned digest reach
a changed module through their imports, at any depth?* Those are always
selected.

**What "carries a pinned digest" means** — a static scan of the test file's
text (:func:`carries_pinned_digest`), the issue's own definition
(``sha256`` / ``hexdigest``) widened only to its obvious spellings:

  * it names a hash (``hashlib``, ``hexdigest``, ``sha256`` and the other
    ``hashlib`` algorithms, ``crc32`` / ``adler32``), or
  * it holds a quoted hex literal of 32+ digits (a stored digest), or
  * it opts in with the comment ``# ci-affected: pinned-digest`` — for a test
    that pins bytes through a helper and names no hash itself.

A scan and not a pytest marker, because a marker is exactly the thing a new
test forgets: the file that wrote ``hashlib.sha256(...).hexdigest() == "…"``
is classified the day it is written. ``tests/test_ci_affected_pinned_3124.py``
checks the scan against an independent AST reading of every test file.

**The graph** is static (``ast``; nothing imported or executed) and differs
from :class:`ci_import_graph.ImportGraph`'s scorer closure in three ways:

  * The file list comes from ``git ls-files`` (tracked + untracked-not-ignored),
    never a directory walk: a walk of the repo reads every checkout nested
    under ``.claude/worktrees/``.
  * Test modules are nodes too. The SR-3121 test imports
    ``tests.test_panel_coupons_2640``; a helper under ``tests/util`` is how many
    tests reach the product.
  * A package ``__init__`` IS followed when a statement takes an attribute
    from it (``from kicad_mcp.authoring import build_project`` depends on what
    ``authoring/__init__.py`` imports). The scorer closure drops those hubs to
    stay small; here the start set is already small (the pinned files), and
    dropping the hub would lose every pinned test that builds through
    ``build_project``. A package that is only a path component
    (``import a.b.c`` running ``a/__init__``) is not an edge.

Imports inside functions are followed (``ast.walk``): this tree breaks its
cycles with them and they are real call-time dependencies.

Not seen, by construction: a module named only in a string
(``importlib.import_module("…")``, a ``mock.patch`` target), a subprocess, and
the standalone-script trees (``evals/``, ``.github/``, ``scripts/``) that tests
reach by file path. ``ci_affected``'s needle passes still cover the script
trees.
"""
from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import product_tree
    from ci_import_graph import ImportGraph
finally:
    sys.path.pop(0)

TESTS_REL = "kicad_mcp/tests"
TESTS_NAME = "tests"

#: Opt-in for a test that pins bytes without naming a hash (through a helper).
PINNED_MARKER = "ci-affected: pinned-digest"

_HASH_WORD = re.compile(
    r"hashlib|hexdigest|sha(?:1|224|256|384|512)\b|sha3_|blake2|\bmd5\b|crc32|adler32")
_HEX_LITERAL = re.compile(r"""(["'])[0-9a-fA-F]{32,}\1""")


def carries_pinned_digest(text: str) -> bool:
    """True when a test file's text pins a digest (see the module docstring)."""
    return (PINNED_MARKER in text
            or _HASH_WORD.search(text) is not None
            or _HEX_LITERAL.search(text) is not None)


def tracked_py(repo: Path, *pathspecs: str) -> list[str]:
    """Every ``.py`` file git knows under ``pathspecs``, repo-relative: tracked,
    plus untracked files that are not ignored (a WORKTREE diff sees a file
    before ``git add``).

    Files deleted from the working tree are dropped. A git failure raises: a
    selector that cannot list the tree must not report "nothing reached"
    (the SR-1589 rule).
    """
    cmd = ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
           "--", *pathspecs]
    out = subprocess.run(cmd, capture_output=True, text=True, cwd=str(repo),
                         check=False)
    if out.returncode != 0:
        raise SystemExit(
            f"ci_pinned: `{' '.join(cmd)}` failed in {repo} "
            f"(rc={out.returncode}): {(out.stderr or '').strip()[:400]}")
    return [rel for rel in dict.fromkeys(out.stdout.split("\0"))
            if rel.endswith(".py") and "__pycache__" not in rel
            and (repo / rel).is_file()]


_BLOCKS = ("body", "orelse", "finalbody", "handlers", "cases")


def _import_statements(tree: ast.AST) -> list[ast.Import | ast.ImportFrom]:
    """Every ``import`` / ``from … import`` in a module, at any nesting depth.

    An import is a statement, so only statement blocks are descended — a
    function, class, ``if``, ``try``, ``with``, loop or ``match`` body — and no
    expression is visited. Same result as ``ast.walk`` at about a fifth of its
    time on this tree, which is most of what the selector spends here.
    """
    found: list[ast.Import | ast.ImportFrom] = []
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        for field in _BLOCKS:
            for child in getattr(node, field, None) or ():
                if isinstance(child, (ast.Import, ast.ImportFrom)):
                    found.append(child)
                elif isinstance(child, ast.AST):
                    stack.append(child)
    return found


class ReachGraph(ImportGraph):
    """Product modules and test modules of one checkout, with hub edges."""

    def __init__(self, repo: Path, files: list[str] | None = None):
        """``files``: repo-relative ``.py`` paths to build from; by default
        what ``git ls-files`` lists under the product roots and ``tests/``."""
        repo = Path(repo).resolve()
        rs = product_tree.roots(repo)
        self.repo = repo
        self.tests_dir = repo / TESTS_REL
        super().__init__(rs[0].path, (
            *((r.path, r.name) for r in rs[1:]),
            (self.tests_dir, TESTS_NAME)))
        # (repo-relative dir prefix, dotted name), longest prefix first.
        self._prefixes = sorted(
            ((d.relative_to(repo).as_posix() + "/", n) for d, n in self.roots),
            key=lambda pn: -len(pn[0]))
        if files is None:
            files = tracked_py(repo, *product_tree.PATHSPECS, TESTS_REL)
        mods: dict[str, Path] = {}
        for rel in files:
            name = self._name_of(rel)
            if name is not None:
                mods[name] = repo / rel
        self._mods = mods
        self._deps: dict[str, set[str]] = {}

    def _name_of(self, rel: str) -> str | None:
        """Dotted name of a repo-relative ``.py`` path: a test module, or a
        product module (``product_tree.is_product_path``); None for anything
        else (a package's own ``tests/``, docs, scripts)."""
        if not rel.endswith(".py"):
            return None
        for prefix, name in self._prefixes:
            if rel.startswith(prefix):
                if name != TESTS_NAME and not product_tree.is_product_path(rel):
                    return None
                parts = rel[len(prefix):-3].split("/")
                if parts[-1] == "__init__":
                    parts = parts[:-1]
                return ".".join([name, *parts])
        return None

    def node_of(self, rel: str) -> str | None:
        """The module a repo-relative ``.py`` path is, or None when it is not
        in the graph (docs, scripts, a deleted file)."""
        name = self._name_of(rel)
        return name if name in self.modules() else None

    def _resolve(self, dotted: str) -> str | None:
        """As the base class, plus a bare ``import lt3045_build``: test helpers
        are imported off ``tests/`` on ``sys.path`` as well as by package."""
        found = super()._resolve(dotted)
        if found is None and dotted:
            found = super()._resolve(f"{TESTS_NAME}.{dotted}")
            if found == TESTS_NAME:
                found = None
        return found

    def deps(self, mod: str) -> set[str]:
        """Modules ``mod`` imports at any depth, package hubs included when a
        statement takes an attribute from one."""
        if mod in self._deps:
            return self._deps[mod]
        out: set[str] = set()
        self._deps[mod] = out
        path = self.modules().get(mod)
        if path is None:
            return out
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
        except (SyntaxError, ValueError, OSError):
            return out
        mods = self.modules()
        here = mod.split(".") if self._is_package(mod) else mod.split(".")[:-1]
        targets: list[str] = []
        for node in _import_statements(tree):
            if isinstance(node, ast.Import):
                targets.extend(a.name for a in node.names)
            else:
                if node.level:
                    base_parts = here[: len(here) - (node.level - 1)]
                    base = ".".join(base_parts + ([node.module] if node.module else []))
                else:
                    base = node.module or ""
                attr = False
                for a in node.names:
                    sub = f"{base}.{a.name}"
                    if a.name != "*" and (sub in mods
                                          or f"{TESTS_NAME}.{sub}" in mods):
                        targets.append(sub)
                    else:
                        attr = True
                if attr:
                    targets.append(base)
        roots = {name for _dir, name in self.roots}
        for t in targets:
            r = self._resolve(t)
            # A root package's own ``__init__`` is never an edge: ``kicad_mcp``
            # is BROAD in ci_affected (a change there is FULL), and ``tests``
            # holds no code.
            if r and r != mod and r not in roots:
                out.add(r)
        return out

    def reaching(self, starts: list[str], changed: set[str]) -> dict[str, list[str]]:
        """``{start: one shortest import chain to a changed module}`` for each
        of ``starts`` that reaches any of ``changed`` (a start that IS changed
        reaches itself).

        One forward walk from all the starts collects the edges; one backward
        walk from the changed modules labels every module that reaches one
        with its next hop. A walk per start would re-cross the same closure
        (most of the tree, through ``build_project``) once for each.
        """
        importers: dict[str, list[str]] = {}
        seen = set(starts)
        stack = list(starts)
        while stack:
            m = stack.pop()
            for d in self.deps(m):
                importers.setdefault(d, []).append(m)
                if d not in seen:
                    seen.add(d)
                    stack.append(d)
        hop: dict[str, str | None] = {m: None for m in sorted(changed & seen)}
        queue = list(hop)
        while queue:
            nxt: list[str] = []
            for m in queue:
                for importer in sorted(importers.get(m, ())):
                    if importer not in hop:
                        hop[importer] = m
                        nxt.append(importer)
            queue = nxt
        found: dict[str, list[str]] = {}
        for start in starts:
            if start in hop:
                chain = [start]
                while hop[chain[-1]] is not None:
                    chain.append(hop[chain[-1]])
                found[start] = chain
        return found


def pinned_tests(repo: Path, graph: ReachGraph | None = None) -> dict[str, str]:
    """``{module name: tests/<file>}`` for every top-level ``test_*.py`` that
    carries a pinned digest. Top level only: that is what the selector emits."""
    graph = graph or ReachGraph(repo)
    out: dict[str, str] = {}
    for name, path in sorted(graph.modules().items()):
        if (path.parent == graph.tests_dir and path.name.startswith("test_")):
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if carries_pinned_digest(text):
                out[name] = f"{TESTS_NAME}/{path.name}"
    return out


def pinned_reach(repo: Path, changed_files: list[str],
                 graph: ReachGraph | None = None) -> dict[str, list[str]]:
    """``{tests/<file>: import chain}`` — the pinned-digest tests that reach a
    changed product or test module, with the chain that reaches it.

    ``changed_files`` are repo-relative paths as ``git diff --name-only`` prints
    them. Nothing is listed or parsed when none of them is a ``.py`` under a
    product root or ``tests/``.
    """
    repo = Path(repo).resolve()
    tests_prefix = TESTS_REL + "/"
    cand = [f for f in changed_files if f.endswith(".py")
            and (f.startswith(tests_prefix) or product_tree.is_product_path(f))]
    if not cand:
        return {}
    graph = graph or ReachGraph(repo)
    changed = {n for n in (graph.node_of(f) for f in cand) if n}
    if not changed:
        return {}
    pinned = pinned_tests(repo, graph)
    reach = graph.reaching(sorted(pinned), changed)
    return {pinned[m]: chain for m, chain in sorted(reach.items())}


def main(argv: list[str]) -> int:
    """``ci_pinned.py``                 -> list the pinned-digest test files
    ``ci_pinned.py <path> [<path>…]`` -> those that reach the given changed
    files, each with one import chain."""
    repo = product_tree.REPO_ROOT
    if not argv:
        for path in sorted(pinned_tests(repo).values()):
            print(path)
        return 0
    for path, chain in pinned_reach(repo, argv).items():
        print(f"{path}\n    {' -> '.join(chain)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
