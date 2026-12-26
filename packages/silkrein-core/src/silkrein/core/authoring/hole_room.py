"""#896 — how far a new via or track stays from a hole, read from the board's own rules.

Every via placer asks this module, so that none of them accepts a site KiCad's DRC
refuses. Three distances, all between the edge of a hole and copper of another net:

* ``any_mm``: the board's ``min_hole_clearance``, for any hole.
* ``component_pad_mm``: between a via or a track and a pad that takes a component lead,
  both ways round (the pad's hole to the via's copper, the via's hole to the pad's
  copper). The build's ``pad_hole_to_track`` rule raises it (:mod:`.component_hole_rule`).
* ``via_mm``: a via's own hole to anything but a pad with a hole. The build's
  ``via_hole_clearance`` rule may lower it (:mod:`.via_hole_rule`).

The build's rules are known by their exact name, constraint and condition, at any value.
A condition of any other rule is not evaluated: its minimum is taken for every pair, which
can refuse a site KiCad would accept and never the reverse.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .component_hole_rule import PITCH_RULE, TRACK_RULE, VIA_LIKE_HOLE_MM
from .dru_owned_rule import rule_spans, without
from .own_npth_rule import own_npth_blocks
from .via_hole_rule import read_via_hole_clearance

#: The key of ``component_pad_mm`` in a placer's dict of rule floors.
COMPONENT_PAD_KEY = "component_pad_hole_clearance"

_DRU_RE = re.compile(
    r"\(constraint\s+(clearance|hole_to_hole|hole_clearance|edge_clearance)\s+"
    r"\(min\s+([\d.]+)\s*(mm|mil|um)?\s*\)")
_UNIT_MM = {None: 1.0, "mm": 1.0, "mil": 0.0254, "um": 0.001}


@dataclass(frozen=True)
class HoleRoom:
    any_mm: float
    component_pad_mm: float
    via_mm: float

    def into(self, floors: dict) -> dict:
        """``floors`` with the three distances under the keys the via placers read."""
        floors.update({"min_hole_clearance": self.any_mm, "via_hole_clearance": self.via_mm,
                       COMPONENT_PAD_KEY: self.component_pad_mm})
        return floors


def takes_a_lead(kind: str, drill_mm: float) -> bool:
    """Whether ``pad_hole_to_track`` covers a pad: plated, on a hole larger than a via
    drawn as a pad. KiCad reads the hole's X; pass a slot's larger axis to cover it
    either way."""
    return kind == "thru_hole" and drill_mm > VIA_LIKE_HOLE_MM + 1e-6


def pad_hole_need(floors: dict, kind: str, drill_mm: float) -> tuple[str, float]:
    """``(rule, mm)`` between a via or track and a pad that has a hole: the rule's name as
    KiCad's DRC gives it, and the distance."""
    board = floors["min_hole_clearance"]
    lead = floors.get(COMPONENT_PAD_KEY, board)
    if takes_a_lead(kind, drill_mm) and lead > board:
        return TRACK_RULE.name, lead
    return "min_hole_clearance", board


def largest_minima(text: str) -> dict[str, float]:
    """The largest minimum of each constraint kind anywhere in ``text``."""
    out: dict[str, float] = {}
    for kind, val, unit in _DRU_RE.findall(text):
        mm = float(val) * _UNIT_MM[unit or None]
        out[kind] = max(out.get(kind, 0.0), mm)
    return out


def dru_minima(dru: Path) -> tuple[dict[str, float], float]:
    """What ``dru`` asks of a new via: the largest minimum of each constraint kind over
    every rule but the build's two pad-only ones, and the largest ``pad_hole_to_track``."""
    text = _text(dru)
    beside_pad = "".join(m.group(0) for m in TRACK_RULE.find(text))
    spans = [m.span() for rule in (PITCH_RULE, TRACK_RULE) for m in rule.find(text)]
    return (largest_minima(without(text, spans)),
            largest_minima(beside_pad).get(TRACK_RULE.constraint, 0.0))


def read_hole_room(pcb: Path | str, board_min_mm: float) -> HoleRoom:
    """The distances for the board ``pcb``, whose ``.kicad_pro`` asks ``board_min_mm`` of
    every hole. No ``.kicad_dru`` beside it means that number throughout."""
    dru = Path(pcb).with_suffix(".kicad_dru")
    text = _text(dru)
    # a footprint against its own pegs: never a new via or track
    pegs = rule_spans(text, own_npth_blocks(text))
    other = largest_minima(without(text, [
        *pegs, *(m.span() for m in TRACK_RULE.find(text))])).get(TRACK_RULE.constraint, 0.0)
    return hole_room(max(board_min_mm, other), dru_minima(dru)[1],
                     _raised(read_via_hole_clearance(dru), other))


def hole_room(any_mm: float, pad_hole_to_track_mm: float | None,
              via_rule_mm: float | None) -> HoleRoom:
    """The distances from the board's rule and the values of the build's two others."""
    return HoleRoom(any_mm, max(any_mm, pad_hole_to_track_mm or 0.0),
                    any_mm if via_rule_mm is None else float(via_rule_mm))


def _raised(via_rule_mm: float | None, other_mm: float) -> float | None:
    return None if via_rule_mm is None else max(via_rule_mm, other_mm)


def _text(dru: Path) -> str:
    try:
        return dru.read_text(errors="replace")
    except OSError:
        return ""
