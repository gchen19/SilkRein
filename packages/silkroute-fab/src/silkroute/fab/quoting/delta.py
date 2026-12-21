"""Advanced-process cost-delta estimator (issue SR-263, the epic's headline).

Answers: *"if I upgrade the process, how much more does each board cost —
at this build volume?"* Given a baseline :class:`QuoteSpec` and a list of
:class:`ProcessChange`\\ s (add layers, microvia/HDI, thickness, heavier
copper, ENIG, controlled impedance, tighter track/drill), it quotes base
and modified specs across a quantity sweep and reports the per-unit delta
curve — the *marginal cost of a design decision*, which amortizes very
differently from base board cost (a $60 HDI tooling fee is $12/board at
qty 5 and $0.06 at qty 1000).

This is the pricing sibling of ``validate_against_fab``: that says whether
a fab *can* do it; this says what it *costs*. Pass ``fab_profile=`` to run
the same capability check here — an infeasible change (e.g. microvia on a
profile without laser-via capability) comes back ``feasible: False`` with
the violations instead of a bogus price.

Any :class:`~kicad_mcp.quoting.FabQuoteBackend` works; the default is the
offline :class:`~kicad_mcp.quoting.AnalyticalQuoteBackend`, whose
``line_items`` breakdown also lets the delta be *attributed* (the result
says "that's the hdi_adder + setup amortization", not just a number).
Results carry ``estimated: True`` unless a live vendor backend produced
them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from silkroute.fab.quoting import (
    AnalyticalQuoteBackend,
    FabQuote,
    FabQuoteBackend,
    FabQuoteError,
    QuoteSpec,
    _apply_overrides,
)

__all__ = [
    "ProcessChange",
    "estimate_cost_delta",
    "rank_process_options",
    "DEFAULT_DELTA_QUANTITIES",
]

# Sweep that spans prototype → volume; where adder amortization visibly bends.
DEFAULT_DELTA_QUANTITIES: tuple[int, ...] = (1, 5, 10, 25, 50, 100, 250,
                                             500, 1000)


@dataclass
class ProcessChange:
    """A named process upgrade, expressed as QuoteSpec field overrides.

    ``overrides`` uses the same field names as :class:`QuoteSpec`, e.g.::

        ProcessChange("4 layers", {"layers": 4, "inner_copper_oz": 1.0})
        ProcessChange("HDI microvia", {"has_microvia": True,
                                       "min_drill_mm": 0.1})
        ProcessChange("ENIG", {"surface_finish": "ENIG"})
        ProcessChange("0.8 mm board", {"thickness_mm": 0.8})
        ProcessChange("2 oz copper", {"outer_copper_oz": 2.0})
        ProcessChange("impedance control", {"controlled_impedance": True})
        ProcessChange("via-in-pad", {"via_in_pad": True})
        ProcessChange("0.09 mm track/space", {"min_track_mm": 0.09,
                                              "min_space_mm": 0.09})
    """

    name: str
    overrides: dict[str, Any] = field(default_factory=dict)

    def apply(self, base: QuoteSpec) -> QuoteSpec:
        if not self.overrides:
            raise ValueError(
                f"ProcessChange {self.name!r} has no overrides — "
                f"it would price identically to the baseline")
        return _apply_overrides(base, dict(self.overrides))


def _check_feasibility(spec: QuoteSpec, fab_profile: str) -> list[dict]:
    """Run the modified spec through the fab-capability checker.

    Maps the QuoteSpec back onto a minimal BoardSpec so
    ``validate_against_fab`` (and the profile's microvia capability) can
    veto it. Returns the violation list (empty = feasible).
    """
    from silkroute.core.authoring.board_spec import (
        BoardSpec,
        DesignRules,
        get_fab_profile,
        validate_against_fab,
    )

    # #499: a fab's name means its profile for this spec's layer count.
    profile = get_fab_profile(fab_profile, layers=spec.layers)
    violations: list[dict] = []

    if spec.has_microvia and profile.min_microvia_drill_mm is None:
        violations.append({
            "rule": "microvia",
            "severity": "error",
            "message": (f"{profile.key} has no laser-microvia/HDI "
                        f"capability (min_microvia_* unset)"),
        })
    if spec.via_in_pad and not profile.supports_via_in_pad:
        violations.append({
            "rule": "via_in_pad",
            "severity": "error",
            "message": (f"{profile.key} does not declare "
                        f"supports_via_in_pad"),
        })

    # QuoteSpec normalizes the no-finish default to the "HASL" baseline;
    # fab profiles speak KiCad copper_finish vocabulary ("HAL SnPb", …).
    finish = {"HASL": "HAL SnPb"}.get(spec.surface_finish,
                                      spec.surface_finish)
    board = BoardSpec(
        layers=spec.layers,
        fab_profile=profile.key,
        surface_finish=finish,
        controlled_impedance=spec.controlled_impedance,
        copper_weight_oz=spec.outer_copper_oz,
        inner_copper_weight_oz=spec.inner_copper_oz,
        design_rules=DesignRules(
            min_track_width_mm=spec.min_track_mm,
            min_clearance_mm=spec.min_space_mm,
            min_via_drill_mm=spec.min_drill_mm,
            min_hole_mm=spec.min_drill_mm,
        ),
    )
    result = validate_against_fab(board)
    violations.extend(result.get("violations", []))
    return violations


def _unit_prices(backend: FabQuoteBackend, spec: QuoteSpec,
                 quantities: list[int]) -> tuple[dict[int, float],
                                                 dict[int, FabQuote]]:
    from dataclasses import replace

    prices: dict[int, float] = {}
    quotes: dict[int, FabQuote] = {}
    for q in quantities:
        quote = backend.quote(replace(spec, quantity=q))
        prices[q] = quote.unit_price
        quotes[q] = quote
    return prices, quotes


def estimate_cost_delta(
    base: QuoteSpec,
    changes: list[ProcessChange],
    *,
    quantities: Optional[list[int]] = None,
    backend: Optional[FabQuoteBackend] = None,
    fab_profile: Optional[str] = None,
) -> dict:
    """Per-unit price delta for each process ``change``, across ``quantities``.

    Returns::

        {ok, backend, estimated, quantities,
         base: {unit_prices: {qty: $}, spec},
         changes: [{name, overrides, feasible, violations,
                    unit_prices:      {qty: $},
                    delta_unit_price: {qty: $},   # modified − base
                    delta_pct:        {qty: %},
                    line_item_deltas: {qty: {item: $}},
                    priced, price_sources?, unpriced?, reason?}, …]}

    ``priced: False`` (SR-2954) means the change asks for a process no cited
    source prices, e.g. via-in-pad on 4 layers. Its prices and deltas are
    ``None`` and ``unpriced`` gives the reasons. No fabricated delta is
    returned.

    ``backend=None`` uses the offline analytical model (``estimated: True``);
    pass a live vendor backend for real deltas. ``fab_profile`` (a
    ``FAB_PROFILES`` key) enables the capability veto — infeasible changes
    price as ``None`` with the violations attached. A backend that refuses
    a spec (``ValueError``/``FabQuoteError`` — e.g. OSHPark asked for HDI)
    also comes back infeasible rather than aborting the whole comparison.
    """
    qty_list = sorted(set(quantities or DEFAULT_DELTA_QUANTITIES))
    if backend is None:
        backend = AnalyticalQuoteBackend()
    estimated = backend.key == AnalyticalQuoteBackend.key

    base_prices, base_quotes = _unit_prices(backend, base, qty_list)

    # A change is vetoed only by violations it *introduces* — a base spec
    # that already sits below a fab floor (e.g. a routed board whose
    # net-class clearance is finer than the profile) must not make every
    # unrelated upgrade read as infeasible. Pre-existing violations are
    # surfaced once at the top level instead.
    base_violations: list[dict] = []
    if fab_profile is not None:
        base_violations = _check_feasibility(base, fab_profile)
    base_keys = {(v.get("rule"), v.get("message")) for v in base_violations}

    out_changes: list[dict] = []
    for change in changes:
        modified = change.apply(base)
        entry: dict[str, Any] = {
            "name": change.name,
            "overrides": dict(change.overrides),
            "feasible": True,
            "violations": [],
        }

        if fab_profile is not None:
            violations = [
                v for v in _check_feasibility(modified, fab_profile)
                if (v.get("rule"), v.get("message")) not in base_keys
            ]
            if violations:
                entry["feasible"] = False
                entry["violations"] = violations
                out_changes.append(entry)
                continue

        try:
            mod_prices, mod_quotes = _unit_prices(backend, modified, qty_list)
        except (ValueError, FabQuoteError) as exc:
            entry["feasible"] = False
            entry["violations"] = [{
                "rule": "backend",
                "severity": "error",
                "message": f"{backend.key} cannot quote this change: {exc}",
            }]
            out_changes.append(entry)
            continue

        if _mark_unpriced(entry, base_quotes, mod_quotes, qty_list):
            out_changes.append(entry)
            continue
        entry["unit_prices"] = {q: round(p, 4) for q, p in mod_prices.items()}
        entry["delta_unit_price"] = {
            q: round(mod_prices[q] - base_prices[q], 4) for q in qty_list}
        entry["delta_pct"] = {
            q: (round(100.0 * (mod_prices[q] - base_prices[q])
                      / base_prices[q], 2)
                if base_prices[q] > 1e-12 else None)
            for q in qty_list}
        entry["line_item_deltas"] = {
            q: _line_item_delta(base_quotes[q], mod_quotes[q])
            for q in qty_list}
        out_changes.append(entry)

    return {
        "ok": True,
        "backend": backend.key,
        "estimated": estimated,
        "quantities": qty_list,
        "base": {
            "unit_prices": {q: round(p, 4) for q, p in base_prices.items()},
            "spec": base.to_dict(),
            "violations": base_violations,
        },
        "changes": out_changes,
    }


def _mark_unpriced(entry: dict, base_quotes: dict[int, FabQuote],
                   mod_quotes: dict[int, FabQuote], qty_list: list[int]) -> bool:
    """SR-2954: say when a change asks for a process nobody priced.

    Marks ``entry`` with ``priced``, and with the cited ``price_sources`` of
    the line items the change adds. When the modified quote has ``unpriced``
    items that the base does not, the delta is reported as ``None``, with the
    items and their reasons. A number that leaves the process out would
    understate the change. Returns True in that case.
    """
    first = qty_list[0]
    base_q, mod_q = base_quotes[first], mod_quotes[first]
    base_items = {u.get("item") for u in getattr(base_q, "unpriced", [])}
    new = [u for u in getattr(mod_q, "unpriced", [])
           if u.get("item") not in base_items]
    sources = {k: v for k, v in getattr(mod_q, "price_sources", {}).items()
               if k not in getattr(base_q, "price_sources", {})}
    if sources:
        entry["price_sources"] = sources
    entry["priced"] = not new
    if not new:
        return False
    entry["unpriced"] = new
    entry["unit_prices"] = dict.fromkeys(qty_list)
    entry["delta_unit_price"] = dict.fromkeys(qty_list)
    entry["delta_pct"] = dict.fromkeys(qty_list)
    entry["reason"] = "unpriced: " + "; ".join(
        f"{u.get('item')}: {u.get('reason')}" for u in new)
    return True


def _line_item_delta(base: FabQuote, modified: FabQuote) -> dict[str, float]:
    """Attribute the price delta to named line items (non-zero rows only)."""
    keys = set(base.line_items) | set(modified.line_items)
    out: dict[str, float] = {}
    for k in sorted(keys):
        d = (float(modified.line_items.get(k, 0.0))
             - float(base.line_items.get(k, 0.0)))
        if abs(d) >= 5e-5:
            out[k] = round(d, 4)
    return out


def rank_process_options(
    base: QuoteSpec,
    changes: list[ProcessChange],
    *,
    target_qty: int,
    backend: Optional[FabQuoteBackend] = None,
    fab_profile: Optional[str] = None,
) -> dict:
    """Sort candidate process changes by marginal $/unit at ``target_qty``.

    The cheapest way to satisfy a constraint comes first; infeasible
    options sink to the bottom with their violations. Returns
    ``{ok, target_qty, backend, estimated, ranking: [{name, feasible,
    delta_unit_price, delta_pct, unit_price, violations}, …]}``.
    """
    result = estimate_cost_delta(
        base, changes, quantities=[target_qty],
        backend=backend, fab_profile=fab_profile)

    ranking = []
    for entry in result["changes"]:
        row = {
            "name": entry["name"],
            "overrides": entry["overrides"],
            "feasible": entry["feasible"],
            "priced": entry.get("priced"),
            "violations": entry["violations"],
            "delta_unit_price": (entry.get("delta_unit_price") or {}).get(
                target_qty),
            "delta_pct": (entry.get("delta_pct") or {}).get(target_qty),
            "unit_price": (entry.get("unit_prices") or {}).get(target_qty),
        }
        ranking.append(row)
    ranking.sort(key=lambda r: (not r["feasible"],
                                r["delta_unit_price"]
                                if r["delta_unit_price"] is not None
                                else float("inf")))

    return {
        "ok": True,
        "target_qty": target_qty,
        "backend": result["backend"],
        "estimated": result["estimated"],
        "base_unit_price": result["base"]["unit_prices"].get(target_qty),
        "ranking": ranking,
    }
