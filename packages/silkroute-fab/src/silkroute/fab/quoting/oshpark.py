"""OSHPark quote backend (issue SR-262) — published flat-rate, no network.

OSHPark's pricing is a public per-square-inch rate sheet
(https://docs.oshpark.com/services/, captured 2026-07-16), so this backend
is a deterministic closed-form calculator: always ``available()``, zero
network, and a real-world calibration anchor for the analytical model.

Service menu encoded below (all prices USD, purple mask, ENIG finish):

===================  ========  =============  ==========================
service              $/in²     quantity       notes
===================  ========  =============  ==========================
2-layer prototype       5.00   sets of 3      1.6 mm, 1 oz, 9-12 days
2-layer super swift    10.00   sets of 3      4-5 business days
2-layer 2oz 0.8mm       5.00   sets of 3      0.8 mm, 2 oz, 12-21 days
2-layer after dark      5.00   sets of 3      black FR4 / clear mask
2-layer medium run      1.00   ×10, ≥100 in²  per-board rate, 12-21 days
4-layer prototype      10.00   sets of 3      1 oz outer / 0.5 oz inner
4-layer super swift    20.00   sets of 3      5-6 business days
4-layer medium run      2.00   ×3, ≥100 in²   per-board rate
6-layer prototype      15.00   sets of 3      12-21 days
===================  ========  =============  ==========================

Auto-selection (``service=None``): the cheapest service for the spec's
layer count whose quantity/area constraints the order meets — a large-run
2-layer order silently gets the $1/in² medium-run rate instead of 3× the
prototype price. Pass ``service=<key>`` to pin one (e.g. ``"after_dark"``).

Prototype-tier orders ship in multiples of 3; the quote charges for the
rounded-up set count and says so in ``warnings``.

Persistence: prices come from a published rate sheet — no scraping, no
ToS restriction, ``display_only=False``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from silkroute.fab.quoting import FabQuote, QuoteSpec, is_standard_thickness

__all__ = ["OshparkQuoteBackend", "OSHPARK_SERVICES"]

_MM2_PER_IN2 = 25.4 * 25.4


# SR-2954: refused, not under-quoted.
_NO_VIA_IN_PAD = ("this OSHPark price table has no via-in-pad (filled + "
                  "capped) option; it cannot price that process")


@dataclass(frozen=True)
class _Service:
    key: str
    display_name: str
    layers: int
    rate_usd_per_in2: float
    # Prototype tiers: price covers a set of `copies_per_set` boards.
    # Medium-run tiers: rate is per board, with order-size constraints.
    copies_per_set: int = 3
    per_board: bool = False
    qty_multiple: int = 3
    min_order_in2: float = 0.0          # total ordered area floor (medium run)
    lead_days: int = 12
    thickness_mm: float = 1.6
    outer_oz: float = 1.0
    inner_oz: Optional[float] = None
    auto_selectable: bool = True        # cosmetic variants are opt-in only


OSHPARK_SERVICES: dict[str, _Service] = {s.key: s for s in [
    _Service("2layer_prototype", "2 Layer Prototype", 2, 5.00,
             lead_days=12),
    _Service("2layer_super_swift", "2 Layer Super Swift", 2, 10.00,
             lead_days=5, auto_selectable=False),
    _Service("2layer_2oz_0p8", "2 Layer 2oz 0.8mm", 2, 5.00,
             lead_days=21, thickness_mm=0.8, outer_oz=2.0,
             auto_selectable=False),
    _Service("after_dark", "2 Layer After Dark", 2, 5.00,
             lead_days=21, auto_selectable=False),
    _Service("2layer_medium_run", "2 Layer Medium Run", 2, 1.00,
             per_board=True, qty_multiple=10, min_order_in2=100.0,
             lead_days=21),
    _Service("4layer_prototype", "4 Layer Prototype", 4, 10.00,
             lead_days=14, inner_oz=0.5),
    _Service("4layer_super_swift", "4 Layer Super Swift", 4, 20.00,
             lead_days=6, inner_oz=0.5, auto_selectable=False),
    _Service("4layer_medium_run", "4 Layer Medium Run", 4, 2.00,
             per_board=True, qty_multiple=3, min_order_in2=100.0,
             lead_days=21, inner_oz=0.5),
    _Service("6layer_prototype", "6 Layer Prototype", 6, 15.00,
             lead_days=21, inner_oz=0.5),
]}


def _order_total(svc: _Service, area_in2: float, qty: int
                 ) -> Optional[tuple[float, int]]:
    """(order total $, boards delivered) for ``qty`` boards, or ``None``
    when the service's constraints can't be met at this qty/area."""
    if svc.per_board:
        boards = math.ceil(qty / svc.qty_multiple) * svc.qty_multiple
        if area_in2 * boards < svc.min_order_in2 - 1e-9:
            return None
        return svc.rate_usd_per_in2 * area_in2 * boards, boards
    sets = math.ceil(qty / svc.copies_per_set)
    boards = sets * svc.copies_per_set
    return svc.rate_usd_per_in2 * area_in2 * sets, boards


class OshparkQuoteBackend:
    """Deterministic OSHPark calculator (see module docstring for the
    rate sheet). ``service=None`` auto-picks the cheapest eligible tier
    per quote; a pinned service raises if the spec's layer count doesn't
    match it."""

    key = "oshpark"
    display_name = "OSHPark (published flat-rate, USA)"

    def __init__(self, service: Optional[str] = None) -> None:
        if service is not None and service not in OSHPARK_SERVICES:
            raise ValueError(
                f"unknown OSHPark service {service!r} "
                f"(known: {sorted(OSHPARK_SERVICES)})")
        self._service = service

    def available(self) -> tuple[bool, str]:
        return True, "published rate sheet — no network required"

    def _candidates(self, spec: QuoteSpec) -> list[_Service]:
        if self._service is not None:
            svc = OSHPARK_SERVICES[self._service]
            if svc.layers != spec.layers:
                raise ValueError(
                    f"OSHPark service {svc.key!r} is {svc.layers}-layer; "
                    f"spec is {spec.layers}-layer")
            return [svc]
        out = [s for s in OSHPARK_SERVICES.values()
               if s.layers == spec.layers and s.auto_selectable]
        if not out:
            raise ValueError(
                f"OSHPark offers 2/4/6-layer services only "
                f"(spec is {spec.layers}-layer)")
        return out

    def quote(self, spec: QuoteSpec) -> FabQuote:
        if spec.has_microvia:
            raise ValueError(
                "OSHPark's services do not offer laser microvia / HDI")
        if spec.via_in_pad:
            # SR-2954: the service table here has no filled-and-capped option,
            # so a quote would silently leave the process out.
            raise ValueError(_NO_VIA_IN_PAD)
        candidates = self._candidates(spec)
        area_in2 = spec.area_mm2 / _MM2_PER_IN2

        def _pick(qty: int) -> Optional[tuple[_Service, float, int]]:
            best: Optional[tuple[_Service, float, int]] = None
            for svc in candidates:
                priced = _order_total(svc, area_in2, qty)
                if priced is None:
                    continue
                total, boards = priced
                if best is None or total < best[1] - 1e-9:
                    best = (svc, total, boards)
            return best

        picked = _pick(spec.quantity)
        if picked is None:
            raise ValueError(
                "no OSHPark service matches this order size "
                f"(qty {spec.quantity}, {area_in2:.2f} in²)")
        svc, total, boards = picked
        unit = total / boards

        warnings = list(spec.warnings)
        if boards != spec.quantity:
            warnings.append(
                f"OSHPark {svc.display_name} ships in multiples of "
                f"{svc.qty_multiple if svc.per_board else svc.copies_per_set}"
                f" — order charges for {boards} boards")
        # SR-2553: OSH Park's own 4-layer table laminates to 1.51 mm and is
        # sold as 1.6 nominal, so compare within the tolerance, not +/-0.05.
        if not is_standard_thickness(spec.thickness_mm, svc.thickness_mm):
            warnings.append(
                f"OSHPark {svc.display_name} is fixed at "
                f"{svc.thickness_mm} mm (spec asks {spec.thickness_mm} mm)")
        if (svc.inner_oz is not None and spec.inner_copper_oz is not None
                and abs(spec.inner_copper_oz - svc.inner_oz) > 1e-9):
            warnings.append(
                f"OSHPark {svc.display_name} has {svc.inner_oz} oz inner "
                f"copper (spec asks {spec.inner_copper_oz} oz) — plane "
                f"resistance and inner-layer impedance follow the fab's "
                f"weight; build with fab_profile oshpark_{svc.layers}layer "
                f"to get its published stackup")
        if spec.outer_copper_oz > svc.outer_oz + 1e-9:
            warnings.append(
                f"{svc.display_name} is {svc.outer_oz} oz outer copper "
                f"(spec asks {spec.outer_copper_oz} oz); see the "
                f"2layer_2oz_0p8 service for heavy copper")
        if spec.controlled_impedance:
            warnings.append(
                "OSHPark publishes stackup data but does not offer "
                "impedance testing/guarantee")
        if spec.solder_mask_color not in ("green", "purple"):
            warnings.append("OSHPark boards are always purple")

        breaks = []
        for q in (1, 5, 10, 25, 50, 100, 250, 500, 1000):
            b = _pick(q)
            if b is not None:
                breaks.append(
                    {"qty": q, "unit_price": round(b[1] / b[2], 4)})

        return FabQuote(
            backend=self.key,
            unit_price=round(unit, 4),
            currency="USD",
            qty=spec.quantity,
            total_price=round(total, 2),
            lead_time_days=svc.lead_days,
            price_breaks=breaks,
            line_items={"base_area": round(unit, 4)},
            display_only=False,
            warnings=warnings,
            meta={
                "service": svc.key,
                "service_display_name": svc.display_name,
                "rate_usd_per_in2": svc.rate_usd_per_in2,
                "area_in2": round(area_in2, 4),
                "boards_charged": boards,
            },
        )
