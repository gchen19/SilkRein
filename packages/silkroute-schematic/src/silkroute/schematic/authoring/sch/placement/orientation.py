"""VIN-top / GND-bottom flip heuristic.

Schematic convention: inputs at top, ground at bottom. In KiCad
schematic coords +Y is down, so inputs want *small* Y and grounds want
*large* Y. Each ref earns a score from its net memberships:

- ``+1`` per single-pin non-power net (VIN, SIG_IN, CLK_IN — external
  interface ports)
- ``-1`` per GND pin

If the positive-scored centroid sits *below* the negative-scored
centroid we flip every Y around the layout's centroid. Three cases:

| Positives | Negatives | Decision |
|-----------|-----------|----------|
| both      | both      | flip iff ``y_pos > y_neg`` |
| neg only  |           | flip iff the GND-pin leader is *above* the centroid |
| pos only  |           | flip iff the input leader is *below* the centroid |

Skipped entirely when ``pinned_positions`` or ``role_seeds`` is
non-empty: both encode explicit author Y-axis intent and shouldn't
be overridden by a heuristic.
"""
from __future__ import annotations

from ..power_symbols import power_symbol_for


def _is_gnd(name: str) -> bool:
    return name.upper() == "GND"


def _orientation_score(ref: str, nets: list) -> int:
    """Positive → wants top (inputs), negative → wants bottom (grounds)."""
    score = 0
    for n in nets:
        if not any(r == ref for (r, _) in n.nodes):
            continue
        if _is_gnd(n.name):
            score -= 1
        elif len(n.nodes) == 1 and power_symbol_for(n.name) is None:
            score += 1
    return score


def _count_pins_matching(ref: str, nets: list, matches: callable) -> int:
    count = 0
    for n in nets:
        if not matches(n.name):
            continue
        for r, _p in n.nodes:
            if r == ref:
                count += 1
    return count


def _should_flip(
    refs: list[str],
    positions: dict[str, list[float]],
    nets: list,
) -> bool:
    scores = {r: _orientation_score(r, nets) for r in refs}
    pos_refs = [r for r in refs if scores[r] > 0]
    neg_refs = [r for r in refs if scores[r] < 0]
    y_mean = sum(positions[r][1] for r in refs) / len(refs)

    if pos_refs and neg_refs:
        y_pos = sum(positions[r][1] for r in pos_refs) / len(pos_refs)
        y_neg = sum(positions[r][1] for r in neg_refs) / len(neg_refs)
        return y_pos > y_neg
    if neg_refs:
        gnd_counts = {r: _count_pins_matching(r, nets, _is_gnd) for r in refs}
        gnd_leader = max(refs, key=lambda r: gnd_counts[r])
        return positions[gnd_leader][1] < y_mean
    if pos_refs:
        pos_leader = max(refs, key=lambda r: scores[r])
        return positions[pos_leader][1] > y_mean
    return False


def maybe_flip_for_orientation(
    positions: dict[str, list[float]],
    refs: list[str],
    nets: list,
    pinned_positions: dict,
    role_seeds: dict,
) -> None:
    """Flip Y around the centroid iff the layout is upside-down.

    Bail out without flipping when ``pinned_positions`` or
    ``role_seeds`` is non-empty — both encode explicit Y-axis intent.
    Mutates ``positions`` in place.
    """
    if len(refs) <= 1 or pinned_positions or role_seeds:
        return
    if not _should_flip(refs, positions, nets):
        return
    y_mean = sum(positions[r][1] for r in refs) / len(refs)
    for r in refs:
        positions[r][1] = 2 * y_mean - positions[r][1]
