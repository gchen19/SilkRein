"""Schematic → JSON via kicad-cli netlist export.

The KiCad XML netlist is the authoritative source for connectivity: it's what
ends up on the PCB and survives hierarchical sheets, buses, and global labels.
Parsing .kicad_sch files directly can miss cross-sheet nets.
"""
from __future__ import annotations

import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

from .cli import KiCadCli

#: The stem suffix ``autoroute`` gives a board it writes beside its input
#: (``default_routed_path``: ``<stem>.routed.kicad_pcb``).
ROUTED_STEM_SUFFIX = ".routed"


def schematic_candidates(path: Path | str) -> list[Path]:
    """Where the root schematic of a board / project path may be, best first.

    The same-stem ``.kicad_sch`` beside it, then — for a routed copy, whose
    project and rules ``autoroute`` ships but whose schematic it does not (#161)
    — the schematic of the board it was routed from: the same directory, the
    stem with each trailing ``.routed`` removed (``a.routed.kicad_pcb`` →
    ``a.kicad_sch``). Routing changes copper, never the netlist, so that
    schematic describes the routed board exactly.
    """
    p = Path(path)
    stem = p.stem
    out = [p.with_name(f"{stem}.kicad_sch")]
    while stem.endswith(ROUTED_STEM_SUFFIX) and len(stem) > len(ROUTED_STEM_SUFFIX):
        stem = stem[: -len(ROUTED_STEM_SUFFIX)]
        out.append(p.with_name(f"{stem}.kicad_sch"))
    return out


def origin_schematic(path: Path | str) -> Path | None:
    """The root schematic for a ``.kicad_pcb`` / ``.kicad_pro`` / ``.kicad_sch``
    path — the first of :func:`schematic_candidates` that exists — or ``None``."""
    return next((c for c in schematic_candidates(path) if c.is_file()), None)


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
        tried = [c.name for c in schematic_candidates(project)]
        also = f" (also tried {tried[1:]})" if len(tried) > 1 else ""
        raise FileNotFoundError(f"Root schematic not found: {root_sch}{also}")

    with tempfile.TemporaryDirectory() as td:
        netlist_path = Path(td) / "netlist.xml"
        res = cli.export_netlist(root_sch, netlist_path, fmt="kicadxml")
        if not res.ok or not netlist_path.exists():
            raise RuntimeError(
                f"netlist export failed (rc={res.returncode}): {res.stderr or res.stdout}"
            )
        return parse_kicad_netlist_xml(netlist_path, source=root_sch)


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
