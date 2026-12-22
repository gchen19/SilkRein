"""SR-2956 — the fab's via-hole-to-copper floor as a via-only ``.kicad_dru`` rule.

JLCPCB publishes "Via hole to Track 0.2mm" and "Inner layer via hole to copper
clearance 0.2mm", and on the same table "PTH to Track 0.28mm" (0.35
recommended) — https://jlcpcb.com/capabilities/pcb-capabilities, re-read
2026-11-25. KiCad has ONE board-wide ``min_hole_clearance`` (0.25 mm, which the
build declares), and it covers plated-pad holes as well as vias, so writing
0.20 there would pass a PTH 0.20 from a track. The 0.20 is therefore emitted
as a custom rule that only a via's hole gets:

    (rule "via_hole_clearance"
        (constraint hole_clearance (min 0.2mm))
        (condition "A.Type == 'Via' && (B.Type != 'Pad' || B.Pad_Type == 'SMD')"))

KiCad tries a two-item condition both ways round, so ``A.Type == 'Via' ||
B.Type == 'Via'`` (the form first proposed) would also match a via's COPPER
next to a PTH's hole: measured with ``kicad-cli pcb drc`` on the LFBGA-100
coupon, that form passed a via 0.22 mm from a PTH hole that the board rule
fails. The form above keeps every hole that belongs to a plated or
non-plated PAD at the board rule. What it relaxes, measured on the same
coupon: a via hole against an SMD land (the dogbone into a 0.8 mm / 0.50 mm
ball field) and against a track; by the same condition, a zone and another
via. A via hole next to a
PTH pad's copper stays at 0.25 (stricter than JLC asks, not looser).

A board gets the rule when its fab profile records
``min_hole_clearance_floor_mm`` below the board-wide rule, and the spec has not
set ``board.design_rules.min_hole_clearance_mm`` itself: that opt-in is the
author's own number for every hole, so it is left to stand alone.

Routers do not read it. Freerouting never reads a ``.kicad_dru``. KRT 0.22
parses the file (``py_router/design_rules.py`` accepts the condition), but no
router or grader site resolves ``hole_clearance`` per item: it applies the
board's ``min_hole_clearance`` to NPTH walls only and keeps vias at copper
clearance. Both therefore route as if the rule were absent, which can only
leave more room than KiCad asks for. See LIMITATIONS.md.
"""
from __future__ import annotations

import re
from pathlib import Path

#: The rule's name in the ``.kicad_dru`` — also how a reader finds it again.
VIA_HOLE_RULE_NAME = "via_hole_clearance"
#: The hole of a via, against anything that is not a pad with a hole of its own.
VIA_HOLE_CONDITION = "A.Type == 'Via' && (B.Type != 'Pad' || B.Pad_Type == 'SMD')"

_RULE_RE = re.compile(
    r'\(rule\s+"?' + VIA_HOLE_RULE_NAME + r'"?\s.*?\(constraint\s+hole_clearance\s+'
    r'\(min\s+([\d.]+)\s*mm\)', re.DOTALL)


def profile_via_hole_clearance(profile) -> float:
    """The copper-to-via-hole distance a build on ``profile`` emits when the
    spec sets no hole rule: the fab's published floor when it is below the
    board-wide rule, else the board-wide rule."""
    floor = profile.min_hole_clearance_floor_mm
    board = profile.min_hole_clearance_mm
    return floor if floor is not None and floor < board - 1e-9 else board


def via_hole_clearance_mm(board) -> float | None:
    """The via-only ``hole_clearance`` this board's ``.kicad_dru`` carries, or
    ``None`` when it carries none (no published floor below the board rule, or
    the spec set ``design_rules.min_hole_clearance_mm`` itself)."""
    if board is None:
        return None
    from .board_spec_fabs import get_fab_profile
    dr = getattr(board, "design_rules", None)
    if dr is not None and dr.min_hole_clearance_mm is not None:
        return None
    profile = get_fab_profile(board.fab_profile)
    value = profile_via_hole_clearance(profile)
    return value if value < profile.min_hole_clearance_mm - 1e-9 else None


def via_hole_clearance_dru_rules(board) -> list[str]:
    """The ``(rule …)`` block for :func:`via_hole_clearance_mm`, or ``[]``."""
    value = via_hole_clearance_mm(board)
    if value is None:
        return []
    return [(f'(rule "{VIA_HOLE_RULE_NAME}"\n'
             f'\t(constraint hole_clearance (min {value:g}mm))\n'
             f'\t(condition "{VIA_HOLE_CONDITION}"))')]


def read_via_hole_clearance(pcb_or_dru) -> float | None:
    """The via-only hole clearance in the ``.kicad_dru`` beside a board (or
    the given ``.kicad_dru``), when it is the rule this module writes."""
    path = Path(pcb_or_dru)
    if path.suffix != ".kicad_dru":
        path = path.with_suffix(".kicad_dru")
    try:
        m = _RULE_RE.search(path.read_text(errors="replace"))
    except OSError:
        return None
    return float(m.group(1)) if m else None


_NAMED_RE = re.compile(r'\(rule\s+"?' + VIA_HOLE_RULE_NAME + r'"?[\s)]')


def merge_via_hole_rule(dru: Path, board) -> dict | None:
    """SR-2987: put this board's via-only rule into ``dru`` without disturbing
    anything already there. ``None`` when the board carries no rule; else
    ``{clearance_mm, dru, action}`` where ``action`` is ``"created"`` (no file
    was there), ``"appended"`` (the user's file had no rule of this name; their
    rules are kept byte for byte, ours goes after them) or ``"kept_existing"``
    (a rule of this name was already there and is left as it stands —
    ``clearance_mm`` is then what that rule says, or ``None`` if unreadable)."""
    blocks = via_hole_clearance_dru_rules(board)
    if not blocks:
        return None
    dru = Path(dru)
    out = {"clearance_mm": via_hole_clearance_mm(board), "dru": str(dru)}
    if not dru.exists():
        dru.write_text("(version 1)\n" + "\n".join(blocks) + "\n")
        return {**out, "action": "created"}
    text = dru.read_text(errors="replace")
    if _NAMED_RE.search(text):
        return {**out, "clearance_mm": read_via_hole_clearance(dru),
                "action": "kept_existing"}
    head = "" if text.strip() else "(version 1)\n"
    sep = "" if not text or text.endswith("\n") else "\n"
    dru.write_text(text + sep + head + "\n".join(blocks) + "\n")
    return {**out, "action": "appended"}
