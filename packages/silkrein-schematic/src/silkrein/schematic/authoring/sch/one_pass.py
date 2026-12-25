"""A sheet whose every part is pinned is drawn once, with no lever search (#802).

``sch_at_mm`` on every part leaves the search nothing to place, yet a changed pose is a
changed spec, so :mod:`.sheet_reuse` missed and every lever combination was built again:
62 pipeline passes and 324 s on a 15-part MCU sheet, against one pass and 8 s here.

**What is drawn.** One pass of the same pipeline (``sheet_reuse.pinned_build``), under
the lever combo of the last FULL search of this sheet when only its poses have changed
since (the record's ``pins`` entry, kept only for a sheet that passes :func:`refusal`),
else under :data:`POSED`: the default levers with labels reading away from their pins, as
the engine draws any sheet posed with ``draw`` (``label_justify_guard.lever_on``). Without
it a left-facing pin's label runs back over the pin and the part's body.

**It is not always the sheet the search would ship.** The levers also decide wires,
labels and glyphs, which the pins do not fix. ``reuse_schematic="search"`` still runs the
search, and the combo it finds is the one later pose changes are drawn with.

**When it is not taken** (:func:`plan`): a part without ``sch_at_mm``; a sheet of a
hierarchy, which KiCad cannot check on its own; a declared motif, levers or a lever budget
the caller gave; no kicad-cli. **When it is taken back** (:func:`refusal`): the written
sheet's netlist, as KiCad reads it, is not the spec's, its ERC has an error, or the
scorer finds a LETHAL on it. The full search then runs as if nothing had been drawn.

A sheet over the search's size limit was one pass already. It is drawn exactly as before
and only the result's wording changes.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["Plan", "build", "erc_errors", "plan", "refusal", "unpinned"]

#: ``lever_selection.reason`` of a sheet drawn this way.
REASON = "all_parts_pinned"
#: the levers of a pinned sheet with no search to take them from (module docstring).
POSED = {"label_outward_justify": True}
_NAMED = 6


@dataclass(frozen=True)
class Plan:
    """``draw``: draw the sheet once under ``combo``. ``gated``: every part is pinned, and
    the search's size limit already makes the build one pass. ``note``: what the result says."""

    draw: bool = False
    gated: bool = False
    combo: dict = field(default_factory=dict)
    note: str = ""


def _names(refs: list[str]) -> str:
    more = len(refs) - _NAMED
    return ", ".join(refs[:_NAMED]) + (f" and {more} more" if more > 0 else "")


def unpinned(spec: dict) -> tuple[list[str], int]:
    """The parts (units, for a part listed per unit) without ``sch_at_mm``, and how many
    there are in all."""
    parts = [p for p in spec.get("parts") or () if isinstance(p, dict)]
    return [str(p.get("ref")) for p in parts if p.get("sch_at_mm") is None], len(parts)


def plan(spec: dict, budget_kw: dict, lever_kw: dict, *, standalone: bool,
         recorded: dict | None) -> Plan:
    """How this sheet is drawn. ``recorded``: the combo of its last full search, when
    nothing but poses changed since."""
    from ..sch_gd.declared_motif_steer import declares_motif
    from ..sch_gd.glue import CONTEXT_KWARGS
    from ..sch_gd.selection import (
        _AUTO_LEVER_MAX_PARTS,
        _AUTO_LEVER_MAX_PINS,
        auto_lever_gate_report,
    )
    from .sheet_reuse import cli_identity
    free, total = unpinned(spec)
    if len(free) == total:
        return Plan()                                    # nothing is pinned: nothing to say
    if free:
        return Plan(note=f"{len(free)} of {total} parts have no sch_at_mm ({_names(free)}), "
                         "so the whole sheet is laid out again")
    why_not = ""
    if any(k not in CONTEXT_KWARGS for k in lever_kw) or budget_kw:
        why_not = "the caller chose the levers or a lever budget"
    elif declares_motif(spec):
        why_not = "the spec declares a motif, which the search places"
    elif not (gate := auto_lever_gate_report(spec))[0]:
        if gate[1] not in ("size_gate", "pin_gate"):
            return Plan()
        limit = (f"{_AUTO_LEVER_MAX_PARTS} parts" if gate[1] == "size_gate"
                 else f"{_AUTO_LEVER_MAX_PINS} connected pins")
        return Plan(gated=True, note="every part has sch_at_mm, and a sheet over "
                                     f"{limit} is drawn in one pass with no search")
    elif not standalone:
        why_not = "KiCad cannot check one sheet of a hierarchy on its own"
    elif cli_identity() is None:
        why_not = "kicad-cli, which checks such a sheet, was not found"
    if why_not:
        return Plan(note=f"every part has sch_at_mm, but {why_not}")
    settings = ("the settings its last full search chose" if recorded is not None
                else "the settings of any posed sheet")
    return Plan(draw=True, combo=dict(POSED if recorded is None else recorded),
                note="every part has sch_at_mm, so there was nothing to place: the search "
                     f"was skipped and the sheet drawn in one pass under {settings}")


def build(spec: dict, combo: dict, lever_kw: dict):
    """The one pass (``sheet_reuse.pinned_build``), reported as no selection."""
    from silkrein.core import build_status

    from ..sch_gd.selection import _AUTO_LEVER_MAX_PARTS
    from .sheet_reuse import pinned_build
    build_status.enter("schematic_write")
    # ``POSED`` takes the repair ``ship_build`` would build a second time for at once. A
    # searched combo is rebuilt exactly as the search shipped it.
    levers = {**combo, "_ship_member_body_repair": True} if combo == POSED else combo
    return pinned_build(spec, levers, {
        "ran": False, "reason": REASON, "parts": len(spec["parts"]),
        "max_parts": _AUTO_LEVER_MAX_PARTS, "combo": dict(combo)}, lever_kw)


def erc_errors(sch_path: Path | str) -> list[str] | None:
    """The types of the errors ``kicad-cli sch erc`` reports on a copy of the sheet, sorted;
    ``None`` when it gave no report. A copy, so nothing is left beside the sheet."""
    from silkrein.core.cli import KiCadCli
    try:
        with tempfile.TemporaryDirectory(prefix="silkrein_one_pass_erc_") as td:
            sch = Path(td, "sheet.kicad_sch")
            sch.write_bytes(Path(sch_path).read_bytes())
            rows = [v for s in KiCadCli().erc(sch).report["sheets"] for v in s["violations"]]
    except Exception:  # no report, whatever the cause, is a sheet nobody checked
        return None
    return sorted({str(v.get("type")) for v in rows
                   if v.get("severity") == "error" and not v.get("excluded")})


def refusal(sch_path: Path | str, circuit) -> str:
    """Why the written sheet may not ship as drawn; ``""`` when it may."""
    from silkrein.core.authoring.netlist_partition import check_netlist_partition

    from .boundary_score import score_schematic
    netlist = check_netlist_partition(sch_path, [(n.name, n.nodes) for n in circuit.nets])
    if not netlist.get("checked"):
        return "KiCad gave no netlist of it"
    if netlist.get("merged") or netlist.get("split"):
        return "KiCad's netlist of it is not the spec's"
    errors = erc_errors(sch_path)
    if errors is None:
        return "KiCad gave no ERC report of it"
    if errors:
        return f"KiCad's ERC reports errors on it ({', '.join(errors)})"
    lethal = score_schematic(sch_path, spec=circuit).lethal
    if lethal:
        kinds = sorted({str(getattr(v.kind, "value", v.kind)) for v in lethal})
        return f"it draws a misleading connection ({', '.join(kinds)})"
    return ""
