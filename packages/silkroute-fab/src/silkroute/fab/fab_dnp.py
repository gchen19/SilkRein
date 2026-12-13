"""SR-2607 — the pick-and-place file and the BOM must name the same parts.

``kicad-cli pcb export pos --exclude-dnp`` reads the FOOTPRINT's ``(attr …)``
flags; ``kicad-cli sch export bom --exclude-dnp`` reads the SYMBOL's. Nothing
in KiCad's CLI compares them, so a board that was not updated after a symbol
was marked DNP shipped a placement file that places parts its BOM leaves out
(solar_charger: J3, J4, J7, J8 — four placements with no part).

**The schematic is the single source of truth.** It is KiCad's own model
(*Update PCB from Schematic* copies the symbol flags onto the footprint, and
``--schematic-parity`` reports the difference as ``footprint_symbol_mismatch``),
and it is what every BOM in the bundle is exported from. So the bundle's
board-side assembly outputs (the pick-and-place file, the panel's, the
assembly drawing) are made from a STAGED copy of the board whose footprint
flags are set from the symbols:

* ``dnp`` and ``exclude_from_bom`` take the symbol's value — both
  directions, exactly as KiCad's update would; ``exclude_from_pos_files`` is
  only ever ADDED from the symbol (``footprint_attrs`` says why);
* a part the vendor BOM leaves out (DNP or excluded from the BOM) is also left
  out of the pick-and-place file, because a placement with no BOM line is a
  placement with no part (``pos_excluded_for_bom``).

The source board is never written. Every flag that had to be overridden is
named in a warning and in ``FabPackage.dnp_reconcile`` / the manifest: the
board is stale and should be brought to its schematic
(``sync_board_to_schematic``, SR-2612). What the staged copy still cannot make
agree — a footprint on the board with no symbol, so no BOM line — is named in
``pos_without_bom``. When the schematic cannot be read the pos file follows
the board, and that is a warning too (``checked: False``).
"""
from __future__ import annotations

import csv
import shutil
import tempfile
from pathlib import Path

from silkroute.core.cli import KiCadCli
from silkroute.layout.authoring.pcb import footprint_attrs as fa


def _schematic_flags(cli: KiCadCli, sch: Path, work: Path) -> dict | None:
    """``footprint_attrs.netlist_flags`` of the schematic's XML netlist, or
    ``None`` when kicad-cli cannot write it."""
    import xml.etree.ElementTree as ET

    if sch is None or not Path(sch).is_file():
        return None
    xml = work / "netlist.xml"
    res = cli._run("sch", "export", "netlist", "--format", "kicadxml",
                   "-o", str(xml), str(sch))
    if not res.ok or not xml.is_file():
        return None
    try:
        return fa.netlist_flags(ET.parse(xml).getroot())
    except ET.ParseError:
        return None


def _names(flags: dict, flag: str) -> list[str]:
    return sorted((r for r, f in flags.items() if f.get(flag)), key=fa._ref_key)


def reconcile(cli: KiCadCli, pcb: Path, sch: Path | None) -> tuple[Path, dict]:
    """``(board_for_assembly, record)``. ``board_for_assembly`` is ``pcb``
    itself when nothing had to change, else a staged copy (same file name, the
    project file beside it) in a temporary directory :func:`cleanup` removes.
    ``record`` is what ``FabPackage.dnp_reconcile`` carries — see the module
    docstring."""
    pcb = Path(pcb)
    text = pcb.read_bytes().decode("utf-8")
    board = fa.board_flags(text)
    rec: dict = {"source": "schematic", "checked": True, "staged": False,
                 "board": {f: _names(board, f) for f in fa.FLAGS}}
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_dnp_") as tmp:
        sym = _schematic_flags(cli, sch, Path(tmp))
    if sym is None:
        rec.update(source="board", checked=False, changed=[],
                   reason="the schematic's DNP / BOM flags could not be read "
                          "(kicad-cli sch export netlist failed)")
        return pcb, rec
    rec["schematic"] = {f: _names(sym, f) for f in fa.FLAGS}
    rec["bom_excludes"] = sorted(
        (r for r, f in sym.items() if f["dnp"] or f["exclude_from_bom"]),
        key=fa._ref_key)
    # A part only excluded from the BOM needs the pos flag as well (DNP
    # already keeps a part out of ``pos --exclude-dnp``).
    want = fa.wanted(board, sym)
    for ref, w in want.items():
        if sym[ref]["exclude_from_bom"] and not sym[ref]["dnp"]:
            w["exclude_from_pos_files"] = True
    rec["changed"] = fa.differences(board, sym)
    rec["pos_excluded_for_bom"] = sorted(
        (r for r, w in want.items() if w["exclude_from_pos_files"]
         and not sym[r]["exclude_from_pos_files"]
         and not board[r]["exclude_from_pos_files"]),
        key=fa._ref_key)
    new, _edits = fa.set_flags(text, want)
    after = fa.board_flags(new)
    rec["pos_without_bom"] = sorted(
        (r for r, f in after.items()
         if r not in sym and not f["dnp"] and not f["exclude_from_pos_files"]),
        key=fa._ref_key)
    if new is text:
        return pcb, rec
    stage = Path(tempfile.mkdtemp(prefix="kicad_mcp_fab_dnp_"))
    staged = stage / pcb.name
    staged.write_bytes(new.encode("utf-8"))
    for ext in (".kicad_pro", ".kicad_dru"):
        side = pcb.with_suffix(ext)
        if side.is_file():
            shutil.copy(side, staged.with_suffix(ext))
    rec["staged"] = True
    return staged, rec


def cleanup(board: Path, pcb: Path) -> None:
    """Remove the staging directory :func:`reconcile` made (no-op when it
    returned the source board)."""
    if Path(board) != Path(pcb):
        shutil.rmtree(Path(board).parent, ignore_errors=True)


def warnings(rec: dict) -> list[str]:
    """What the bundle's warnings must say about ``rec``."""
    out = []
    if not rec.get("checked"):
        out.append(f"pick-and-place vs BOM not reconciled: {rec.get('reason')} — "
                   "the pos file follows the board's footprint flags and may "
                   "place parts the BOM omits")
        return out
    by_attr: dict[str, list[str]] = {}
    for c in rec["changed"]:
        by_attr.setdefault(c["attr"], []).append(c["ref"])
    for attr, refs in by_attr.items():
        out.append(
            f"board and schematic disagree on `{attr}` for {', '.join(refs)} — "
            "the pick-and-place file follows the schematic (the BOM's source); "
            "the board file is stale: run sync_board_to_schematic")
    if rec["pos_excluded_for_bom"]:
        out.append("excluded from the pick-and-place file because the BOM "
                   f"excludes them: {', '.join(rec['pos_excluded_for_bom'])}")
    if rec["pos_without_bom"]:
        out.append("footprints with no schematic symbol are in the "
                   "pick-and-place file but in no BOM: "
                   f"{', '.join(rec['pos_without_bom'])}")
    return out


def pos_refs(pos_csv: Path) -> list[str]:
    """The references of a ``kicad-cli pcb export pos --format csv`` file."""
    with Path(pos_csv).open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    return [r[0] for r in rows[1:] if r]


def check_pos(rec: dict, pos_csv: Path) -> list[str]:
    """The rows of the WRITTEN pick-and-place file whose part the vendor BOMs
    leave out — must be empty; records them as ``rec["placed_not_in_bom"]``.
    This reads the file kicad-cli wrote, so it holds whatever the staging did."""
    if not rec.get("checked"):
        return []
    excluded = set(rec["bom_excludes"])
    bad = sorted({r for r in pos_refs(pos_csv) if r in excluded}, key=fa._ref_key)
    rec["placed_not_in_bom"] = bad
    return bad
