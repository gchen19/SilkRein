#!/usr/bin/env python3
"""Where product code lives: one answer for every gate (SR-3087, epic SR-3084).

Until SR-3084 every product module was under ``kicad_mcp/kicad_mcp/``, and every
gate that reads source (the size, lint and layer ratchets, the affected-test
selector, the facade check, the source-scanning tests) said so in its own
constant. The split moves code into ``packages/silkrein-<name>/src/silkrein/
<name>/``, imported as ``silkrein.<name>``. A gate that kept its constant would
stop reading a moved file and still pass, so each one asks this module instead.

A *root* is an importable directory and the dotted name it is imported as:

* ``kicad_mcp/kicad_mcp``                   -> ``kicad_mcp``
* ``packages/silkrein-core/src/silkrein/core`` -> ``silkrein.core``
* ``packages/silkrein/src/silkrein/server``    -> ``silkrein.server``

``silkrein`` itself is a namespace package spread over the ``src`` dirs, so it
has no file of its own. Each package root belongs to one package of the layer
table: ``silkrein.<name>`` belongs to ``<name>``.

**A moved file keeps its path below the root.** ``kicad_mcp/kicad_mcp/
authoring/board_spec_validate.py`` moves to ``…/silkrein/core/authoring/
board_spec_validate.py``, so its relative imports still resolve and
``kicad_mcp.authoring.board_spec_validate`` can stay as an alias of it. That is
what :func:`merged` relies on: one view of the tree, keyed by the path below a
root, where a moved file stands in for the alias left at its old path, so a
source scan keyed on legacy paths keeps its keys and reads the real code.

Stdlib only, nothing imported or executed. Run it to list the roots.
"""
from __future__ import annotations

import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LEGACY_REL = "kicad_mcp/kicad_mcp"
LEGACY_NAME = "kicad_mcp"
PACKAGES_REL = "packages"
NAMESPACE = "silkrein"
#: Every namespace a tree may use. The ratchets measure the merge base too, and one
#: from before the rename has its code under the old name: a gate that skipped it
#: would read an empty base and call every moved file new.
NAMESPACES = (NAMESPACE, "silkroute")  # legacy-name


@dataclass(frozen=True)
class Root:
    """One importable product directory."""

    path: Path          # absolute
    name: str           # dotted import name of ``path``
    package: str | None  # the layer-table package it belongs to; None = by rules


def roots(repo: Path | str | None = None) -> list[Root]:
    """Every product root of the tree at ``repo``: the legacy package first."""
    repo = Path(repo) if repo is not None else REPO_ROOT
    out = [Root((repo / LEGACY_REL).resolve(), LEGACY_NAME, None)]
    pkgs = repo / PACKAGES_REL
    if pkgs.is_dir():
        for src in sorted(p for ns in NAMESPACES for p in pkgs.glob(f"*/src/{ns}")):
            for sub in sorted(p for p in src.iterdir() if p.is_dir()
                              and (p / "__init__.py").is_file()):
                out.append(Root(sub.resolve(), f"{src.name}.{sub.name}", sub.name))
    return out


def package_roots(repo: Path | str | None = None) -> list[Root]:
    """The ``silkrein.*`` roots only."""
    return [r for r in roots(repo) if r.package is not None]


def _skip(path: Path, root: Path) -> bool:
    parts = path.relative_to(root).parts
    return "__pycache__" in parts or "tests" in parts


def iter_py(repo: Path | str | None = None) -> Iterator[tuple[Root, Path]]:
    """``(root, file)`` for every product ``.py`` file, sorted within a root."""
    for r in roots(repo):
        if not r.path.is_dir():
            continue
        for p in sorted(r.path.rglob("*.py")):
            if not _skip(p, r.path):
                yield r, p


# The first line of the alias a move leaves at a legacy path, naming the
# module that now holds the code: ``# silkrein: alias of silkrein.core.sexpr``.
ALIAS_MARKER = "# silkrein: alias of "


def alias_target(path: Path) -> str | None:
    """The module a legacy alias file stands for, or None for a real module."""
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            head = fh.read(4096)
    except OSError:
        return None
    for line in head.splitlines():
        if line.startswith(ALIAS_MARKER):
            return line[len(ALIAS_MARKER):].strip() or None
    return None


def merged(repo: Path | str | None = None, sub: str = "", *,
           pattern: str = "*.py", recursive: bool = True) -> dict[str, Path]:
    """``{key: file}`` over every root, for a source scan.

    ``sub`` is a directory below a root (``"authoring/sch_gd"``; ``""`` = the
    whole tree); keys are paths relative to it. A legacy **alias** (a file
    whose code moved; see :data:`ALIAS_MARKER`) is left out: scanning it
    instead of the code would let a check pass on a file with nothing in it.
    The moved file takes its key, since it kept its path below its root, so a
    ledger keyed on legacy paths keeps its keys. A package file whose path a
    real legacy file still holds (a package's own ``__init__.py``, a directory
    ``__init__`` both trees need) is keyed ``silkrein.<pkg>/<path>`` instead.
    ``__pycache__`` is skipped and nothing else, so it reads what ``rglob``
    read before SR-3087.
    """
    out: dict[str, Path] = {}
    for r in roots(repo):                                  # legacy first
        base = r.path / sub if sub else r.path
        if not base.is_dir():
            continue
        walk = base.rglob(pattern) if recursive else base.glob(pattern)
        for p in sorted(walk):
            if not p.is_file() or "__pycache__" in p.relative_to(base).parts:
                continue
            rel = p.relative_to(base).as_posix()
            if r.package is None:
                if p.suffix != ".py" or alias_target(p) is None:
                    out[rel] = p
            else:
                out[rel if rel not in out else f"{r.name}/{rel}"] = p
    return dict(sorted(out.items()))


def module_name(root: Root, path: Path) -> str:
    """Dotted module name of ``path`` under ``root``."""
    parts = list(Path(path).resolve().relative_to(root.path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join([root.name, *parts])


def key(root: Root, path: Path) -> str:
    """A stable, readable key for a file: path relative to its root, with the
    root's name in front for a package root (``silkrein.core/sexpr.py``) and
    bare for the legacy package (``sexpr.py``), so ledgers keyed on legacy
    paths keep their keys."""
    rel = Path(path).resolve().relative_to(root.path).as_posix()
    return rel if root.package is None else f"{root.name}/{rel}"


def repo_rel(path: Path, repo: Path | str | None = None) -> str:
    repo = Path(repo) if repo is not None else REPO_ROOT
    return Path(path).resolve().relative_to(Path(repo).resolve()).as_posix()


def root_of_repo_path(rel: str, repo: Path | str | None = None) -> Root | None:
    """The root a repo-relative path lies in, or None (tests, docs, scripts)."""
    repo = Path(repo) if repo is not None else REPO_ROOT
    p = (repo / rel).resolve()
    for r in roots(repo):
        try:
            sub = p.relative_to(r.path)
        except ValueError:
            continue
        if "tests" in sub.parts:
            return None
        return r
    return None


def root_of_name(rel: str) -> tuple[str, str] | None:
    """``(root import name, path within it)`` for a repo-relative product
    ``.py`` path, from the string alone (it need not exist: a path at a git ref,
    or a deleted file), or None for anything that is not product code — tests,
    scripts, docs, the ``silkrein`` namespace dir itself.

    ``kicad_mcp/kicad_mcp/sexpr.py``                    -> ("kicad_mcp", "sexpr.py")
    ``packages/silkrein-core/src/silkrein/core/x.py`` -> ("silkrein.core", "x.py")
    """
    parts = rel.replace("\\", "/").split("/")
    if not rel.endswith(".py") or "tests" in parts or "__pycache__" in parts:
        return None
    legacy = LEGACY_REL.split("/")
    if parts[:len(legacy)] == legacy and len(parts) > len(legacy):
        return LEGACY_NAME, "/".join(parts[len(legacy):])
    # packages/<dist>/src/silkrein/<sub>/<file…>
    if (len(parts) >= 6 and parts[0] == PACKAGES_REL and parts[2] == "src"
            and parts[3] in NAMESPACES):
        return f"{parts[3]}.{parts[4]}", "/".join(parts[5:])
    return None


def legacy_path(rel: str) -> str:
    """The ``kicad_mcp/kicad_mcp/…`` path a repo-relative file had, or will have
    as an alias, before it moved into a package — or ``rel`` unchanged.

    A moved file keeps its path below its root, so a hand-kept list of legacy
    paths (a selector core, a guard's "this PR touches the board" prefixes)
    still matches it after the move once the changed path goes through here.
    Unlike :func:`root_of_name` it maps any file, data included:
    ``packages/silkrein-authoring/src/silkrein/authoring/authoring/recipes/x.json``
    -> ``kicad_mcp/kicad_mcp/authoring/recipes/x.json``.
    """
    parts = rel.replace("\\", "/").split("/")
    if (len(parts) >= 6 and parts[0] == PACKAGES_REL and parts[2] == "src"
            and parts[3] in NAMESPACES):
        return "/".join([LEGACY_REL, *parts[5:]])
    return rel


def is_product_path(rel: str) -> bool:
    """True for a repo-relative path of product code, in any root."""
    return root_of_name(rel) is not None


# git pathspecs covering every place product code can be (for ``git diff`` /
# ``ls-files`` / ``ls-tree``); filter the result with ``is_product_path``.
PATHSPECS = (LEGACY_REL, PACKAGES_REL)


def lint_targets(repo: Path | str | None = None) -> list[str]:
    """Repo-relative dirs a linter or type checker must read: the legacy package
    and every ``packages/*/src``."""
    repo = Path(repo) if repo is not None else REPO_ROOT
    out = [LEGACY_REL]
    pkgs = repo / PACKAGES_REL
    if pkgs.is_dir():
        out += [p.relative_to(repo).as_posix()
                for p in sorted(pkgs.glob("*/src")) if p.is_dir()]
    return out


def main(argv: list[str]) -> int:
    for r in roots():
        n = sum(1 for rr, _ in iter_py() if rr == r)
        print(f"{r.name:<22} {n:>5} files  {repo_rel(r.path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
