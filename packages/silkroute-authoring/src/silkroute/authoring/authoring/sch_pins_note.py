"""``build_project``'s side of the schematic pins (#405, ``sch.sch_pins``).

* :func:`note_schematic_pins` — the result's ``schematic_pins`` on a
  hierarchy: every sheet's block merged, each row naming its sheet. (A single
  sheet's block is copied as the bridge wrote it.)
* :func:`pins_refusal` — a build with pins whose emitted netlist splits or
  merges a spec net that a pinned part sits on is ``pose_unroutable``: the
  pinned layout left a net that could not be wired or labelled without an open
  or a short. A broken net with no pinned part on it keeps its own code
  (``net_split`` / ``net_merged``): measured on afe4ch, pinning U2/U3/J1/J2 left
  #397's ``AIN2_F`` open, which no pin touches. The original
  refusal is the ``__cause__`` and its text is kept, so a caller matching on
  it still matches.
"""
from __future__ import annotations

from silkroute.core.sch_build_error import SchematicBuildError

#: the start of the two netlist-partition refusals (``emit_scans``)
_PARTITION_TEXT = "the emitted schematic's netlist (kicad-cli)"


def note_schematic_pins(result: dict, sub_sheets) -> None:
    """Merge the sub-sheets' ``schematic_pins`` onto ``result``; nothing is added
    when no sheet has a pin."""
    blocks = [(s.get("name"), s["schematic_pins"]) for s in sub_sheets or ()
              if s.get("schematic_pins")]
    if not blocks:
        return
    result["schematic_pins"] = {
        "asked": sum(b["asked"] for _n, b in blocks),
        "kept": sum(b["kept"] for _n, b in blocks),
        "parts": [{**row, "sheet": name} for name, b in blocks for row in b["parts"]],
        "frames": {name: b["frame"] for name, b in blocks},
    }


def _pinned(circuit) -> set[str]:
    return {p.ref for p in getattr(circuit, "parts", ())
            if getattr(p, "sch_at_mm", None) is not None
            or getattr(p, "sch_rotation_keyed", False)}


def pins_refusal(exc: Exception, circuit) -> Exception:
    """``exc`` as ``pose_unroutable`` when it is a netlist-partition refusal on a
    build with pins; otherwise ``exc`` unchanged."""
    pinned = _pinned(circuit)
    if not pinned:
        return exc
    code = getattr(exc, "code", None)
    if code not in ("net_split", "net_merged") and not (
            code is None and _PARTITION_TEXT in str(exc)):
        return exc
    nets = list(getattr(exc, "nets", ()) or ())
    on_nets = {str(r) for n in getattr(circuit, "nets", ()) if n.name in nets
               for r, _p in n.nodes}
    parts = sorted(pinned & on_nets) if nets else sorted(pinned)
    if nets and not parts:
        return exc            # no pinned part on the broken nets: the engine's own open
    err = SchematicBuildError(
        "pose_unroutable",
        f"{exc} — the spec pins {len(pinned)} part(s) with sch_at_mm / sch_rotation_deg",
        sheet=getattr(exc, "sheet", None), parts=parts, nets=nets,
        detail={"cause": code or "netlist_partition",
                **dict(getattr(exc, "detail", None) or {})},
        hint="move or turn the pinned parts on these nets, or drop their sch_* keys "
             "and let the engine place them")
    err.__cause__ = exc
    return err
