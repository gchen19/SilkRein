"""Connection-aware orientation chooser (EXPERIMENTAL, opt-in).

Component ORIENTATION in sch_gd is largely fixed/heuristic: ``solve_layout``
chooses body *centroids* with a force-directed solver, but each part keeps the
spec's ``rotation_deg`` (often 0) unless a Layer-2 template re-orients it. A
decoupling cap is therefore frequently emitted at rot 0 even when its consumer's
power pin sits to its *left* or *above* — so the cap's supply pad faces AWAY from
the pin it bypasses, and the supply net is then wired via a scattered power glyph
or a long detour that the downstream reroute/uncross gates burn effort on.

This module chooses each 2-pin passive's rotation FROM NET TOPOLOGY so its
dominant-net pin faces its connection partner:

  * a DECOUPLING cap: the supply pad points back toward the consumer's bypassed
    power pin (``-outward_axis``), the GND pad faces away (``+outward_axis``);
  * (general 2-pin part): the pad on its dominant net points toward the nearest
    partner pin on that net.

Quantized to {0, 90, 180, 270} (no mirror — ``PartSpec`` has no mirror field;
the existing pipeline is rotation-only). PURE function over geometry + nets: it
proposes ``{ref: rotation_deg}`` and never mutates. The caller (glue's
``connection_aware_orient`` lever) applies a proposal, re-serializes, re-scores,
and reverts any part whose orientation regresses the production score — the
pipeline's standard emit-and-score discipline. This is an orientation CHOOSER
validated by actually emitting & scoring, NOT a position predictor.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

from ...sch.geometry import pin_outward_unit, pin_world_position

_GRID_MM = 1.27
_ROTATIONS = (0.0, 90.0, 180.0, 270.0)


def _cardinal(ox: float, oy: float) -> tuple[float, float]:
    """Snap a vector to the nearest cardinal unit ``(±1,0)`` / ``(0,±1)``."""
    if abs(ox) >= abs(oy):
        return (1.0 if ox >= 0 else -1.0, 0.0)
    return (0.0, 1.0 if oy >= 0 else -1.0)


def rotation_pointing_pad_outward(
    part, lib_id: str, pad: str, want_outward: tuple[float, float], catalog,
) -> Optional[float]:
    """The rotation in {0,90,180,270} that makes ``pad``'s OUTWARD unit vector
    point along ``want_outward`` (a cardinal). For a 2-pin collinear passive
    exactly one rotation matches; ``None`` if the pin can't be resolved.

    Pure: trials a deep-copied placement and reads ``pin_outward_unit`` — the
    same primitive the rest of the pipeline uses, so a choice here renders
    identically downstream.
    """
    wx, wy = _cardinal(*want_outward)
    best: Optional[tuple[float, float]] = None  # (score, rot); higher score better
    for rot in _ROTATIONS:
        trial = replace(part, rotation_deg=rot)
        try:
            ox, oy = pin_outward_unit(trial, pad, catalog)
        except Exception:
            continue
        # dot product with the wanted cardinal; +1 = perfect alignment.
        score = ox * wx + oy * wy
        if best is None or score > best[0]:
            best = (score, rot)
    if best is None or best[0] <= 0.0:
        return None
    return best[1]


def choose_decap_rotation(
    cap_ref: str, parts: dict, catalog,
    *, outward_axis: tuple[float, float], supply_pad: str,
) -> Optional[float]:
    """Rotation that points ``cap_ref``'s supply pad back toward the consumer's
    bypassed power pin.

    ``outward_axis`` is the cardinal chip→cap direction (from
    ``glue._decoupler_outward_axes``): the consumer's power pin lies in the
    ``-outward_axis`` direction from the cap. So the supply pad should face
    ``-outward_axis`` (toward the chip pin) and the GND pad ``+outward_axis``
    (away, where the GND symbol/stub reads conventionally). ``None`` if it can't
    resolve (caller leaves the cap's current orientation untouched).
    """
    part = parts.get(cap_ref)
    if part is None:
        return None
    ox, oy = _cardinal(*outward_axis)
    want = (-ox, -oy)  # supply pad faces back toward the chip pin
    if want[1] > 0:
        # SR-2326: the consumer pin is BELOW the cap (world y grows down), so
        # pointing the supply pad at it would draw the cap upside down: GND
        # glyph on top, rail underneath. Rail-up / GND-down is the reading
        # convention every other actor keeps, so stand the cap rail-up instead.
        # Found on usb_front_end_c (C1 over U1's top VDD pin, C2 over U2's VBUS
        # pin); main shipped it on opamp_buffer / opamp_differentiator /
        # qspi_flash_quad, where a blind judge named the upside-down GND glyph.
        want = (0.0, -1.0)
    lib_id = part.symbol or ""
    return rotation_pointing_pad_outward(part, lib_id, str(supply_pad), want, catalog)


_RAIL_UP_SIDE_MM = 5.08   # SR-2352: supply pad this far off the consumer pin's column


def rail_up_side_shift(cap_ref: str, parts: dict, catalog, circuit,
                       *, hop: bool = False):
    """SR-2352: the ``at_mm`` that stands a rail-up decap BESIDE its consumer's
    top-edge supply pin instead of on the pin's column; ``None`` when no shift
    applies.

    A cap above a chip's top-edge pin, stood rail-up (``choose_decap_rotation``'s
    SR-2326 branch), has its supply pad on the far side of its own body from the
    pin. On the pin's column the wire between them has to loop round the cap:
    transimpedance_amp's Cvp drew a 40 mm V+ loop for a 14 mm gap. One step to
    the side, the same wire is an inverted L (pin up, across to the pad) and the
    GND pad hangs beside the chip's top edge. The shift goes away from the
    consumer's centre (the open side), to the right when the pin is centred.

    Only where a WIRE will join pad and pin: the supply net is just the cap and
    its consumer, or ``hop`` (``decap_power_hop``) wires a decap to its IC pin.
    A cap joined by labels gains nothing beside the column, and on
    usb_front_end_c (VBUS also reaches the jack) the step put C2's value text on
    its own GND stub."""
    part = parts.get(cap_ref)
    hit = None if part is None else _wired_top_edge_pin(
        cap_ref, parts, catalog, circuit, hop=hop)
    if hit is None:
        return None
    pin, spad, cx = hit
    if abs(spad[0] - pin[0]) > 0.5 or spad[1] >= pin[1]:
        return None   # already beside the column, or not above the pin
    side = 1.0 if pin[0] >= cx - 0.5 else -1.0
    dx = pin[0] + side * _RAIL_UP_SIDE_MM - spad[0]
    return (part.at_mm[0] + dx, part.at_mm[1])


def _wired_top_edge_pin(cap_ref, parts, catalog, circuit, *, hop):
    """``(consumer pin xy, cap supply-pad xy, consumer centre x)`` for a rail-up
    cap above its consumer's top-edge pin with a wire to come between them
    (see ``rail_up_side_shift``); ``None`` otherwise."""
    from ..layer2_templates.decoupler import _decoupler_outward_axes
    ax = _decoupler_outward_axes(parts, [cap_ref], circuit, catalog).get(cap_ref)
    if ax is None or _cardinal(ax[0], ax[1]) != (0.0, -1.0):
        return None   # only a cap ABOVE a top-edge pin
    consumer, pad = parts.get(ax[2]), ax[3]
    supply, wired = None, False
    for net in circuit.nets:
        if (ax[2], pad) in {(r, str(p)) for r, p in net.nodes}:
            supply = next((str(p) for r, p in net.nodes if r == cap_ref), None)
            wired = hop or {r for r, _ in net.nodes} == {cap_ref, ax[2]}
            break
    if consumer is None or supply is None or not wired:
        return None
    part = parts[cap_ref]
    try:
        up = _cardinal(*pin_outward_unit(part, supply, catalog)) == (0.0, -1.0)
        hit = (pin_world_position(consumer, pad, catalog),
               pin_world_position(part, supply, catalog), consumer.at_mm[0])
    except Exception:
        return None
    return hit if up else None   # only a cap stood rail-up


def _dominant_net_partner(
    ref: str, parts: dict, catalog, nets,
) -> Optional[tuple[str, tuple[float, float]]]:
    """For a generic 2-pin part, return ``(pad, want_outward)`` where ``pad`` is
    the part's pin on its dominant (lowest-fanout, non-GND-preferred) net and
    ``want_outward`` is the cardinal toward the nearest partner pin on that net.

    Used only for the optional generic-passive extension; decaps use the
    sharper consumer-pin rule above.
    """
    part = parts.get(ref)
    if part is None:
        return None
    # Find this part's pads per net, and the partner pins.
    my_pads: dict[str, list[str]] = {}
    for net in nets:
        for r, pad in net.nodes:
            if r == ref:
                my_pads.setdefault(net.name, []).append(str(pad))
    if not my_pads:
        return None
    # Prefer the lowest-fanout non-GND net (the "signal" partner is the most
    # geometrically meaningful to face); GND is a global rail.
    def _fanout(nm: str) -> int:
        for net in nets:
            if net.name == nm:
                return len(net.nodes)
        return 99
    cand = sorted(
        (nm for nm in my_pads),
        key=lambda nm: (nm.upper() == "GND", _fanout(nm), nm),
    )
    for nm in cand:
        pad = my_pads[nm][0]
        # nearest partner pin on this net
        cx, cy = part.at_mm
        best = None
        for net in nets:
            if net.name != nm:
                continue
            for r, p in net.nodes:
                if r == ref:
                    continue
                other = parts.get(r)
                if other is None:
                    continue
                try:
                    pw = pin_world_position(other, str(p), catalog)
                except Exception:
                    continue
                d = abs(pw[0] - cx) + abs(pw[1] - cy)
                if best is None or d < best[0]:
                    best = (d, pw)
        if best is None:
            continue
        _d, pw = best
        return (pad, _cardinal(pw[0] - cx, pw[1] - cy))
    return None


def choose_orientations(
    parts: dict,
    catalog,
    circuit,
    *,
    cap_outward: dict,
    cap_supply_pad: dict,
    extra_refs: Optional[set] = None,
) -> dict[str, float]:
    """Propose ``{ref: rotation_deg}`` for connection-aware orientation.

    ``cap_outward`` maps ``cap_ref → (ox, oy, consumer, pad)`` (from
    ``glue._decoupler_outward_axes``); ``cap_supply_pad`` maps ``cap_ref →
    supply_pad_number``. ``extra_refs`` (optional) names additional generic
    2-pin parts to orient toward their dominant-net partner.

    Returns ONLY refs whose proposed rotation DIFFERS from the current one and
    resolved cleanly — so the caller's emit-and-score gate evaluates a minimal
    set of changes. Pure: never mutates ``parts``.
    """
    out: dict[str, float] = {}
    for cap_ref, ax in cap_outward.items():
        part = parts.get(cap_ref)
        if part is None:
            continue
        supply_pad = cap_supply_pad.get(cap_ref)
        if supply_pad is None:
            continue
        rot = choose_decap_rotation(
            cap_ref, parts, catalog,
            outward_axis=(ax[0], ax[1]), supply_pad=supply_pad)
        if rot is None:
            continue
        if abs((rot % 360) - (part.rotation_deg % 360)) > 0.5:
            out[cap_ref] = rot
    nets = circuit.nets
    for ref in sorted(extra_refs or ()):
        if ref in out:
            continue
        part = parts.get(ref)
        if part is None:
            continue
        choice = _dominant_net_partner(ref, parts, catalog, nets)
        if choice is None:
            continue
        pad, want = choice
        rot = rotation_pointing_pad_outward(part, part.symbol or "", pad, want, catalog)
        if rot is None:
            continue
        if abs((rot % 360) - (part.rotation_deg % 360)) > 0.5:
            out[ref] = rot
    return out


# --- Phase 2: 2-pin orient helper + cap supply-pad map (moved from glue.py) ---
# Used by the stat_fanout placement lever (orient R / D toward the pin row) and
# the connection_aware_orient gate (which still lives in glue: it re-enters
# _run_once, so it stays a consumer of the glue core, not a leaf).

def _orient_two_pin(part, catalog, target_pad, want_dir) -> float:
    """Pick the rot in {0,90,180,270} that points ``target_pad`` of a 2-pin part
    along ``want_dir`` (a unit axis) the most, measured from the part center."""
    from dataclasses import replace as _replace
    best, best_sc = part.rotation_deg, -1e9
    for rot in (0.0, 90.0, 180.0, 270.0):
        cand = _replace(part, at_mm=(0.0, 0.0), rotation_deg=rot)
        try:
            w = pin_world_position(cand, str(target_pad), catalog)
        except Exception:
            continue
        sc = w[0] * want_dir[0] + w[1] * want_dir[1]
        if sc > best_sc:
            best_sc, best = sc, rot
    return best


def _cap_supply_pads(parts, cap_outward, circuit):
    """``{cap_ref: supply_pad}`` — the cap's OWN pad on the shared (non-GND) power
    net it bypasses. Derived from ``_shared_power_net`` so it matches the consumer
    resolution the outward axis used. Caps without a resolvable shared net are
    omitted (the chooser then skips them)."""
    from ...sch.placement.decoupler_snap import _shared_power_net
    out: dict[str, str] = {}
    for cap_ref, ax in cap_outward.items():
        consumer = ax[2]
        net = _shared_power_net(cap_ref, consumer, circuit.nets)
        if net is None:
            continue
        for (r, pad) in net.nodes:
            if r == cap_ref:
                out[cap_ref] = str(pad)
                break
    return out



def foreign_wire_pin_crossings(res, circuit, refs, supply_pads=None) -> int:
    """SR-2352: wires of ANOTHER net that cross one of ``refs``' pins, each pin
    measured as the segment from its tip to the part's centre (lead + body half).

    The orient gate's ``xnet`` counts wire-vs-wire crossings only, and no
    selection ruler prices a wire laid straight across a 2-pin part's lead:
    instrumentation_amp's rail-up Cvp shipped with the Rf1 feedback wire through
    its GND lead (a blind judge read it as feedback shorted to ground) at lex
    parity with main. On a cap's SUPPLY lead (``supply_pads``) a wire that ends
    short of the tip, arriving across the lead, counts too: opamp_sallen_key's
    side-stepped Cvp was nudged up after routing and its V+ wire met the lead
    half-way, the tip poking above the joint. (Not the GND lead: main ships a GND
    hook-up 1.27 mm in on signal_bus_crossing's Cdac, and its floor rows count on
    it.) The gate vetoes a re-orient that raises this count."""
    from .._util import _segs_cross
    n = 0
    for ref in refs:
        part = res.parts.get(ref)
        if part is None:
            continue
        for net in circuit.nets:
            for r, pad in net.nodes:
                if r != ref:
                    continue
                try:
                    tip = pin_world_position(part, str(pad), res.catalog)
                except Exception:
                    continue
                mid = str((supply_pads or {}).get(ref)) == str(pad)
                n += sum(1 for w in res.geometry.wires
                         if (w.net != net.name and _segs_cross(tip, part.at_mm, w.a, w.b))
                         or (mid and _meets_lead_midway(w, tip, part.at_mm)))
    return n


def _meets_lead_midway(w, tip, centre, eps: float = 0.05) -> bool:
    """SR-2352: wire ``w`` ends strictly inside the ``tip``→``centre`` lead and
    arrives ACROSS it (not along it: a stub drawn over its own lead is invisible
    and harmless — signal_bus_crossing's Cdac GND hook-up is one)."""
    from .._util import _on_seg
    along = (abs(w.a[0] - w.b[0]) < 1e-6) == (abs(tip[0] - centre[0]) < 1e-6)
    if along:
        return False
    for e in (w.a, w.b):
        if (_on_seg(e, tip, centre, tol=eps)
                and abs(e[0] - tip[0]) + abs(e[1] - tip[1]) > eps
                and abs(e[0] - centre[0]) + abs(e[1] - centre[1]) > eps):
            return True
    return False


def own_body_metric(passthru: dict):
    """The orient gate's caption veto, as a function ``res -> tuple`` to
    splat onto its metrics: ``(captions drawn over their own part,)`` when
    the build poses the feedback divider column, ``()`` otherwise.

    SR-3138: with the column standing, the gate's choice of which caps to turn
    changes, and on tps7h4012 a set it kept left R4's Value no slot but R4's
    own body. Every scorer lens exempts a caption over its own part, so none
    of the gate's six metrics saw it; the SR-599 rescue's caption guard (SR-2574)
    then declined the whole ``fb_divider`` rung for it. Counted here, an
    orientation set that draws MORE such captions than the gate's baseline is
    refused and the greedy drop looks for the subset that does not. It is
    scoped to ``fb_divider`` builds: elsewhere the metrics are the six they
    were, and the gate's choices are byte-identical. An unmeasurable build
    counts 0, like the overlay veto."""
    if not passthru.get("fb_divider"):
        return lambda res: ()
    from ..verification.legibility_floor import own_body_captions_of
    return lambda res: (own_body_captions_of(res) or 0,)
