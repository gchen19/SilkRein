"""#904 — what a recipe's vias are held to where KiCad's DRC does not judge them.

That is the default of one return via per capacitor, on any machine, and the return, sense
and wide-net vias on one without ``kicad-cli`` (the other stamps lay nothing there). These
distances are computed from the board file and the rules beside it:

* the ring to every pad of another net, at the larger clearance of the two net classes;
* the via's hole to every pad's hole and, beside another net's pad, the room of
  :mod:`silkrein.core.authoring.pad_holes` both ways round;
* the hole and the ring to the vias on the board and to those already accepted.

Not looked at: tracks, zones, rule areas, the board edge, and any ``.kicad_dru`` rule that is
not about holes. A build's own DRC still reports those.
"""
from __future__ import annotations

import math
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.authoring.pad_holes import (
    misfit,
    read_drilled_pads,
    read_hole_floors,
    via_misfit,
)
from silkrein.core.kicad_files import read_project
from silkrein.core.pad_copper import iter_file_pad_copper
from silkrein.route.autorouter.derived_rules import class_clearance_of

from .hot_loop_drc import (
    _board_min_clearance_mm,
    _declined_record,
    _fp_ref,
    _has_copper,
    _net_key,
    _pad_net_name,
    _pad_short_filter,
)

_TOL = 1e-6


def _pair_clearance(pcb: Path):
    """``(net, net) -> mm``: the board's minimum or the wider of the two net classes."""
    try:
        pro = read_project(pcb.with_suffix(".kicad_pro"))
    except (OSError, ValueError):
        pro = None
    least, of = _board_min_clearance_mm(pcb), class_clearance_of(pro)
    return lambda a, b: max(least, of(a or ""), of(b or ""))


class _Site:
    """The board's pads, holes and vias, read once, and the vias accepted so far."""

    def __init__(self, pcb: Path, size: float, drill: float) -> None:
        doc = sexpr.load(pcb)
        self.size, self.drill = size, drill
        self.clearance = _pair_clearance(pcb)
        self.floors, self.holes = read_hole_floors(pcb), read_drilled_pads(doc)
        self.pads = [(cu, _pad_net_name(pad), f"{_fp_ref(fp)}.{str(pad[1]).strip(chr(34))}")
                     for fp, pad, cu in iter_file_pad_copper(doc) if _has_copper(pad)]
        names = {str(n[1]): str(n[2]) for n in sexpr.find_all(doc, "net") if len(n) > 2}
        self.vias = []
        for via in sexpr.find_all(doc, "via"):
            at, net = sexpr.first(via, "at"), str((sexpr.first(via, "net") or ["", ""])[1])
            self.vias.append(((float(at[1]), float(at[2])), names.get(net, net),
                              float(sexpr.value_of(via, "size", size)),
                              float(sexpr.value_of(via, "drill", drill))))

    def crowded_pads(self, net: str, x: float, y: float) -> tuple[float, list[dict]]:
        """``(the clearance not kept, the pads it is not kept to)``."""
        asked, rows = 0.0, {}
        for cu, other, name in self.pads:
            need = self.clearance(net, other)
            gap = cu.distance(x, y) - self.size / 2.0
            if _net_key(other) == _net_key(net) or gap >= need - _TOL:
                continue
            asked = max(asked, need)
            if name not in rows or gap < rows[name]["gap_mm"]:
                rows[name] = {"pad": name, "net": _net_key(other), "gap_mm": round(gap, 4) + 0.0}
        return asked, sorted(rows.values(), key=lambda c: (c["gap_mm"], c["pad"]))

    def hole_room(self, net: str, x: float, y: float) -> dict | None:
        """The worst hole rule broken, by a pad's hole or another via."""
        worst = via_misfit(self.holes, self.floors, net, (x, y), self.size, self.drill)
        for at, other, size, drill in self.vias:
            apart, name = math.dist(at, (x, y)), f"the via at ({at[0]:g}, {at[1]:g})"
            if apart < 0.001:            # the same hole again: the caller drops duplicates
                continue
            worst = misfit(worst, "min_hole_to_hole", self.floors["min_hole_to_hole"],
                           apart - (drill + self.drill) / 2.0, name)
            if _net_key(other) != _net_key(net):
                worst = misfit(worst, "clearance", self.clearance(net, other),
                               apart - (size + self.size) / 2.0, name)
        return worst


def guard_without_oracle(pcb_path, vias, *, via_size_mm: float, via_drill_mm: float,
                         declined: list | None = None) -> list:
    """The ``vias`` that keep every distance named above, judged in order. ``declined``
    receives one record per via left out, in order: ``pad_clearance`` with its
    ``conflicts``, or ``hole_room`` with the binding rule."""
    if not vias:
        return []
    pcb = Path(pcb_path)
    refused: list[dict] = []
    clear = {id(v) for v in _pad_short_filter(
        pcb, vias, via_size_mm=via_size_mm, clearance_mm=_board_min_clearance_mm(pcb),
        declined=refused)}
    first, site, keep = iter(refused), _Site(pcb, via_size_mm, via_drill_mm), []
    for v in vias:
        if id(v) not in clear:
            record = next(first)
        else:
            (x, y), net = v.at_mm, getattr(v, "net", None)
            asked, crowd = site.crowded_pads(net, x, y)
            bad = None if crowd else site.hole_room(net, x, y)
            if not crowd and bad is None:
                keep.append(v)
                site.vias.append(((x, y), net, via_size_mm, via_drill_mm))
                continue
            record = (_declined_record(v, "pad_clearance", via_size_mm, clearance_mm=asked,
                                       conflicts=crowd) if crowd
                      else _declined_record(v, "hole_room", via_size_mm, hole_room=bad))
        if declined is not None:
            declined.append(record)
    return keep
