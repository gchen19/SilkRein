"""#832 — the fab's minimums for a component hole, as pad-only ``.kicad_dru`` rules.

JLCPCB asks more of a hole that takes a component lead than of a via: a copper ring
of at least 0.18 mm on 2 layers and 0.15 mm on more, against 0.05 mm round a via, and
0.28 mm from the hole to a track, against 0.20 mm
(https://jlcpcb.com/capabilities/pcb-capabilities, read 2026-12-24). KiCad's board
setup has one minimum for each, and the default via (0.60 mm on a 0.30 mm hole, ring
0.15 mm) would fail the larger one, so the pads get rules of their own:

    (rule "pad_annular_ring"
        (constraint annular_width (min 0.18mm))
        (condition "A.Type == 'Pad' && A.Pad_Type == 'Through-hole' && A.Hole_Size_X > 0.3mm"))
    (rule "pad_hole_to_track"
        (constraint hole_clearance (min 0.28mm))
        (condition "A.Type == 'Pad' && A.Pad_Type == 'Through-hole' && A.Hole_Size_X > 0.3mm
                    && B.Type != 'Pad'"))

    (rule "pad_hole_to_hole"
        (constraint hole_to_hole (min 0.45mm))
        (condition "A.Type == 'Pad' && B.Type == 'Pad' && A.Hole_Size_X > 0.3mm
                    && B.Hole_Size_X > 0.3mm"))

The third is written on the HDI profile only: the standard ones hold every hole to
0.50 mm. The second covers tracks, vias and pours. Pads are left at the board's own hole rule:
the distance between a part's hole and its next pad is the part's, not the board's.
KiCad tries a condition both ways round, so a via's hole beside a component pad's
copper is held to 0.28 mm too. No router reads the file; the ring plus the default
clearance (0.15 mm) already keeps a track 0.30 mm from the hole.

A hole of up to 0.30 mm, the default via's, is left to the rule for vias: no lead goes
through it. The stock ``..._ThermalVias`` footprints draw such vias as pads of 0.5 mm on
0.2 mm, and the ones at the rim of the ground pad would fail 0.18 on a 2-layer board.
KiCad counts the copper of every pad with the same number, so a larger thermal hole
well inside its land passes. Measured on kicad-cli 10.0.9: a 1.0 mm pad on a 0.65 mm
hole (ring 0.175) fails the rule.

A profile gets a rule when it states the figure and the figure is above the rule for
every hole. A spec that sets ``board.design_rules.min_annular_ring_mm`` or
``min_hole_clearance_mm`` has given its own number for every ring or hole, and gets
no such rule. A part whose own pads are under the
minimum cannot be fixed by the board, so a build names it in ``warnings``.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from ..npth_layers import _block_end
from .board_spec_fabs import get_fab_profile
from .dru_owned_rule import OwnedRule
from .pad_hole_rule import _FP_HEAD, _REF, note_pad_holes

_EPS = 1e-6
#: The largest hole taken for a via drawn as a pad, not for a component lead.
VIA_LIKE_HOLE_MM = 0.30
_PLATED = ("A.Type == 'Pad' && A.Pad_Type == 'Through-hole' "
           f"&& A.Hole_Size_X > {VIA_LIKE_HOLE_MM:g}mm")
RING_RULE = OwnedRule("pad_annular_ring", "annular_width", _PLATED)
TRACK_RULE = OwnedRule("pad_hole_to_track", "hole_clearance", _PLATED + " && B.Type != 'Pad'")
PITCH_RULE = OwnedRule("pad_hole_to_hole", "hole_to_hole",
                       "A.Type == 'Pad' && B.Type == 'Pad' "
                       f"&& A.Hole_Size_X > {VIA_LIKE_HOLE_MM:g}mm "
                       f"&& B.Hole_Size_X > {VIA_LIKE_HOLE_MM:g}mm")

#: rule -> (the profile's figure for a component hole, the profile's rule for every
#: hole, the ``board.design_rules`` key a spec sets that rule with)
_FIGURES: dict[OwnedRule, tuple[str, str, str]] = {
    RING_RULE: ("min_pth_annular_ring_mm", "min_annular_ring_mm", "min_annular_ring_mm"),
    TRACK_RULE: ("min_pth_hole_to_track_mm", "min_hole_clearance_mm", "min_hole_clearance_mm"),
    PITCH_RULE: ("min_hole_to_hole_mm", "board_hole_to_hole_mm", "min_hole_to_hole_mm"),
}


def component_hole_minimum(rule: OwnedRule, board) -> float | None:
    """The value ``board``'s ``.kicad_dru`` carries for ``rule``, or ``None``."""
    if board is None:
        return None
    figure, general, own = _FIGURES[rule]
    if getattr(getattr(board, "design_rules", None), own, None) is not None:
        return None
    profile = get_fab_profile(getattr(board, "fab_profile", None))
    value = getattr(profile, figure)
    return value if value is not None and value > getattr(profile, general) + _EPS else None


def merge_component_hole_rules(dru: Path | str, board) -> dict | None:
    """Make ``dru`` hold exactly the rules ``board`` calls for and disturb nothing
    else in it (:class:`.dru_owned_rule.OwnedRule`). ``None`` when it calls for none;
    else ``{dru, rules: {name: {min_mm, action}}}``."""
    dru, rules = Path(dru), {}
    for rule in _FIGURES:
        value = component_hole_minimum(rule, board)
        action = rule.merge(dru, value)
        if value is not None:
            rules[rule.name] = {"min_mm": value, "action": action}
    return {"dru": str(dru), "rules": rules} if rules else None


# --- parts whose own pads are under the ring minimum --------------------------------

_PAD = re.compile(r'\(pad\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()"]+))\s+(thru_hole|smd)\s+(\w+)')
_AT = re.compile(r"\(at\s+(-?[\d.]+)\s+(-?[\d.]+)(?:\s+(-?[\d.]+))?")
_SIZE = re.compile(r"\(size\s+([\d.]+)\s+([\d.]+)\)")
_DRILL = re.compile(r"\(drill\s+(?:oval\s+)?([\d.]+)(?:\s+([\d.]+))?"
                    r"(?:\s*\(offset\s+(-?[\d.]+)\s+(-?[\d.]+)\))?")


@dataclass(frozen=True)
class _PadCopper:
    number: str
    kind: str
    shape: str
    at: tuple[float, float]
    angle: float
    size: tuple[float, float]
    hole: tuple[float, float] | None
    offset: tuple[float, float]

    @property
    def ring(self) -> float:
        """The narrowest ring, on the pad's own two axes."""
        return min(s / 2 - h / 2 - abs(o)
                   for s, h, o in zip(self.size, self.hole or (0, 0), self.offset, strict=True))

    def covers(self, other: _PadCopper, ring: float) -> bool:
        """Whether this land reaches ``ring`` beyond the hole of ``other`` all round."""
        dx, dy = other.at[0] - self.at[0], other.at[1] - self.at[1]
        t = math.radians(self.angle)
        local = (dx * math.cos(t) - dy * math.sin(t), dx * math.sin(t) + dy * math.cos(t))
        reach = max(other.hole or (0, 0)) / 2 + ring
        return all(abs(c - o) + reach <= s / 2 + _EPS
                   for c, o, s in zip(local, self.offset, self.size, strict=True))


def _pads(block: str) -> list[_PadCopper]:
    own = _AT.search(block)
    turned = float(own.group(3) or 0) if own else 0.0
    out = []
    for m in _PAD.finditer(block):
        text = block[m.start():_block_end(block, m.start())]
        at, size, drill = _AT.search(text), _SIZE.search(text), _DRILL.search(text)
        if at is None or size is None or (m.group(3) == "thru_hole" and drill is None):
            continue
        hole = drill and (float(drill.group(1)), float(drill.group(2) or drill.group(1)))
        out.append(_PadCopper(
            m.group(1) or m.group(2) or "", m.group(3), m.group(4),
            (float(at.group(1)), float(at.group(2))), float(at.group(3) or 0) - turned,
            (float(size.group(1)), float(size.group(2))), hole or None,
            (float(drill.group(3) or 0), float(drill.group(4) or 0)) if drill else (0.0, 0.0)))
    return out


def thin_ring_parts(pcb_text: str, minimum: float) -> list[dict]:
    """Footprints with plated pads whose ring is under ``minimum``, in file order, as
    ``{ref, footprint, ring_mm, count}`` (the thinnest ring, and how many are under).

    A pad inside another of the same number is not listed: KiCad counts that copper
    too. Pads of a custom shape are left to KiCad's own check."""
    out = []
    for m in _FP_HEAD.finditer(pcb_text):
        block = pcb_text[m.start():_block_end(pcb_text, m.start())]
        pads = _pads(block)
        thin = [p.ring for p in pads
                if p.kind == "thru_hole" and p.shape != "custom" and p.ring < minimum - _EPS
                and p.hole[0] > VIA_LIKE_HOLE_MM + _EPS
                and not any(q is not p and q.number == p.number and q.covers(p, minimum)
                            for q in pads)]
        if thin:
            ref = _REF.search(block)
            out.append({"ref": ref.group(1) if ref else "", "footprint": m.group(1) or m.group(2),
                        "ring_mm": round(min(thin), 4), "count": len(thin)})
    return out


def thin_ring_warnings(pcb: Path | str, board) -> list[str]:
    """One sentence per part of the written ``pcb`` that the ring rule will refuse."""
    minimum = component_hole_minimum(RING_RULE, board)
    if minimum is None:
        return []
    try:
        parts = thin_ring_parts(Path(pcb).read_text(errors="replace"), minimum)
    except OSError:
        return []
    fab = get_fab_profile(board.fab_profile).key
    return [f"{p['ref'] or 'a part'} ({p['footprint']}): {p['count']} plated pad(s) have a "
            f"copper ring down to {p['ring_mm']:g} mm, under the {minimum:g} mm {fab} asks for "
            f"round a component hole, and KiCad's DRC reports each one as annular_width. "
            f"Use a footprint with pads "
            f"{2 * (minimum - p['ring_mm']):.3g} mm larger, or with a smaller hole"
            for p in parts]


def note_component_holes(pcb: Path | str, board, result: dict) -> Path | None:
    """:func:`merge_component_hole_rules` and :func:`thin_ring_warnings` onto a build
    result, in place. Returns the ``.kicad_dru`` when it holds a rule."""
    warnings = thin_ring_warnings(pcb, board)
    if warnings:
        result["warnings"] = [*(result.get("warnings") or []), *warnings]
    merged = merge_component_hole_rules(Path(pcb).with_suffix(".kicad_dru"), board)
    if merged is None:
        return None
    result["component_hole_rules"] = merged
    return Path(merged["dru"])


def note_footprint_holes(pcb: Path | str, board, result: dict) -> None:
    """Both notes on the holes in the footprints of a board written with its project."""
    note_pad_holes(pcb, board, result)     # #548
    note_component_holes(pcb, board, result)
