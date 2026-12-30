"""Which fab rules a validation had something to hold them against (#846).

``validate_against_fab`` lists what is wrong and what it does not grade. A board with no
track breaks no track rule either, so the result also names the rules that met at least one
item: ``rules_checked``. A rule with nothing under it is left out.
"""
from __future__ import annotations

import re
from math import inf
from pathlib import Path

#: Routed copper by its opening tag. A polygon's own ``(arc`` has no width.
_COPPER = (
    (re.compile(r"\(segment\s"), "routed track width"),
    (re.compile(r"\(arc\s*\(start[^()]*\)\s*\(mid[^()]*\)\s*\(end[^()]*\)\s*\(width"),
     "routed arc width"),
    (re.compile(r"\(via\s"), "routed via diameter, drill and ring"))


def spec_rules(board, profile, packages) -> list[str]:
    """The rules a board spec is held to, before any board file is read."""
    rows = {
        "component size": bool(packages),
        "layers": True,
        "surface finish": board.surface_finish != "None" and bool(profile.supported_finishes),
        "design rules": True,
        "board thickness": True,
        "mounting holes": bool(board.mounting_holes),
        "controlled impedance": bool(board.controlled_impedance),
        "stackup": bool(profile.offered_stackups),
    }
    return [rule for rule, met in rows.items() if met]


def board_file_rules(pcb: Path | str, profile) -> list[str]:
    """The rules a written ``.kicad_pcb`` has items for: its routed copper, its pad holes
    and, where the fab states a minimum, the texts on its silkscreen."""
    from .fab_capabilities import is_stated
    from .pad_hole_rule import read_pad_holes
    from .silk_stroke import silk_texts
    text = Path(pcb).read_text(errors="replace")
    out = [rule for item, rule in _COPPER if item.search(text)]
    if read_pad_holes(text, below_mm=inf):
        out.append("pad holes")
    if is_stated(profile, "min_silk_stroke_mm") and any(True for _ in silk_texts(text)):
        out.append("silkscreen text stroke")
    return out


def stackup_rules(stack, profile) -> list[str]:
    """The rules a board file's written stackup is held to; none when it declares none."""
    if not stack:
        return []
    return ["layers", "board thickness", *(["stackup"] if profile.offered_stackups else [])]
