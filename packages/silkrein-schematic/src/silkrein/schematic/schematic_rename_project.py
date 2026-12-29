"""Every name carrier of a hierarchical project, and how they couple (SR-2603).

``rename_net`` has to find every item that names one net, and a net's name can
ride on several kinds of item in several files:

* a local ``label`` — joins every same-named local (and hierarchical) label on
  ITS sheet;
* a ``global_label`` — joins every same-named global label on EVERY sheet;
* a ``hierarchical_label`` in a sub-sheet — joins the ``(pin "NAME" …)`` of the
  same name on every ``(sheet …)`` symbol that draws that file, in the parent;
* a sheet pin — the parent-side half of that pair;
* a power symbol — its ``Value`` names a project-wide rail.

On ONE sheet these also join each other by name, without a wire between them: a
local or hierarchical label meets a global label or power symbol of its name
(#869, measured on KiCad 10.0.9). A local label of that name on a sheet with no
such global stays a net of its own.

This module only READS: it loads the sheets the root reaches (an orphan sheet in
the folder is invisible to kicad-cli and is left out), builds each sheet's
connectivity (``NetModel``) and lists the carriers with the byte span of their
name token. ``couple`` walks from a starting set of carriers to every carrier
that must change with them. kicad-cli's netlist remains the judge.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from .schematic_circuit_edit import _open, _read
from .schematic_edit_model import (
    NetModel,
    children,
    is_power,
    lib_id_of,
    on_interior,
    prop,
    xy_of,
)
from .schematic_splice import Doc, child_spans, name_token

LABEL_KINDS = ("label", "global_label", "hierarchical_label")


@dataclass(eq=False)
class Carrier:
    sheet: SheetFile
    kind: str               # label | global_label | hierarchical_label | sheet_pin | power
    name: str
    pt: tuple[float, float]
    net: object             # the sheet-local NetModel net id
    token: tuple[int, int] | None    # byte span of the name token (None: power)
    child: Path | None = None        # sheet_pin: the file its sheet symbol draws
    lib_id: str = ""                 # power: the glyph's library symbol
    inst: list | None = None         # power: the placed symbol (SR-2659)

    def describe(self) -> dict:
        out = {"sheet": self.sheet.path.name, "kind": self.kind, "name": self.name,
               "at": [round(self.pt[0], 4), round(self.pt[1], 4)]}
        if self.child is not None:
            out["sheet_symbol_draws"] = self.child.name
        if self.lib_id:
            out["lib_id"] = self.lib_id
        return out


@dataclass(eq=False)
class SheetFile:
    path: Path
    text: str
    doc: Doc
    model: NetModel
    names: list[str] = field(default_factory=list)   # instance name paths, "/" = root
    carriers: list[Carrier] = field(default_factory=list)


def _net_at(model: NetModel, pt) -> object:
    """A sheet pin is not in ``NetModel``: it joins a wire at an end or inside."""
    for _w, a, b in model.wires:
        if on_interior(pt, a, b):
            return model.net(a)
    return model.net(pt)


def _carriers(sf: SheetFile) -> list[Carrier]:
    doc, text, model = sf.doc, sf.text, sf.model
    out = []
    for tag in LABEL_KINDS:
        for lab in doc.sheet.items(tag):
            sp = doc.span_of(lab)
            pt = xy_of(lab)
            out.append(Carrier(sf, tag, str(lab[1]), pt, model.net(pt),
                               name_token(text, sp.start, sp.end)))
    for inst in doc.sheet.instances():
        lid = lib_id_of(inst) or ""
        if not is_power(inst) or lid.endswith("PWR_FLAG"):
            continue
        out.extend(Carrier(sf, "power", prop(inst, "Value") or "", pin.world,
                           model.net(pin.world), None, lib_id=lid, inst=inst)
                   for pin in doc.sheet.pins_of(inst))
    for blk in doc.sheet_blocks():
        sp = doc.span_of(blk)
        pins = children(blk, "pin")
        spans = [s for s in child_spans(text, sp.start, sp.end) if s.tag == "pin"]
        if len(pins) != len(spans):
            continue                    # Doc.parse already vetted the top level
        target = (sf.path.parent / (prop(blk, "Sheetfile") or "")).resolve()
        for pin, ps in zip(pins, spans, strict=True):
            pt = xy_of(pin)
            out.append(Carrier(sf, "sheet_pin", str(pin[1]), pt, _net_at(model, pt),
                               name_token(text, ps.start, ps.end), child=target))
    return out


@dataclass
class Project:
    root: Path
    sheets: dict[Path, SheetFile] = field(default_factory=dict)

    def all(self) -> list[Carrier]:
        return [c for sf in self.sheets.values() for c in sf.carriers]

    def on_net(self, sf: SheetFile, net) -> list[Carrier]:
        return [c for c in sf.carriers if c.net == net]

    def sheet_named(self, inst_name: str) -> SheetFile | None:
        for sf in self.sheets.values():
            if inst_name in sf.names:
                return sf
        return None


def load_project(root: Path) -> Project:
    """The sheets ``root`` reaches, each parsed once, with every instance name."""
    root = Path(root).resolve()
    proj = Project(root=root)

    def visit(path: Path, name: str, chain: tuple) -> None:
        if path in chain or not path.is_file():
            return
        sf = proj.sheets.get(path)
        if sf is None:
            text = _read(path)
            doc = _open(text)
            sf = SheetFile(path, text, doc, NetModel(doc.sheet))
            proj.sheets[path] = sf
        sf.names.append(name)
        for blk in sf.doc.sheet_blocks():
            file = prop(blk, "Sheetfile") or ""
            if file:
                visit((path.parent / file).resolve(),
                      name + (prop(blk, "Sheetname") or "") + "/", (*chain, path))

    visit(root, "/", ())
    for sf in proj.sheets.values():
        sf.carriers = _carriers(sf)
    return proj


def same_sheet(c: Carrier, name: str) -> list[Carrier]:
    """What KiCad joins to a label or power symbol ``name`` on the sheet of ``c`` without a
    wire: every label and power symbol of that name there. A sheet pin joins by wire only."""
    return [o for o in c.sheet.carriers if o.kind != "sheet_pin" and o.name == name]


def couple(proj: Project, start: list[Carrier], text: str) -> list[Carrier]:
    """Every carrier named ``text`` that must be renamed together with ``start``.

    Walks (sheet, local net) nodes: on each, every carrier named ``text`` is
    taken, and each one pulls in what KiCad joins to it by NAME — a global label
    every same-named global label, a hierarchical label the same-named pin on
    every sheet symbol drawing its file, a sheet pin the child's hierarchical
    labels, and any label or power symbol those of its own sheet
    (:func:`same_sheet`)."""
    seen_nodes: set = set()
    taken: dict[int, Carrier] = {}
    todo = deque((c.sheet, c.net) for c in start)
    while todo:
        sf, net = todo.popleft()
        if (id(sf), net) in seen_nodes:
            continue
        seen_nodes.add((id(sf), net))
        for c in proj.on_net(sf, net):
            if c.name != text or id(c) in taken:
                continue
            taken[id(c)] = c
            if c.kind != "sheet_pin":
                todo.extend((o.sheet, o.net) for o in same_sheet(c, text))
            if c.kind in ("global_label", "power"):
                todo.extend((o.sheet, o.net) for o in proj.all()
                            if o.kind in ("global_label", "power") and o.name == text)
            elif c.kind == "hierarchical_label":
                todo.extend((o.sheet, o.net) for o in proj.all()
                            if o.kind == "sheet_pin" and o.child == sf.path and o.name == text)
            elif c.kind == "sheet_pin" and c.child in proj.sheets:
                kid = proj.sheets[c.child]
                todo.extend((kid, o.net) for o in kid.carriers
                            if o.kind == "hierarchical_label" and o.name == text)
    return list(taken.values())


def root_of_path(p: Path) -> Path:
    """The project's root sheet for a ``.kicad_pro`` or any of its sheets."""
    from .schematic_edit_verify import _root_of
    p = Path(p)
    if p.suffix == ".kicad_pro":
        return p.with_suffix(".kicad_sch")
    return _root_of(p)


__all__ = ["LABEL_KINDS", "Carrier", "Project", "SheetFile", "couple",
           "load_project", "root_of_path", "same_sheet"]
