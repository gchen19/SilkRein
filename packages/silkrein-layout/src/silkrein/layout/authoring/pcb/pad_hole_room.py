"""#904 — the holes a via of ``build_pcb`` keeps its room from, before the board file exists.

The pads are read from the footprint text the emitter writes for each part, so a slot, a
back-side part, a pad of a repeated number and a peg with no number are where the board will
have them. The distances are those a build of this ``BoardSpec`` writes beside the board
(:mod:`silkrein.core.authoring.pad_holes`).
"""
from __future__ import annotations

from silkrein.core import sexpr
from silkrein.core.authoring.pad_holes import (
    DrilledPad,
    read_drilled_pads,
    spec_hole_floors,
    via_misfit,
)
from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG

from .board_features import _emit_mounting_hole
from .sexpr_emit import _emit_footprint


def _has_a_hole(entry: dict | None) -> bool:
    if not entry:
        return False
    return ("(drill" in (entry.get("library_source_text") or "")
            or any(m.get("drill_mm") for m in (entry.get("pad_meta") or {}).values()))


def circuit_drilled_pads(circuit, mounting_holes=None) -> list[DrilledPad]:
    """Every pad with a hole of the placed ``circuit``, and the board's mounting holes."""
    nets: dict[str, dict[str, tuple[int, str]]] = {}
    for i, net in enumerate(circuit.nets, 1):
        for ref, num in net.nodes:
            nets.setdefault(ref, {})[str(num)] = (i, net.name)
    blocks = [(p.ref, _emit_footprint(p, nets.get(p.ref, {}))) for p in circuit.parts
              if _has_a_hole(FOOTPRINT_CATALOG.get(p.footprint))]
    blocks += [(mh.ref or f"MH{i}", _emit_mounting_hole(mh.ref or f"MH{i}", mh))
               for i, mh in enumerate(mounting_holes or (), 1)]
    return [pad for ref, text in blocks
            for pad in read_drilled_pads(sexpr.loads(f"(kicad_pcb\n{text}\n)"), ref)]


class HoleRoomLedger:
    """Judges the vias one placer wants and remembers the sites it lost to a hole."""

    def __init__(self, circuit, board, *, net: str, size_mm: float, drill_mm: float,
                 mounting_holes=None) -> None:
        self.pads = circuit_drilled_pads(circuit, mounting_holes)
        self.floors = spec_hole_floors(board)
        self.net, self.size, self.drill = net, size_mm, drill_mm
        self.refused: list[dict] = []

    def misfit(self, x: float, y: float) -> dict | None:
        """The binding rule at the point the board file will hold (0.1 um)."""
        return via_misfit(self.pads, self.floors, self.net, (round(x, 4), round(y, 4)),
                          self.size, self.drill)

    def takes(self, x: float, y: float, **where) -> bool:
        """Whether a via at ``(x, y)`` has room; a refusal is kept with ``where``."""
        bad = self.misfit(x, y)
        if bad is not None:
            self.refused.append({**where, "at_mm": [round(x, 4), round(y, 4)], **bad})
        return bad is None

    def report(self, out: dict) -> None:
        """``out["refused_for_hole_room"]``, only where there is something to say."""
        if self.refused:
            out["refused_for_hole_room"] = self.refused
