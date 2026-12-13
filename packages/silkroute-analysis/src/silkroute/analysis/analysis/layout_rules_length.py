"""Length / skew matching rules (Phase 16 Thread C).

Split out of :mod:`layout_rules` (SR-1682); re-exported there.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from silkroute.analysis.analysis.graph import NetGraph

from .layout_rules_dru import (
    _dru_quote,
    _uniq_rule_name,
)

# --- Phase 16 Thread C: length / skew matching → routing rule --------------
#
# Diff pairs and parallel buses must route to equal length so their bits arrive
# together. KiCad ``pcb drc`` enforces a ``(constraint skew (max …mm))`` over a
# group of nets (verified), so the match becomes a checkable routing constraint.
# A physical-length (mm) skew budget *is* a delay budget only when the matched
# nets share a layer (same εeff). Diff pairs are coupled/same-layer ⇒ mm-skew is
# delay-accurate; a bus that changes layers needs the delay-accurate post-route
# ``impedance.analyze_length_match`` (which converts each net's length via its own
# layer εeff) — KiCad's mm-skew under/over-counts that case.


@dataclass
class LengthMatchRule:
    """A skew-matched net group → a ``.kicad_dru`` ``skew`` constraint."""
    name: str
    nets: list[str]
    skew_mm: float
    rationale: str = ""


def derive_length_match_rules(
    graph: NetGraph,
    *,
    diff_skew_mm: float = 0.1,
    bus_groups: Optional[dict] = None,
    bus_skew_mm: float = 0.5,
) -> list[LengthMatchRule]:
    """Length/skew-match groups (Phase 16 Thread C). Diff pairs auto-group from
    12a's ``diff_partner`` (each pair once) at ``diff_skew_mm``; ``bus_groups``
    (``{name: [nets]}``, e.g. a data bus the caller names — ``logical_signal_group``
    isn't auto-populated) match at ``bus_skew_mm``. Groups with <2 nets skip."""
    rules: list[LengthMatchRule] = []
    seen: set[frozenset] = set()
    for name, tags in (graph.net_tags or {}).items():
        partner = tags.diff_partner if tags else None
        if not name or not partner:
            continue
        key = frozenset((name, partner))
        if key in seen:
            continue
        seen.add(key)
        a, b = sorted((name, partner))
        rules.append(LengthMatchRule(
            name=f"dp_{a}_{b}", nets=[a, b], skew_mm=diff_skew_mm,
            rationale="differential pair — match leg length"))
    for gname, nets in (bus_groups or {}).items():
        members = [n for n in nets if n]
        if len(members) < 2:
            continue
        rules.append(LengthMatchRule(
            name=f"bus_{gname}", nets=sorted(members), skew_mm=bus_skew_mm,
            rationale=f"matched bus {gname!r}"))
    return rules


def length_match_dru_rules(rules: list[LengthMatchRule]) -> list[str]:
    """``(rule …)`` blocks: a ``skew`` constraint over each group (the condition
    ORs the group's net names, the verified ``A.NetName`` token). KiCad ``pcb
    drc`` flags ``skew_out_of_range`` when a routed group exceeds the budget."""
    seen: set[str] = set()
    blocks: list[str] = []
    for r in rules:
        if len(r.nets) < 2:
            continue
        rname = _uniq_rule_name(re.sub(r"[^A-Za-z0-9]+", "_", r.name), seen)
        cond = " || ".join(f"A.NetName == '{_dru_quote(n)}'" for n in r.nets)
        blocks.append(
            f'(rule "{rname}"\n'
            f'\t(condition "{cond}")\n'
            f"\t(constraint skew (max {r.skew_mm:.4g}mm)))")
    return blocks
