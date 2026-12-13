"""Where a sheet sits in its project — for the circuit-edit tools (SR-2583).

A symbol added to a ``.kicad_sch`` is only annotated when its
``(instances (project NAME (path "/root-uuid/sheet-uuid…" (reference …))))``
names the sheet's real place in the hierarchy; KiCad shows ``R?`` otherwise.
This module reads the project's sheets (the file's directory, one level deep —
the same set ``schematic_edit_verify`` copies for kicad-cli) and answers:

* which instance path(s) a sheet file is drawn at — one for an ordinary
  sheet, several for a reused one, which ``add_part`` refuses by name;
* which references exist anywhere in the project, and on which file;
* where a symbol the sheet does not embed yet can be copied from.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from silkroute.core import sexpr

from .schematic_edit_model import Sheet, child, children, is_power, prop
from .schematic_edit_verify import _root_of


class HierarchyError(ValueError):
    """The project around the sheet cannot support the requested edit."""


@dataclass
class Hierarchy:
    project: str
    root: Path
    paths: list[str] = field(default_factory=list)            # instance paths of the sheet
    instance_names: list[str] = field(default_factory=list)   # "/Sheetname/…" per path
    refs: dict[str, str] = field(default_factory=dict)        # part ref -> file name
    all_refs: set[str] = field(default_factory=set)           # parts AND power glyphs
    orphan: bool = False       # a project root exists and does not draw this sheet


def _sheet_files(d: Path) -> list[Path]:
    return sorted({*d.glob("*.kicad_sch"), *d.glob("*/*.kicad_sch")})


def _blocks(tree: list) -> list[tuple[str, str, str]]:
    """``(uuid, Sheetname, Sheetfile)`` of every sheet symbol drawn on a sheet."""
    out = []
    for b in children(tree, "sheet"):
        u = child(b, "uuid")
        out.append((str(u[1]) if u is not None else "", prop(b, "Sheetname") or "",
                    prop(b, "Sheetfile") or ""))
    return out


def sheet_symbol_named(tree: list, name: str) -> str | None:
    """The ``Sheetfile`` of the sheet symbol called ``name`` on this sheet, if any."""
    for _u, sheetname, sheetfile in _blocks(tree):
        if sheetname == name:
            return sheetfile or "(no Sheetfile)"
    return None


def hierarchy_of(sch: Path) -> Hierarchy:
    sch = Path(sch).resolve()
    root = _root_of(sch).resolve()
    trees = {f.resolve(): sexpr.load(f) for f in _sheet_files(sch.parent)}
    trees.setdefault(sch, sexpr.load(sch))

    def uuid_of(f: Path) -> str:
        u = child(trees[f], "uuid")
        return str(u[1]) if u is not None else ""

    def paths_of(f: Path, seen: tuple = ()) -> list[tuple[str, str]]:
        if f == root:
            return [("/" + uuid_of(root), "/")]
        out = []
        for parent, tree in trees.items():
            if parent in seen:
                continue
            for u, name, file in _blocks(tree):
                if file and (parent.parent / file).resolve() == f:
                    out += [(pp + "/" + u, pn + name + "/")
                            for pp, pn in paths_of(parent, (*seen, f))]
        return out

    found = paths_of(sch)
    if found:
        h = Hierarchy(project=root.stem, root=root, paths=[p for p, _n in found],
                      instance_names=[n for _p, n in found])
    else:
        # Not reachable from the project root: a standalone sheet is its own root.
        h = Hierarchy(project=sch.stem, root=sch, paths=["/" + uuid_of(sch)],
                      instance_names=["/"], orphan=root != sch)
        if h.orphan:
            h.project, h.root = root.stem, root
    for f, tree in trees.items():
        for s in Sheet.from_tree(tree).instances():
            ref = prop(s, "Reference") or ""
            h.all_refs.add(ref)
            if not is_power(s):
                h.refs.setdefault(ref, f.name)
    return h


def next_ref(refs: dict[str, str], lib_top: list | None) -> str:
    """The next free ``<prefix><n>`` in the project, prefix from the symbol."""
    prefix = (prop(lib_top, "Reference") if lib_top is not None else None) or "X"
    pat = re.compile(re.escape(prefix) + r"(\d+)$")
    used = [int(m.group(1)) for r in refs if (m := pat.match(r))]
    return f"{prefix}{max(used, default=0) + 1}"


def resolve_lib_block(sch: Path, lib_id: str) -> list:
    """The ``(symbol "Lib:Name" …)`` tree for ``lib_id``: another sheet of this
    project first (project-local libraries live there), then the KiCad stock
    libraries, flattened if it ``(extends …)`` a parent."""
    sch = Path(sch)
    for f in _sheet_files(sch.parent):
        if f.resolve() == sch.resolve():
            continue
        top = Sheet.from_tree(sexpr.load(f)).lib.get(lib_id)
        if top is not None:
            return top
    from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog
    try:
        cat = SymbolCatalog()
        cat.ensure(lib_id)
        return sexpr.loads(cat.block(lib_id))
    except Exception as e:   # SymbolNotFound / ValueError / a parse error
        msg = (f"cannot resolve symbol {lib_id!r}: it is not embedded in any sheet of "
               f"this project and the KiCad stock libraries do not have it ({e})")
        raise HierarchyError(msg) from e


__all__ = ["Hierarchy", "HierarchyError", "hierarchy_of", "next_ref",
           "resolve_lib_block", "sheet_symbol_named"]
