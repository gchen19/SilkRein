"""Crosstalk aggressor / victim spacing rules (Phase 16 Thread C).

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
    render_kicad_dru,
)
from .layout_rules_switcher import (
    _board_sensitive_nets,
)

# --- Phase 16 Thread C: crosstalk aggressor/victim spacing → routing rule ---
#
# The validated SI spacing (see ``impedance.crosstalk_min_spacing`` + the Thread-C
# slice-1 finding that coupling is s/h-driven, not 3·W) becomes an enforceable
# routing constraint here: a KiCad ``.kicad_dru`` clearance rule between each
# high-dV/dt *aggressor* net and each *sensitive* victim net. KiCad ``pcb drc``
# loads ``<board>.kicad_dru`` and enforces these (verified), so the rule actually
# gates routing — the router/DRC must keep the pair ``min_spacing_mm`` apart.


@dataclass
class CrosstalkRule:
    """One aggressor↔victim spacing rule → a ``.kicad_dru`` clearance entry."""
    aggressor: str
    victim: str
    min_spacing_mm: float
    rationale: str = ""
    #: SR-702 — which coupling model sized ``min_spacing_mm``, plus any envelope
    #: or fallback warning. Rendered as a ``#`` comment above the rule so the
    #: board records what it was routed against; a bare clearance number cannot
    #: be audited after the fact. Empty for the default IPC path, which keeps
    #: that output byte-identical.
    provenance: str = ""

    def to_dict(self) -> dict:
        d = {"aggressor": self.aggressor, "victim": self.victim,
             "min_spacing_mm": round(self.min_spacing_mm, 4),
             "rationale": self.rationale}
        if self.provenance:
            d["provenance"] = self.provenance
        return d


def _crosstalk_aggressors(graph: NetGraph, switch_nets) -> list[str]:
    """High-dV/dt nets: clock/oscillator signals + switch-node nets."""
    agg = set(switch_nets or ())
    for name, tags in graph.net_tags.items():
        if tags is not None and tags.signal_class == "clock":
            agg.add(name)
    return sorted(agg)


def _crosstalk_victims(graph: NetGraph, aggressors) -> list[str]:
    """Sensitive nets (reset / feedback / high-Z analog), excluding aggressors."""
    agg = set(aggressors)
    return [n for n in _board_sensitive_nets(graph)
            if n not in agg and (graph.net_tags.get(n) is None
                                 or graph.net_tags[n].signal_class != "clock")]


def derive_crosstalk_rules(
    graph: NetGraph,
    *,
    min_spacing_mm: float,
    switch_nets=(),
    k_target: Optional[float] = None,
    model: Optional[str] = None,
    warnings: list[str] | None = None,
) -> list[CrosstalkRule]:
    """Aggressor↔victim crosstalk spacing rules (Phase 16 Thread C).

    Aggressors are high-dV/dt nets (clock/oscillator + switch nodes); victims are
    sensitive nets (reset / feedback / high-Z). One rule per aggressor×victim
    pair at ``min_spacing_mm`` (the stackup-derived spacing for a target coupling
    — see :func:`impedance.crosstalk_spacing_for_layer`). Empty when there's no
    aggressor or no victim, or when ``min_spacing_mm`` is non-positive.

    ``model`` (SR-702) names the coupling model that sized ``min_spacing_mm`` and
    is recorded in the rationale, so a board's own ``.kicad_dru`` says which of
    the three it was routed against — a clearance number alone cannot be
    audited later. ``warnings`` (envelope extrapolation, model fallback) ride
    along in the same string for the same reason. ``None`` keeps the historical
    rationale byte-identical."""
    if min_spacing_mm <= 0:
        return []
    aggressors = _crosstalk_aggressors(graph, switch_nets)
    victims = _crosstalk_victims(graph, aggressors)
    why = "crosstalk: high-dV/dt ↔ sensitive"
    if k_target is not None:
        why += f" (coupling ≤ {k_target:g})"
    prov = ""
    if model is not None:
        prov = f"[{model} model]"
        why += f" {prov}"
    for w in warnings or ():
        prov = f"{prov} ⚠ {w}".strip()
        why += f" ⚠ {w}"
    return [CrosstalkRule(a, v, min_spacing_mm, why, prov)
            for a in aggressors for v in victims]


def crosstalk_dru_rules(rules: list[CrosstalkRule]) -> list[str]:
    """``(rule …)`` blocks for crosstalk aggressor↔victim clearances — net-name-
    conditioned (``A.NetName``/``B.NetName`` is the verified token)."""
    seen: set[str] = set()
    blocks: list[str] = []
    for r in rules:
        name = _uniq_rule_name(
            re.sub(r"[^A-Za-z0-9]+", "_", f"xtalk_{r.aggressor}_{r.victim}"), seen)
        # SR-702: a clearance number alone cannot be audited later — record the
        # model that sized it. Only when one was chosen, so the default IPC
        # path stays byte-identical.
        note = (f"# {r.provenance}\n" if r.provenance else "")
        blocks.append(
            f'{note}(rule "{name}"\n'
            f"\t(condition \"A.NetName == '{_dru_quote(r.aggressor)}' "
            f"&& B.NetName == '{_dru_quote(r.victim)}'\")\n"
            f"\t(constraint clearance (min {r.min_spacing_mm:.4g}mm)))")
    return blocks


def render_crosstalk_dru(rules: list[CrosstalkRule]) -> str:
    """Crosstalk rules as a standalone ``.kicad_dru`` file (KiCad ``pcb drc``
    enforces them)."""
    return render_kicad_dru(crosstalk_dru_rules(rules))
