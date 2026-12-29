"""#491 — Trouting keeps the board's hole rule beside a plated pad with a thin ring.

Trouting (0.5.1, ``Board.collect_items``) keeps ``min_hole_clearance`` from an unplated
hole and from a via. From a plated pad it does so only when the board carries a custom
``hole_clearance`` rule; otherwise it keeps the copper clearance from the pad's copper and
no more. That covers the hole as long as the pad's ring is wide enough. A mounting hole
drawn as a plated pad with little or no ring has none, and the track it lays 0.2 mm from
the copper is 0.2 mm from the hole, under a 0.25 mm rule.

So the board's own figure is written as such a rule on the copy Trouting reads, on a board
that has such a pad. The board a build of ours writes already carries one (#504).
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from silkrein.core.authoring.pad_holes import BoardHoles, DrilledPad

RULE_NAME = "silkrein: board hole clearance (#491)"

_STATED = re.compile(r"\(constraint\s+hole_clearance\b")
_VERSION = re.compile(r"\(version\s+\d+\s*\)")
_COMMENT = re.compile(r"^\s*#.*$", re.MULTILINE)


def _least_clearance_mm(pcb: Path) -> tuple[float, float] | None:
    """``(the board's minimum hole clearance, the smallest copper clearance a net has)``."""
    try:
        pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
        rules = pro["board"]["design_settings"]["rules"]
        hole, floor = float(rules["min_hole_clearance"]), float(rules.get("min_clearance") or 0.0)
        classes = (pro.get("net_settings") or {}).get("classes") or []
        least = min((float(c.get("clearance") or 0.0) for c in classes), default=0.0)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return hole, max(least, floor)


def _thin(pad: DrilledPad, hole_mm: float, clearance_mm: float) -> bool:
    """Whether copper ``clearance_mm`` from the pad's copper can be nearer than
    ``hole_mm`` to its hole, looking every 15 degrees around both ends of the hole."""
    reach = pad.hole.r + hole_mm
    return any(pad.hole.gap(x, y) >= hole_mm - 1e-6 and pad.copper_gap(x, y) > clearance_mm + 1e-6
               for cx, cy in {pad.hole.a, pad.hole.b}
               for x, y in ((cx + reach * math.cos(math.radians(d)),
                             cy + reach * math.sin(math.radians(d))) for d in range(0, 360, 15)))


def state_hole_rule(pcb: Path) -> dict | None:
    """Write the board's hole clearance into the ``.kicad_dru`` beside ``pcb``, a staged
    copy, when a plated pad needs it. ``{mm, pads}``, or ``None`` when nothing was written.
    It goes before the board's own rules: KiCad takes the last one that matches."""
    figures = _least_clearance_mm(pcb)
    if figures is None or figures[1] >= figures[0]:
        return None
    dru = pcb.with_suffix(".kicad_dru")
    own = dru.read_text(errors="replace") if dru.exists() else "(version 1)\n"
    if _STATED.search(_COMMENT.sub("", own)):
        return None
    pads = sorted({p.name for p in BoardHoles(pcb).pads
                   if not p.kind.startswith("np_") and _thin(p, *figures)})
    head = _VERSION.search(own)
    if not pads or head is None:
        return None
    rule = f'\n(rule "{RULE_NAME}" (constraint hole_clearance (min {figures[0]:g}mm)))\n'
    dru.write_text(own[:head.end()] + rule + own[head.end():])
    return {"mm": figures[0], "pads": pads}
