#!/usr/bin/env python3
"""Façade re-export map for ``ci_affected.py`` (SR-1664).

The SR-604 / SR-1663 splits move a module's code VERBATIM into sibling modules and
leave the original path behind as a façade that re-exports every name::

    # authoring/pcb/board_placer.py  (198 lines, was 5,627)
    from .placer_cascade import place_board, ...
    from .placer_legalize import _legalize, ...

Tests keep importing the façade — that is the point of one. But the selector
maps a changed file to tests by grepping for ITS import forms, and no test
imports ``placer_cascade``. So after a split, a PR touching only a sibling
selected few or no tests, and the smoke lane went green having run none of the
module's suite: the same "lane asserts nothing while reporting success" class
as SR-876 / SR-1168, created by our own refactors and widened by every new one.

This module answers one question: *for a changed product module, which façades
hand its code to tests, and under which names?* The selector then picks a test
that imports the façade AND mentions one of those names.

Why names, and not simply "every test of the façade":

  * ``authoring/__init__.py`` is a façade too (SR-615), and its import needle
    ``kicad_mcp.authoring`` is a substring of nearly every test's imports. With
    no name filter, any change under a re-exported module would select the
    whole suite.
  * A name filter on the changed module's OWN names under-selects: a test calls
    ``board_placer.place_board`` (``placer_cascade``), which runs
    ``placer_legalize``. A ``placer_legalize`` diff must select that test even
    though the test never says ``_legalize``. So the affected set is closed
    over the imports AMONG the façade's siblings — and only among them. That
    boundary is deliberate: the selector maps direct importers, not the
    transitive dependants of the whole package, and this keeps it that way.

A re-export is a top-level ``from X import n`` whose bound name is never read in
the importing module's own body (or is listed in ``__all__``). That is exactly
what makes it a façade entry rather than a dependency, it is checkable with
``ast`` alone, and it needs no hand-kept table of which files were split.

Only files that mention the changed module's stem are parsed, so a typical diff
costs a few dozen ``ast.parse`` calls rather than the whole package.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

ALL = "*"           # "every name of this module" — the changed file itself


@dataclass
class _Module:
    # (source module path, name in the source, name bound here) per re-export.
    reexports: list[tuple[Path, str, str]] = field(default_factory=list)
    # source module path -> names imported from it (ALL for ``import mod``),
    # from imports at ANY depth: function-local imports are how this tree
    # breaks its cycles, and they are real call-time dependencies.
    deps: dict[Path, set[str]] = field(default_factory=dict)
    defined: set[str] = field(default_factory=set)      # top-level bound names


class FacadeIndex:
    """Lazy re-export index over one importable package directory."""

    def __init__(self, pkg_dir: Path,
                 extra_roots: tuple[tuple[Path, str], ...] = ()):
        self.pkg_dir = Path(pkg_dir)                    # …/kicad_mcp/kicad_mcp
        # (dir, dotted import name) of every root, the legacy package first;
        # ``for_tree`` adds the ``packages/*/src/silkroute/*`` ones (SR-3087), so
        # a façade that re-exports moved code is still a façade.
        self.roots: list[tuple[Path, list[str]]] = [
            (self.pkg_dir, [self.pkg_dir.name]),
            *((Path(d), n.split(".")) for d, n in extra_roots)]
        self._modules: dict[Path, _Module] = {}
        self._text: dict[Path, str] | None = None

    @classmethod
    def for_tree(cls, repo: Path) -> "FacadeIndex":
        """The index of a whole checkout: every root ``product_tree`` lists."""
        import product_tree  # sibling script; on sys.path when run from .github
        rs = product_tree.roots(repo)
        return cls(rs[0].path, tuple((r.path, r.name) for r in rs[1:]))

    # -- files ---------------------------------------------------------------
    def _texts(self) -> dict[Path, str]:
        if self._text is None:
            self._text = {}
            for root, _name in self.roots:
                if not root.is_dir():
                    continue
                for p in sorted(root.rglob("*.py")):
                    if "tests" in p.relative_to(root).parts:
                        continue
                    try:
                        self._text[p] = p.read_text(encoding="utf-8", errors="ignore")
                    except OSError:
                        continue
        return self._text

    def _dotted(self, path: Path) -> list[str]:
        for root, name in self.roots:
            try:
                rel = path.relative_to(root)
            except ValueError:
                continue
            parts = [*name, *rel.with_suffix("").parts]
            return parts[:-1] if parts[-1] == "__init__" else parts
        raise ValueError(f"{path} is under no root of the index")

    def _resolve(self, dotted: list[str]) -> Path | None:
        for root, name in self.roots:
            if dotted[:len(name)] != name:
                continue
            base = root.joinpath(*dotted[len(name):])
            for cand in (base.with_suffix(".py"), base / "__init__.py"):
                if cand in self._texts():
                    return cand
        return None

    @staticmethod
    def stem(path: Path) -> str:
        return path.parent.name if path.name == "__init__.py" else path.stem

    # -- one module ------------------------------------------------------------
    def module(self, path: Path) -> _Module:
        if path in self._modules:
            return self._modules[path]
        mod = self._modules[path] = _Module()
        try:
            tree = ast.parse(self._texts().get(path, ""))
        except SyntaxError:
            return mod
        dotted = self._dotted(path)
        package = dotted if path.name == "__init__.py" else dotted[:-1]

        loaded = {n.id for n in ast.walk(tree)
                  if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        dunder_all: set[str] = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                mod.defined.add(node.name)
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    if isinstance(t, ast.Name):
                        mod.defined.add(t.id)
                        if t.id == "__all__" and isinstance(node.value, (ast.List, ast.Tuple)):
                            dunder_all |= {
                                e.value for e in node.value.elts
                                if isinstance(e, ast.Constant) and isinstance(e.value, str)}

        top_level = {id(n) for n in tree.body}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    src = self._resolve(a.name.split("."))
                    if src and src != path:
                        mod.deps.setdefault(src, set()).add(ALL)
                continue
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.level:
                if node.level - 1 > len(package):
                    continue
                base = package[:len(package) - (node.level - 1)]
            else:
                base = []
            target = base + (node.module.split(".") if node.module else [])
            for a in node.names:
                # ``from . import footprint_geom`` binds a SUBMODULE, not a name.
                sub = self._resolve([*target, a.name]) if a.name != ALL else None
                if sub is not None:
                    if sub != path:
                        mod.deps.setdefault(sub, set()).add(ALL)
                    continue
                src = self._resolve(target)
                if src is None or src == path:
                    continue
                mod.deps.setdefault(src, set()).add(a.name)
                if id(node) not in top_level:
                    continue
                bound = a.asname or a.name
                if a.name == ALL:
                    mod.reexports.append((src, ALL, ALL))
                elif bound not in loaded or bound in dunder_all:
                    mod.reexports.append((src, a.name, bound))
                    mod.defined.add(bound)
        return mod

    def _exported(self, path: Path, seen: frozenset[Path] = frozenset()) -> set[str]:
        """Names ``from <path> import *`` would bind (approximately)."""
        if path in seen:
            return set()
        m = self.module(path)
        out = set(m.defined)
        for src, _orig, bound in m.reexports:
            if bound == ALL:
                out |= self._exported(src, seen | {path})
        return {n for n in out if not n.startswith("__")}

    def _reexporters(self, source: Path) -> list[Path]:
        stem = self.stem(source)
        return [p for p, text in self._texts().items()
                if p != source and stem in text
                and any(src == source for src, _o, _b in self.module(p).reexports)]

    # -- the question ----------------------------------------------------------
    def facades_of(self, changed: Path) -> dict[Path, set[str]]:
        """``{façade path: names it exposes that the change can reach}``.

        Transitive: a façade of a façade (``authoring/__init__`` over
        ``pcb_writer`` over ``pcb/emit_*``) resolves, carrying only the names
        that actually chain through. Terminates because ``affected`` only grows
        and is bounded by the names that exist; an import cycle just stops
        adding names.
        """
        changed = Path(changed)
        affected: dict[Path, set[str]] = {changed: {ALL}}
        queue = [changed]
        while queue:
            source = queue.pop()
            for facade in self._reexporters(source):
                if facade == changed:
                    continue
                fm = self.module(facade)
                family = {src for src, _o, _b in fm.reexports}
                # Close over imports AMONG the family: a sibling that pulls an
                # affected name from an affected sibling is affected wholesale.
                reach = {m: set(affected[m]) for m in family if m in affected}
                grew = True
                while grew:
                    grew = False
                    for sib in family:
                        if ALL in reach.get(sib, ()):
                            continue
                        for dep, names in self.module(sib).deps.items():
                            hit = reach.get(dep)
                            if hit and (ALL in hit or ALL in names or names & hit):
                                reach[sib] = {ALL}
                                grew = True
                                break
                names: set[str] = set()
                for src, orig, bound in fm.reexports:
                    hit = reach.get(src)
                    if not hit:
                        continue
                    if bound == ALL:
                        exported = self._exported(src)
                        names |= exported if ALL in hit else (exported & hit)
                    elif ALL in hit or orig in hit:
                        names.add(bound)
                if names - affected.get(facade, set()):
                    affected.setdefault(facade, set()).update(names)
                    queue.append(facade)
        affected.pop(changed)
        return affected
