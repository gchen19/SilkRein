"""Phase 4c-text-1 R22 — placement_hint regex parser.

Pure regex grammar for placement-cue strings. ``parse_placement_hint``
returns a list of :class:`PlacementConstraint`; the placer consumes
them downstream (soft constraints become extra attractive edges, hard
constraints clamp positions post-FR).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


@dataclass
class PlacementConstraint:
    """One parsed cue from a ``placement_hint`` or ``purpose`` string.

    ``kind`` selects how the placer handles it:

    Soft (extra attractive edge in the force-directed pass):
    - ``"near"`` — pull toward ``target`` ref's centroid, weight ``weight``
    - ``"within"`` — same as ``near``; ``distance_mm`` carried for the
      surface report but not enforced as a hard cap

    Hard (post-convergence clamp; overrides role/K11/K13/K15):
    - ``"adjacent_to"`` — snap to ``target``'s ``pad_num`` world coord +
      a 2 mm offset along the pad's outward direction (or to target's
      centroid + 4 mm if pad omitted)
    - ``"top_edge"`` / ``"bottom_edge"`` — clamp ``y`` to top/bottom 10%
      band of the active sheet
    - ``"avoid_left"`` / ``"avoid_right"`` — clamp ``x`` out of the
      left-30% or right-30% band of the active sheet
    """
    kind: str
    target: Optional[str] = None
    pad_num: Optional[str] = None
    distance_mm: Optional[float] = None
    weight: float = 1.0


SOFT_CONSTRAINT_KINDS = frozenset({"near", "within"})
HARD_CONSTRAINT_KINDS = frozenset({
    "adjacent_to", "top_edge", "bottom_edge", "avoid_left", "avoid_right",
})


# Pattern table — order matters. More specific patterns ("adjacent to X
# pad Y", "within N mm of X pad Y") MUST be tried before less specific
# ones ("near X") so longer matches aren't fragmented by overlapping
# captures earlier in the table. Patterns are case-insensitive and
# anchored on word boundaries so embedded substrings (e.g. "linear" →
# "near") don't false-trigger.
_PLACEMENT_HINT_PATTERNS: list = [
    # adjacent to <ref> [pad <pad>]  — hard snap
    (re.compile(r"\badjacent\s+to\s+(\w+)(?:\s+pad\s+(\w+))?\b", re.IGNORECASE),
     lambda m: PlacementConstraint(
         kind="adjacent_to", target=m.group(1), pad_num=m.group(2),
         weight=1.0)),
    # within <N> mm of <ref> [pad <pad>]  — soft attractive
    (re.compile(
        r"\bwithin\s+(\d+(?:\.\d+)?)\s*mm\s+of\s+(\w+)(?:\s+pad\s+(\w+))?\b",
        re.IGNORECASE),
     lambda m: PlacementConstraint(
         kind="within", target=m.group(2), pad_num=m.group(3),
         distance_mm=float(m.group(1)), weight=1.0)),
    # near <ref>  — soft attractive
    (re.compile(r"\bnear\s+(\w+)\b", re.IGNORECASE),
     lambda m: PlacementConstraint(
         kind="near", target=m.group(1), weight=0.8)),
    # top edge / bottom edge  — hard clamp
    (re.compile(r"\btop\s+edge\b", re.IGNORECASE),
     lambda m: PlacementConstraint(kind="top_edge")),
    (re.compile(r"\bbottom\s+edge\b", re.IGNORECASE),
     lambda m: PlacementConstraint(kind="bottom_edge")),
    # avoid right side / avoid left side  — hard forbidden region
    (re.compile(r"\bavoid\s+right\s+side\b", re.IGNORECASE),
     lambda m: PlacementConstraint(kind="avoid_right")),
    (re.compile(r"\bavoid\s+left\s+side\b", re.IGNORECASE),
     lambda m: PlacementConstraint(kind="avoid_left")),
]


def parse_placement_hint(
    text: Optional[str],
    refs: set[str],
    pads: dict[str, set[str]],
    *,
    weight_scale: float = 1.0,
) -> list[PlacementConstraint]:
    """R22 (Phase 4c-text-1): pure regex parser for placement-cue strings.

    Returns a list of :class:`PlacementConstraint`. ``refs`` and ``pads``
    are the universe of legal targets — constraints whose target ref
    isn't in ``refs`` (or whose pad isn't in ``pads[target]``) are
    silently dropped. Better to miss an unparseable hint than misplace
    a part — parser stability beats coverage (see strategy doc Heads-up).

    ``weight_scale`` multiplies each soft constraint's ``weight``. Per
    Decision #6 the placer invokes the parser twice per part —
    ``placement_hint`` at scale 1.0 (the explicit, high-trust channel)
    and ``purpose`` at scale 0.5 (embedded-cue fallback for naturally-
    written prose). Hard constraints don't scale; if a "top edge" cue
    surfaces from purpose-string parsing it's still a top-edge hint
    (and the placer's last-write-wins resolution lets a conflicting
    placement_hint win simply by being applied later).

    Conflict policy: hard ``placement_hint`` constraints override
    role-driven placement and K11/K13/K15 — explicit author intent wins.
    The "*near U7* in the prior revision" ambiguity (Decision #6 details)
    is mitigated by the half-weight on purpose-derived cues; explicit
    placement_hint is the documented escape hatch. We don't disambiguate
    via NLP.
    """
    if not text:
        return []
    constraints: list[PlacementConstraint] = []
    for pattern, builder in _PLACEMENT_HINT_PATTERNS:
        for match in pattern.finditer(text):
            c = builder(match)
            if c.target is not None and c.target not in refs:
                continue
            if c.pad_num is not None and c.target is not None:
                if c.pad_num not in pads.get(c.target, set()):
                    continue
            if c.kind in SOFT_CONSTRAINT_KINDS:
                c.weight *= weight_scale
            constraints.append(c)
    return constraints
