#!/usr/bin/env python3
"""Static import graph over the product package, for ``ci_affected.py`` (SR-2485).

``ci_affected`` maps a changed module to the tests that import it DIRECTLY. The
scorer is the one place that is known not to be enough: the fixture-lex gates
reach it through ``corpus_render.diagnose`` -> ``boundary_score_api.score_schematic``
-> ``score_pool`` -> ``pair_classify`` and import none of the modules on that
path. SR-1632 answered that with a hand-kept ``SCORER_CORE`` list, and the list
went stale the moment the scorer grew a sibling it did not name: SR-2454 changed
``pair_classify`` / ``glyph_pierce`` / ``power_glyph_ink``, the selector picked
nine files, ``tests/test_pierce_clear_126.py`` was not among them, and ``main``
went red (SR-2484).

This module answers: *which product files does a given entry module reach,
transitively, through its imports?* ``ci_affected`` asks it for the scorer's
entry points, so the scorer core is DERIVED from the code instead of listed.

Two boundaries keep the closure meaningful (both measured on SR-2454's tree):

  * **Package ``__init__`` modules are not followed.** ``authoring/__init__.py``
    re-exports ``build_project`` and with it most of the package; through it the
    closure of ``boundary_score_api`` is 621 modules — the whole tree — which
    would make every diff a lex-gate diff.
  * **The walk can be confined to a subtree** (``within``). Even without the
    ``__init__`` hubs, function-local imports in the scorer reach into
    ``authoring/pcb`` and ``autorouter`` (225 modules). Confined to
    ``authoring/sch/`` it is 47 of that package's 105 modules — the scorer and
    the geometry it prices with, and nothing the emitter alone owns.

Function-local imports ARE followed: this tree breaks its cycles with them and
they are real call-time dependencies (``score_schematic`` reaches every
detector that way). ``ast`` only — nothing is imported or executed.
"""
from __future__ import annotations

import ast
from pathlib import Path


class ImportGraph:
    """Lazy module -> imported-modules graph over one importable package dir."""

    def __init__(self, pkg_dir: Path,
                 extra_roots: tuple[tuple[Path, str], ...] = ()):
        self.pkg_dir = Path(pkg_dir)                 # …/kicad_mcp/kicad_mcp
        # More importable dirs and their dotted names, e.g.
        # (packages/silkroute-core/src/silkroute/core, "silkroute.core") once
        # code moves out of the legacy package (SR-3087). ``product_tree.roots``
        # lists the tree's; a test's synthetic package passes none.
        self.roots: list[tuple[Path, str]] = [
            (self.pkg_dir.resolve(), self.pkg_dir.name),
            *((Path(d).resolve(), n) for d, n in extra_roots)]
        self._mods: dict[str, Path] | None = None
        self._edges: dict[str, set[str]] = {}

    @classmethod
    def for_tree(cls, repo: Path) -> "ImportGraph":
        """The graph of a whole checkout: the legacy package and every
        ``packages/*/src/silkroute/*`` root (``product_tree``)."""
        import product_tree  # sibling script; on sys.path when run from .github
        rs = product_tree.roots(repo)
        return cls(rs[0].path, tuple((r.path, r.name) for r in rs[1:]))

    # -- names <-> files -----------------------------------------------------
    def module_name(self, path: Path) -> str:
        p = Path(path).resolve()
        for root, name in self.roots:
            try:
                rel = p.relative_to(root)
            except ValueError:
                continue
            parts = list(rel.with_suffix("").parts)
            if parts and parts[-1] == "__init__":
                parts = parts[:-1]
            return ".".join([name, *parts])
        raise ValueError(f"{path} is under none of {[str(r) for r, _ in self.roots]}")

    def modules(self) -> dict[str, Path]:
        if self._mods is None:
            self._mods = {}
            for root, _name in self.roots:
                if not root.is_dir():
                    continue
                for p in sorted(root.rglob("*.py")):
                    if "tests" in p.relative_to(root).parts:
                        continue
                    self._mods[self.module_name(p)] = p
        return self._mods

    def _is_package(self, mod: str) -> bool:
        p = self.modules().get(mod)
        return p is not None and p.name == "__init__.py"

    # -- edges ---------------------------------------------------------------
    def _resolve(self, dotted: str) -> str | None:
        """Longest prefix of ``dotted`` that is a module of the package."""
        mods = self.modules()
        while dotted and dotted not in mods:
            dotted = dotted.rpartition(".")[0]
        return dotted or None

    def imports_of(self, mod: str) -> set[str]:
        """Package modules ``mod`` imports, at any depth, minus package hubs."""
        if mod in self._edges:
            return self._edges[mod]
        path = self.modules().get(mod)
        out: set[str] = set()
        self._edges[mod] = out
        if path is None:
            return out
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            return out
        here = mod.split(".") if self._is_package(mod) else mod.split(".")[:-1]
        targets: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                targets.extend(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base_parts = here[: len(here) - (node.level - 1)]
                    base = ".".join(base_parts + ([node.module] if node.module else []))
                else:
                    base = node.module or ""
                targets.append(base)
                # ``from pkg import submodule`` names a module, not an attribute.
                targets.extend(f"{base}.{a.name}" for a in node.names if a.name != "*")
        for t in targets:
            r = self._resolve(t)
            if r and r != mod and not self._is_package(r):
                out.add(r)
        return out

    # -- boundary edges (SR-3085) ---------------------------------------------
    def boundary_imports(self, mod: str) -> list[tuple[str, int, bool]]:
        """``(target, lineno, lazy)`` for every package module ``mod`` imports.

        The layer check (``layer_ratchet.py``) asks a different question from
        :meth:`imports_of`, so the edges differ in two ways:

          * A package hub IS a target when it is what the statement names.
            ``from kicad_mcp.authoring import build_project`` runs
            ``authoring/__init__.py`` and binds an attribute of it, which is a
            real dependency on the authoring package. ``from kicad_mcp.authoring
            import pcb_writer`` names a submodule, so the edge goes to the
            submodule and not to the hub.
          * Implicit parent imports are NOT edges. ``import a.b.c`` also runs
            ``a/__init__`` and ``a/b/__init__``, but that coupling disappears the
            moment ``c`` moves into its own package, which is what the check is
            for. The root package (``kicad_mcp``) is never a target either.

        ``lazy`` is True for an import inside a function body: the tree breaks
        its cycles that way, and once packages install separately such an
        import fails at call time, not at install time (SR-3084).
        """
        path = self.modules().get(mod)
        if path is None:
            return []
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            return []
        mods = self.modules()
        root = self.pkg_dir.name
        here = mod.split(".") if self._is_package(mod) else mod.split(".")[:-1]
        found: list[tuple[str, int, bool]] = []

        def add(dotted: str, lineno: int, lazy: bool) -> None:
            r = self._resolve(dotted)
            if r and r != mod and r != root:
                found.append((r, lineno, lazy))

        def visit(node: ast.AST, lazy: bool) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.Import):
                    for a in child.names:
                        add(a.name, child.lineno, lazy)
                elif isinstance(child, ast.ImportFrom):
                    if child.level:
                        base_parts = here[: len(here) - (child.level - 1)]
                        base = ".".join(base_parts + ([child.module] if child.module else []))
                    else:
                        base = child.module or ""
                    attr = False
                    for a in child.names:
                        sub = f"{base}.{a.name}"
                        if a.name != "*" and sub in mods:
                            add(sub, child.lineno, lazy)
                        else:
                            attr = True
                    if attr:
                        add(base, child.lineno, lazy)
                visit(child, lazy or isinstance(
                    child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)))

        visit(tree, False)
        return found

    # -- closure -------------------------------------------------------------
    def _below(self, dotted: str) -> str:
        """``dotted`` with its root's name taken off (``kicad_mcp.authoring.sch.``
        and ``silkroute.schematic.authoring.sch.`` -> ``authoring.sch.``): a
        moved module keeps its path below its root (SR-3087), so a ``within``
        written with the legacy name still confines the walk after a move."""
        for _root, name in sorted(self.roots, key=lambda r: -len(r[1])):
            if dotted == name or dotted.startswith(name + "."):
                return dotted[len(name) + 1:]
        return dotted

    def closure(self, entries: list[Path], within: str = "") -> set[Path]:
        """Files reachable from ``entries`` (included) through their imports.

        ``within`` is a dotted prefix (``kicad_mcp.authoring.sch.``); modules
        outside it are neither included nor walked through.
        """
        mods = self.modules()
        seen: set[str] = set()
        stack = []
        for e in entries:
            name = self.module_name(e)
            if name in mods and name not in seen:
                seen.add(name)
                stack.append(name)
        while stack:
            for dep in self.imports_of(stack.pop()):
                if self._below(dep).startswith(self._below(within)) and dep not in seen:
                    seen.add(dep)
                    stack.append(dep)
        return {mods[m] for m in seen}
