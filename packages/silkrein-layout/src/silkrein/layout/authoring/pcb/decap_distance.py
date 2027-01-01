"""SR-2564 — how far each decoupler actually landed from the pin it decouples.

``decouplers_snapped`` used to list every cap the snap *moved*, whatever the
legalizer did to it afterwards: on the TFBGA-216 fixture all 19 VDD caps were
listed while sitting 13-24 mm from their balls. This module measures the
distance on the final placement so the report can say which caps are near
their pin and which are not.

The distance is from the cap's pad on the target pin's net (its nearest pad
when no pad shares that net) to the centre of the target pad. It is a planar
(XY) distance: a cap on B.Cu under its ball measures the length of the via,
not zero. A ``decouples`` that names no pin (``"U1"``), and an INFERRED one
(``_infer_decouples`` spreads a rail's caps over its load pins, SR-2709, so the
named pin is one choice of several), is measured to the IC's nearest SUPPLY pad on
the cap's net, never to a ground pad (#1011, :mod:`decap_supply`). A declared pin is
measured to that pin: to its pad, where the spec gives the pin's name (#1269).
"""
from __future__ import annotations

import math
from types import SimpleNamespace

from silkrein.parts.authoring.pcb.pin_pad_map import pad_of_pin

from . import footprint_geom as geom
from .decap_supply import on_pads, supply_pads

# A cap within this of its pin is ``snapped``; beyond it, ``far``. 3 mm is the
# usual "within a couple of mm of the pin" guidance plus the 1.5 mm snap gap
# (``decoupler_proximity_mm``) and half a 0402 — a cap the snap seated and
# nothing moved lands at about 2 mm.
DECOUPLER_FAR_MM = 3.0


def _net_of(nets) -> dict[tuple[str, str], str]:
    return {(str(r), str(p)): n.name for n in nets for r, p in n.nodes}


def _pads(part, positions, rotations):
    if part.ref not in positions:
        return None
    try:
        return geom.pad_world_positions(
            part, at=positions[part.ref],
            rot_deg=rotations.get(part.ref, part.rotation_deg))
    except Exception:          # a footprint the catalog cannot resolve
        return None


def _target(ic, pin, ic_pads, cap_ref, cap_pads, net_of):
    """``(pin, xy)`` the cap is measured to, or ``None``."""
    if pin is not None:
        xy = ic_pads.get(pin)
        return None if xy is None else (pin, xy)
    shared = supply_pads(str(getattr(ic, "symbol", "") or ""),
                         {str(n): net_of.get((ic.ref, str(n))) for n in ic_pads},
                         [net_of.get((cap_ref, str(n))) for n in cap_pads])
    if not shared:
        return None

    def reach(n):
        net = net_of.get((ic.ref, n))
        return min(math.dist(ic_pads[n], xy) for c, xy in cap_pads.items()
                   if net_of.get((cap_ref, str(c))) == net)
    best = min(shared, key=reach)
    return best, ic_pads[best]


def decoupler_distance_rows(parts, positions, rotations, nets, *,
                            layer_of=None, inferred=()) -> dict[str, dict]:
    """``{cap_ref: {to, distance_mm, cap_pad, layer}}`` for every part with a
    ``decouples`` target that can be measured. ``layer_of(ref)`` names the
    part's copper side (default: the part's own ``layer``); a ref in
    ``inferred`` is measured to its IC's nearest supply pad on the cap's net."""
    parts = on_pads(parts)          # #1269: a pin by its name is measured at its pad
    by_ref = {p.ref: p for p in parts}
    net_of = _net_of(nets)
    rows: dict[str, dict] = {}
    for p in parts:
        if not getattr(p, "decouples", None):
            continue
        ic_ref, _, pin = p.decouples.partition(".")
        ic = by_ref.get(ic_ref)
        if ic is None:
            continue
        ic_pads, cap_pads = _pads(ic, positions, rotations), _pads(p, positions, rotations)
        if not ic_pads or not cap_pads:
            continue
        named = (pin or None) if p.ref not in inferred else None
        tgt = _target(ic, named, ic_pads, p.ref, cap_pads, net_of)
        if tgt is None:
            continue
        tpin, txy = tgt
        tnet = net_of.get((ic_ref, str(tpin)))
        on_net = [n for n in cap_pads if tnet is not None and net_of.get((p.ref, str(n))) == tnet]
        pad = (on_net[0] if on_net
               else min(cap_pads, key=lambda n: math.dist(cap_pads[n], txy)))
        rows[p.ref] = {
            "to": f"{ic_ref}.{tpin}",
            "distance_mm": round(math.dist(cap_pads[pad], txy), 3),
            "cap_pad": str(pad),
            "layer": layer_of(p.ref) if layer_of else getattr(p, "layer", "F.Cu"),
        }
    return rows


def split_snapped(snapped, rows: dict[str, dict], bound_mm: float = DECOUPLER_FAR_MM,
                  ) -> tuple[list[str], dict[str, dict]]:
    """``(snapped kept, far)``: a snapped ref whose measured distance exceeds
    ``bound_mm`` leaves ``snapped``. ``far`` holds EVERY measured cap past the
    bound — snapped, inferred or placed by the global arm alike."""
    far = {r: row for r, row in sorted(rows.items()) if row["distance_mm"] > bound_mm}
    return [r for r in snapped if r not in far], far


def reseat_as_shipped(report: dict, rows: dict[str, dict]) -> None:
    """Give each cap of ``report["decoupler_reseat"]`` the distance it ends at (``rows``,
    :func:`decoupler_distance_rows` on the final poses): a pass after the
    re-seat may have moved it or its part (#1251)."""
    done = report.get("decoupler_reseat") or {}
    for ref, row in (*(done.get("reseated") or {}).items(), *(done.get("blocked") or {}).items()):
        if ref in rows:
            row.update((key, rows[ref][key]) for key in ("to", "distance_mm"))


def far_warning(far: dict[str, dict], bound_mm: float = DECOUPLER_FAR_MM) -> str | None:
    if not far:
        return None
    worst = sorted(far.items(), key=lambda kv: -kv[1]["distance_mm"])
    shown = ", ".join(f"{r}->{row['to']} {row['distance_mm']:.1f} mm" for r, row in worst[:6])
    more = f" (+{len(worst) - 6} more)" if len(worst) > 6 else ""
    return (f"decouplers_far: {len(far)} decoupler(s) landed more than {bound_mm:g} mm "
            f"from the pin they decouple: {shown}{more}")


def board_decouplers(board, spec: dict | None, bound_mm: float = DECOUPLER_FAR_MM,
                     ) -> dict | None:
    """SR-2564, for ``check_placement``: every spec part with a declared
    ``decouples`` measured on the saved board. ``None`` when the spec declares
    none. Rows: ``{ref, to, distance_mm, cap_pad, layer, far}``; ``far`` lists
    the refs past ``bound_mm`` (each one a placement warning)."""
    declared = [(str(p.get("ref")), str(p.get("decouples")))
                for p in (spec or {}).get("parts") or [] if p.get("decouples")]
    if not declared:
        return None
    said = {str(p.get("ref")): SimpleNamespace(
        symbol=str(p.get("symbol") or ""), footprint=str(p.get("footprint") or ""),
        pin_map=p.get("pin_map")) for p in (spec or {}).get("parts") or []}
    rows, unmeasured = [], []
    for ref, dec in declared:
        ic_ref, _, pin = dec.partition(".")
        cap, ic = board.parts.get(ref), board.parts.get(ic_ref)
        if cap is None or ic is None or not cap.pads or not ic.pads:
            unmeasured.append(ref)
            continue
        cap_nets = {p.net for p in cap.pads if p.net}
        chip = said.get(ic_ref) or SimpleNamespace(symbol="", footprint="", pin_map=None)
        if pin:
            num = pad_of_pin(chip, pin, {p.num for p in ic.pads})       # #1269
            tgts = [p for p in ic.pads if p.num == num]
        else:
            on = supply_pads(chip.symbol, {p.num: p.net for p in ic.pads}, cap_nets)
            tgts = [p for p in ic.pads if p.num in on and p.net in cap_nets]
        if not tgts:
            unmeasured.append(ref)
            continue
        best = min(((math.dist(c.at, t.at), c, t) for t in tgts for c in cap.pads
                    if not t.net or c.net == t.net), default=None, key=lambda x: x[0])
        if best is None:          # no cap pad on the pin's net: its nearest pad
            best = min(((math.dist(c.at, t.at), c, t) for t in tgts for c in cap.pads),
                       key=lambda x: x[0])
        d, c, t = best
        rows.append({"ref": ref, "to": f"{ic_ref}.{t.num}", "distance_mm": round(d, 3),
                     "cap_pad": c.num, "layer": f"{cap.side}.Cu", "far": d > bound_mm})
    rows.sort(key=lambda r: -r["distance_mm"])
    return {"bound_mm": bound_mm, "measured": len(rows),
            "far": [r["ref"] for r in rows if r["far"]],
            "unmeasured": sorted(unmeasured), "rows": rows}
