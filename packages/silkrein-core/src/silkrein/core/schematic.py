"""Schematic → JSON via kicad-cli netlist export.

The KiCad XML netlist is the authoritative source for connectivity: it's what
ends up on the PCB and survives hierarchical sheets, buses, and global labels.
Parsing .kicad_sch files directly can miss cross-sheet nets.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from .authoring.sch.support_pins import FIELD, read_roles
from .cli import KiCadCli
from .kicad_files import SCHEMATIC, check_file

#: The stem suffix ``autoroute`` gives a board it writes beside its input
#: (``default_routed_path``: ``<stem>.routed.kicad_pcb``).
ROUTED_STEM_SUFFIX = ".routed"

#: The sidecar naming a board's schematic when the board's name cannot (#194):
#: ``<board-stem>.kicad_mcp.origin.json`` = ``{"schematic": "<path>"}``, the path
#: relative to the sidecar's directory (or absolute). ``autoroute`` writes it for
#: a route given an ``out_pcb`` its stem rule cannot follow back.
ORIGIN_RECORD_SUFFIX = ".kicad_mcp.origin.json"

_SUB_SHEET_RE = re.compile(r"\(sheet\s")


def origin_record_path(path: Path | str) -> Path:
    """Where the origin record of a board / project path lives (it may not exist)."""
    p = Path(path)
    return p.with_name(f"{p.stem}{ORIGIN_RECORD_SUFFIX}")


def _recorded_schematic(path: Path) -> Path | None:
    """The schematic ``path``'s origin record names, or ``None`` (no record, or
    one that does not parse)."""
    rec = origin_record_path(path)
    try:
        named = json.loads(rec.read_text())["schematic"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(named, str) or not named:
        return None
    sch = Path(named)
    return sch if sch.is_absolute() else Path(os.path.normpath(rec.parent / sch))


def schematic_candidates(path: Path | str) -> list[Path]:
    """Where the root schematic of a board / project path may be, best first.

    The same-stem ``.kicad_sch`` beside it, then — for a routed copy, whose
    project and rules ``autoroute`` ships but whose schematic it does not (#161)
    — the schematic of the board it was routed from: the same directory, the
    stem with each trailing ``.routed`` removed (``a.routed.kicad_pcb`` →
    ``a.kicad_sch``). Routing changes copper, never the netlist, so that
    schematic describes the routed board exactly.

    After each stem's own sheet comes the schematic its origin record names
    (:data:`ORIGIN_RECORD_SUFFIX`, #194), when there is one: a board routed to a
    custom ``out_pcb`` (another stem, another directory) is found that way.
    """
    p = Path(path)
    stem = p.stem
    out: list[Path] = []
    while True:
        here = p.with_name(f"{stem}.kicad_sch")
        out.append(here)
        recorded = _recorded_schematic(here)
        if recorded is not None and recorded not in out:
            out.append(recorded)
        if not (stem.endswith(ROUTED_STEM_SUFFIX) and len(stem) > len(ROUTED_STEM_SUFFIX)):
            return out
        stem = stem[: -len(ROUTED_STEM_SUFFIX)]


def origin_schematic(path: Path | str) -> Path | None:
    """The root schematic for a ``.kicad_pcb`` / ``.kicad_pro`` / ``.kicad_sch``
    path — the first of :func:`schematic_candidates` that exists — or ``None``."""
    return next((c for c in schematic_candidates(path) if c.is_file()), None)


def schematic_not_found(path: Path | str) -> str:
    """The message a tool raises when :func:`origin_schematic` finds nothing:
    what it tried, and how to point the board at its schematic (#194)."""
    p = Path(path)
    tried = " or ".join(c.name for c in schematic_candidates(p))
    return (f"no schematic for {p.name}: looked for {tried} beside it. Put the "
            f"schematic there as {p.stem}.kicad_sch, or name it in "
            f'{origin_record_path(p).name} as {{"schematic": "<path>"}} (autoroute '
            "writes that file itself for a route given a custom out_pcb)")


def record_origin_schematic(board: Path | str, source: Path | str) -> Path | None:
    """Make ``board`` find the schematic ``source`` resolves to (#194).

    ``source`` is the board the route read (or a ``.kicad_sch``). When
    :func:`origin_schematic` on ``board`` already finds that schematic — the
    default ``<stem>.routed.kicad_pcb`` beside its input — nothing is written and
    ``None`` comes back. Otherwise writes ``board``'s origin record, naming the
    schematic relative to the board's directory, and returns the record's path.
    ``source`` with no schematic writes nothing.
    """
    board, source = Path(board), Path(source)
    sch = source if source.suffix == ".kicad_sch" else origin_schematic(source)
    if sch is None or not sch.is_file():
        return None
    found = origin_schematic(board)
    if found is not None and found.resolve() == sch.resolve():
        return None
    rec = origin_record_path(board)
    rel = os.path.relpath(sch.resolve(), board.resolve().parent)
    rec.write_text(json.dumps({"schematic": Path(rel).as_posix(),
                               "recorded_from": source.name}, indent=2) + "\n")
    return rec


@contextmanager
def parity_schematic(pcb: Path | str) -> Iterator[str | None]:
    """Make ``kicad-cli pcb drc --schematic-parity`` see ``pcb``'s schematic.

    kicad-cli reads only ``<pcb-stem>.kicad_sch``; given a routed board without
    one it prints "Failed to fetch schematic netlist" and checks no parity at
    all, rc 0. When :func:`origin_schematic` finds the schematic elsewhere, a
    copy of the root sheet is staged as ``<pcb-stem>.kicad_sch`` for the run and
    removed afterwards. Yields ``None`` when parity can run (or nothing was
    found, which is kicad-cli's own case), else the reason it cannot: a root
    sheet with sub-sheets in another directory, whose relative sheet paths a
    copy would break.
    """
    pcb = Path(pcb)
    target = pcb.with_suffix(".kicad_sch")
    sch = None if target.exists() else origin_schematic(pcb)
    if sch is None:
        yield None
        return
    text = sch.read_text()
    if sch.resolve().parent != pcb.resolve().parent and _SUB_SHEET_RE.search(text):
        yield (f"{pcb.name}'s schematic {sch.name} is in another directory and has "
               "sub-sheets, so kicad-cli cannot be shown it; DRC ran without parity")
        return
    try:
        target.write_text(text)
    except OSError as exc:
        yield f"could not stage {sch.name} as {target.name} for parity ({exc}); DRC ran without it"
        return
    try:
        yield None
    finally:
        target.unlink(missing_ok=True)


def describe_project(
    project_path: Path | str,
    cli: Optional[KiCadCli] = None,
) -> dict:
    """Produce a JSON-friendly description of the schematic: sheets, components, nets."""
    cli = cli or KiCadCli()
    project = Path(project_path)

    if project.suffix == ".kicad_pro":
        # #161: a routed board's project (``<stem>.routed.kicad_pro``) has no
        # schematic of its own name; its schematic is the one it was routed from.
        root_sch = origin_schematic(project) or project.with_suffix(".kicad_sch")
    elif project.suffix == ".kicad_sch":
        root_sch = project
    else:
        raise ValueError(
            f"Expected .kicad_pro or .kicad_sch path, got {project.suffix}"
        )
    if not root_sch.exists():
        raise FileNotFoundError(
            f"Root schematic not found: {root_sch} — {schematic_not_found(project)}")
    check_file(root_sch, SCHEMATIC)     # #844: kicad-cli says only "Failed to load schematic"

    with tempfile.TemporaryDirectory() as td:
        netlist_path = Path(td) / "netlist.xml"
        res = cli.export_netlist(root_sch, netlist_path, fmt="kicadxml")
        if not res.ok or not netlist_path.exists():
            raise RuntimeError(
                f"netlist export failed (rc={res.returncode}): {res.stderr or res.stdout}"
            )
        described = parse_kicad_netlist_xml(netlist_path, source=root_sch)
    # #702: what the spec declared about its nets, which no schematic carries.
    from silkrein.core.authoring.net_constraints import project_net_constraints
    if declared := project_net_constraints(root_sch):
        described["net_constraints"] = declared
    return described


def parse_kicad_netlist_xml(xml_path: Path | str, source: Path | str | None = None) -> dict:
    tree = ET.parse(str(xml_path))
    root = tree.getroot()

    design = root.find("design")
    sheets: list[dict] = []
    if design is not None:
        for sheet in design.findall("sheet"):
            title_block = sheet.find("title_block")
            sheets.append({
                "number": sheet.get("number"),
                "name": sheet.get("name"),
                "tstamps": sheet.get("tstamps"),
                "title": _text(title_block.find("title")) if title_block is not None else None,
            })

    pin_roles = {
        f"{part.get('lib')}:{part.get('part')}": read_roles(_text(f))
        for part in root.findall(".//libparts/libpart")
        for f in part.findall("fields/field") if f.get("name") == FIELD}
    components: list[dict] = []
    for comp in root.findall(".//components/comp"):
        sheetpath = comp.find("sheetpath")
        libsource = comp.find("libsource")
        components.append({
            "ref": comp.get("ref"),
            "value": _text(comp.find("value")),
            "footprint": _text(comp.find("footprint")),
            "datasheet": _text(comp.find("datasheet")),
            "description": _text(comp.find("description")),
            # Library-qualified symbol id ("Device:R") when the netlist carries
            # it — lets analysis classify parts by SYMBOL instead of guessing
            # from the refdes prefix. Additive; None on older exports.
            "lib_id": (f"{libsource.get('lib')}:{libsource.get('part')}"
                       if libsource is not None and libsource.get("part")
                       else None),
            "sheet": sheetpath.get("names") if sheetpath is not None else None,
            "properties": {
                p.get("name"): p.get("value") for p in comp.findall("property")
            },
        })
        units = {u.get("name"): [p.get("num") for p in u.findall("pins/pin")]
                 for u in comp.findall("units/unit")}
        if len(units) > 1:              # #876: which pins of a dual op-amp belong together
            components[-1]["units"] = units
        if roles := pin_roles.get(components[-1]["lib_id"]):        # #743
            components[-1]["pin_roles"] = roles

    nets: list[dict] = []
    for net in root.findall(".//nets/net"):
        nodes = [
            {
                "ref": n.get("ref"),
                "pin": n.get("pin"),
                "pinfunction": n.get("pinfunction"),
                "pintype": n.get("pintype"),
            }
            for n in net.findall("node")
        ]
        nets.append({
            "code": net.get("code"),
            "name": net.get("name"),
            "nodes": nodes,
        })

    return {
        "source": str(source) if source else None,
        "sheets": sheets,
        "components": components,
        "nets": nets,
        "summary": {
            "sheets": len(sheets),
            "components": len(components),
            "nets": len(nets),
            "pins": sum(len(n["nodes"]) for n in nets),
        },
    }


def _text(el) -> str | None:
    return el.text if el is not None else None
