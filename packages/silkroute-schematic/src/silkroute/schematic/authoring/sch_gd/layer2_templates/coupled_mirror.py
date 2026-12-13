"""Coupled-system mirror (Scope E) — face two ICs that are one coupled pair.

The ``coupled_mirror`` lever: when two >=3-pin ICs are joined ONLY by a point-to-
point parallel bus, MIRROR the upstream IC so its bus pins face the downstream IC,
drop the series-R column in the gap, slide the upstream cluster adjacent, and re-
place the upstream decaps below the now-gap-facing power band. Extracted VERBATIM
from ``glue.py`` (Phase 2).

Import direction (one-directional, no cycle): the STRICT trigger
``_coupled_pair_for_mirror`` lives in layer3_judgment.detectors; everything else
resolves to ``_util`` / the production ``sch`` layer. Nothing here imports glue.
"""

from __future__ import annotations

from dataclasses import replace

from silkroute.core.authoring.pcb.spec_model import layout_group_of

from ...sch.geometry import pin_world_position
from ...sch.power_symbols import power_symbol_for
from .._util import _snap_grid
from ..layer3_judgment.detectors import _coupled_pair_for_mirror

# --- Scope E: coupled-system mirror (face two ICs that are one tight pair) -----
# When two >=3-pin ICs are joined ONLY by a point-to-point bus (>=2 nets, each a
# single pin of IC-A to a single pin of IC-B, optionally through ONE 2-pin series
# part, with NO third consumer, and CONSECUTIVE pins both ends) they are one
# coupled system. The default places them in separate clusters ~100 mm apart and
# exposes the bus as net labels; the gold treats them as a unit: faces them, MIRRORS
# the upstream IC so its bus pins point at the downstream IC, drops the R column in
# the gap, and wires the bus directly (no exposed labels). E3 falls out for free:
# once the bus nets are short (<= CROSS_CLUSTER_SHORT_MM) and clean, classify_net
# renders them as WIRES, not labels. See design/sch_gd_scope_E_*.
_COUPLED_R_GAP_MM = 30.48     # gap (mm) from an IC bus-pin tip to the series-R column —
# wide enough that (a) the R reference/value captions in the gap clear the IC bodies and
# (b) the two IC cluster boxes do NOT overlap past the cluster_bbox_overlap HARD once the
# upstream decap is re-placed on the (now gap-facing) power-pin row. The gold gives the gap
# this much breathing room; a tighter gap re-introduces the overlap HARD / a power-glyph
# overlay short (swept 20.3→35.6: 30.48 is the first fully-clean width).
_COUPLED_R_HALF_MM = 3.81     # Device:R pin half-length (horizontal at rot 90)
_COUPLED_R_PITCH_MM = 7.62    # vertical pitch (mm) between series resistors in the column —
# the R captions (Ref + Value) need ~6-8 mm of column height each, so the resistors are
# spread at this pitch (NOT the tight 2.54 mm IC-pin pitch) and the short bus hops L-jog
# from the IC pins to the R column (exactly the gold's slight fan-out).


def _apply_coupled_mirror(parts, circuit, catalog, *, diag=None) -> tuple:
    """E2 + E3: face + mirror a detected coupled pair. MIRRORS the upstream IC so
    its bus pins point at the downstream IC, lays the series-R column in the gap (in
    pin order, spread for caption clearance), slides the upstream cluster adjacent, and
    re-places the upstream decaps below the (now gap-facing) power band. Returns
    ``(merged_refs, placed_decaps, dn_decaps_placed)`` when applied, else
    ``(set(), set(), False)`` — the caller uses ``merged_refs`` to mark the pair's
    internal bus nets intra-cluster so classify_net WIRES them directly (E3: no
    exposed labels, ICs keep separate boxes), ``placed_decaps`` to exempt those caps
    from the downstream de-collision, and ``dn_decaps_placed`` (step 3b fired) to
    auto-enable ``power_glyph_refine`` — the re-placed downstream cap's rail glyph
    emits vertical on the top row and needs the relocation pass to re-pose it off
    the subsystem title (same pattern as ``connector_ic_compact``).

    The downstream IC is the placement anchor (kept where the solver/pin_anchor put
    it); only the upstream cluster + the R column move. Pure geometry over ``parts``;
    ``half[]`` is recomputed for the mirrored IC by the caller from the new pins."""
    pair = _coupled_pair_for_mirror(circuit, parts)
    if pair is None:
        return (set(), set(), False)
    upstream, downstream, ordered = pair
    if upstream not in parts or downstream not in parts:
        return (set(), set(), False)
    dn = parts[downstream]

    # 1. Series-R column: each R horizontal (rot 90), in pin order, centered on the
    #    downstream bus's MIDLINE and spread at _COUPLED_R_PITCH_MM (so the captions
    #    clear). Its RIGHT pin sits _COUPLED_R_GAP_MM left of the downstream bus-pin
    #    tip. x is the SAME for every R (a tidy column); the short R<->IC hops L-jog.
    try:
        dn_tip_x = pin_world_position(dn, str(ordered[0][2]), catalog)[0]
        dn_ys = [pin_world_position(dn, str(o[2]), catalog)[1] for o in ordered]
    except Exception:
        return (set(), set(), False)
    bus_mid_y = (min(dn_ys) + max(dn_ys)) / 2.0
    r_center_x = dn_tip_x - _COUPLED_R_GAP_MM - _COUPLED_R_HALF_MM
    r_refs = [o[1] for o in ordered if o[1] is not None and o[1] in parts]
    n_r = len(r_refs)
    # Lay each series-R ON its net's downstream pin-y so the bus runs perfectly
    # STRAIGHT (U1.pin.y == R.y == U2.pin.y, since the mirror y-aligns the pair) — no
    # R<->IC jog, hence no inter-net crossing. When the bus pins are closer than the
    # caption pitch (a 2-net diff pair on adjacent pins), the captions crowd (a SOFT/
    # COSMETIC trade the override gate tolerates) but the bus is crossing-free; the
    # earlier fixed-pitch SPREAD put R1 above and R2 below BOTH 2.54 mm-apart pins,
    # forcing the cross. The de-crowd pass handles wider buses' caption spread.
    top_y = bus_mid_y - (n_r - 1) * _COUPLED_R_PITCH_MM / 2.0
    pin_span = (max(dn_ys) - min(dn_ys)) if len(dn_ys) > 1 else 0.0
    # Restrict the straight bus to the 2-net pair whose spread STRADDLES both pins
    # (R1 above + R2 below the close pin band → forced cross). A wider bus (signal_bus,
    # 4 nets) keeps the monotonic spread, which is already crossing-free — leave it
    # byte-identical (anti-Goodhart: don't move a shipped positive).
    straight = n_r == 2 and pin_span < (n_r - 1) * _COUPLED_R_PITCH_MM
    ri = 0
    for idx, (up_pin, R, dn_pin) in enumerate(ordered):
        if R is None or R not in parts:
            continue
        # straight bus: R on its own net's pin-y; else the legacy tidy spread column
        r_y = dn_ys[idx] if straight else (top_y + ri * _COUPLED_R_PITCH_MM)
        ri += 1
        parts[R] = replace(parts[R], at_mm=(_snap_grid(r_center_x), _snap_grid(r_y)),
                           rotation_deg=90.0, mirror=None)
    has_r = n_r > 0
    r_left_tip_x = (r_center_x - _COUPLED_R_HALF_MM) if has_r else dn_tip_x

    # 2. Mirror the upstream IC (bus pins -> right) and slide it so its first bus pin
    #    lands _COUPLED_R_GAP_MM left of the R column (or the downstream pins if no R),
    #    y-aligned with the downstream's first bus pin → a parallel, straight bus.
    up = parts[upstream]
    old_at = up.at_mm
    up_m = replace(up, mirror="y", rotation_deg=0.0)
    first_up_pin = ordered[0][0]
    try:
        off = pin_world_position(replace(up_m, at_mm=(0.0, 0.0)), str(first_up_pin), catalog)
        target_y = pin_world_position(dn, str(ordered[0][2]), catalog)[1]
    except Exception:
        return (set(), set(), False)
    target_x = r_left_tip_x - _COUPLED_R_GAP_MM
    new_up_x = _snap_grid(target_x - off[0])
    new_up_y = _snap_grid(target_y - off[1])
    parts[upstream] = replace(up_m, at_mm=(new_up_x, new_up_y))

    # 3. Re-place the upstream cluster's decaps BELOW the IC's NEW (mirrored) power-pin
    #    band, in the gap. Mirroring flipped the IC's VCC/GND pins to the gap side; a
    #    decap left on the IC's OLD side ends up across the body from its bypassed pin,
    #    so the power router can't reach it and the pin strands (ERC pin_not_connected).
    #    Placing the decap BELOW the power pins (clear of the bus rows, in the gap) lets
    #    the power router give each power pin its OWN local glyph (the gold layout) and
    #    rail the cap cleanly, while keeping the cap on/near the IC so the cluster box
    #    stays tight. The cap's bypassed pin = a net it shares with the upstream IC.
    up_sub = layout_group_of(up)
    up_new = parts[upstream]
    from ...sch.placement.decoupler_snap import _looks_like_decoupler
    up_pin_on_net: dict = {}
    up_power_pin_ys: list = []
    for net in circuit.nets:
        for r, pad in net.nodes:
            if r == upstream:
                up_pin_on_net.setdefault(net.name, str(pad))
                if power_symbol_for(net.name):
                    try:
                        up_power_pin_ys.append(pin_world_position(up_new, str(pad), catalog)[1])
                    except Exception:
                        pass
    # Place the cap on the side of the power-pin band AWAY from the bus rows, so its
    # power stub never crosses the (now gap-facing) bus. When the power band sits ABOVE
    # the bus (diff_pair: VCC/GND on pins 1-2, the 3-4 bus below) the cap goes ABOVE the
    # band; when the band sits below the bus (signal_bus: bus on the top pins) the cap
    # goes BELOW — the legacy placement, so signal_bus stays byte-identical.
    up_bus_ys = []
    for o in ordered:
        try:
            up_bus_ys.append(pin_world_position(up_new, str(o[0]), catalog)[1])
        except Exception:
            pass
    power_above_bus = bool(
        up_power_pin_ys and up_bus_ys
        and sum(up_power_pin_ys) / len(up_power_pin_ys)
        < sum(up_bus_ys) / len(up_bus_ys))
    if up_power_pin_ys:
        decap_y = ((min(up_power_pin_ys) - 8.89) if power_above_bus
                   else (max(up_power_pin_ys) + 8.89))
    else:
        decap_y = up_new.at_mm[1] + 8.89
    try:
        up_pin_x = pin_world_position(up_new, str(ordered[0][0]), catalog)[0]
    except Exception:
        up_pin_x = up_new.at_mm[0] + 5.08
    ndecap = 0
    placed_decaps: set = set()
    for r in sorted(parts):
        if r == upstream or r == downstream or any(r == o[1] for o in ordered):
            continue
        p = parts[r]
        same_cluster = (up_sub is not None and layout_group_of(p) == up_sub)
        if not (same_cluster and _looks_like_decoupler(r, circuit.nets)):
            continue
        # Place the cap clear of the power-pin band on its bus-free side; orient it so a
        # pad faces the pins (rot 270 when the cap is BELOW the band — pad up; rot 90 when
        # ABOVE — pad down) so the power GLYPH lands on the far side from the band/title,
        # not poking back into the subsystem-box title. Stack siblings rightward.
        cx = up_pin_x + ndecap * 5.08
        cy = decap_y
        ndecap += 1
        parts[r] = replace(p, at_mm=(_snap_grid(cx), _snap_grid(cy)),
                           rotation_deg=(90.0 if power_above_bus else 270.0), mirror=None)
        placed_decaps.add(r)

    # 3b. Re-place the DOWNSTREAM cluster's decaps the same way — but ONLY when the
    #     downstream power band sits ABOVE the bus rows (the diff_pair shape). There
    #     the coupled bus rows fence the strip below the power pins: generic placement
    #     drops the cap between the IC's GND row and the bus wires, a slot too tight
    #     for ANY clean power-glyph pose (the glyph placer's reverse-outward backstop
    #     then hangs the glyph body back over its own stub — diff_pair_mirror's two
    #     wire_through_own_power_body HARDs, #111b). The cap belongs ABOVE the band,
    #     mirroring the upstream decap row. When the band sits BELOW the bus
    #     (signal_bus) the legacy spot is already on the bus-free side — leave it
    #     byte-identical (anti-Goodhart: don't move a shipped positive).
    dn_sub = layout_group_of(dn)
    dn_power_pin_ys: list = []
    for net in circuit.nets:
        for r, pad in net.nodes:
            if r == downstream and power_symbol_for(net.name):
                try:
                    dn_power_pin_ys.append(pin_world_position(dn, str(pad), catalog)[1])
                except Exception:
                    pass
    dn_power_above_bus = bool(
        dn_power_pin_ys
        and sum(dn_power_pin_ys) / len(dn_power_pin_ys) < bus_mid_y)
    ndecap_dn_placed = False
    if dn_power_above_bus:
        # 6.35 (not the upstream row's 8.89): the rail glyph on this row emits
        # VERTICAL (rotation_for_outward keeps lateral pins conventional), so at
        # 8.89 its upward text reaches the subsystem title strip
        # (label_over_annotation HARD); 6.35 keeps the glyph text below the strip
        # while the row still clears the pin band by 2.5 grid.
        dn_decap_y = min(dn_power_pin_ys) - 6.35
        ndecap_dn = 0
        for r in sorted(parts):
            if r == upstream or r == downstream or any(r == o[1] for o in ordered):
                continue
            p = parts[r]
            same_cluster = (dn_sub is not None and layout_group_of(p) == dn_sub)
            if not (same_cluster and _looks_like_decoupler(r, circuit.nets)):
                continue
            # Downstream pins face LEFT (toward the gap), so the body column is
            # RIGHT of the pin tips and the pin-stub band (tip→body) is a no-wire
            # strip: any vertical run inside it rakes a stub (wire_over_pin_stub).
            # rot 270 puts pad 1 (the rail pad) on the cap's RIGHT at exactly the
            # pin-tip x — its drop lands dead-on the top pin, never entering the
            # band — and pad 2 outboard-LEFT (7.62 mm clear), whose drop descends
            # in open gap space and approaches its pin along the row from outside
            # the tip. Mirrors the upstream row's outboard-glyph arrangement.
            cx = dn_tip_x - 3.81 - ndecap_dn * 5.08
            ndecap_dn += 1
            parts[r] = replace(p, at_mm=(_snap_grid(cx), _snap_grid(dn_decap_y)),
                               rotation_deg=270.0, mirror=None)
            placed_decaps.add(r)
            ndecap_dn_placed = True

    if diag is not None:
        diag.record(component="grouping", subject=upstream, decision="mirrored",
                    rule="coupled_mirror",
                    rationale=f"faced {upstream}<->{downstream} coupled bus "
                              f"({len(ordered)} nets); mirror y + R column in gap")
    # The merged-system ref set: the two ICs + the series-R column. A bus net whose
    # refs are all in here is INTERNAL to the merged pair (E3) — the wire/label
    # classifier must NOT treat it as cross-cluster (the two ICs keep their separate
    # subsystem boxes, but their direct bus is wired, not labeled). ``placed_decaps``
    # are the upstream decaps this pass positioned cleanly below the mirrored power
    # band — the downstream decap de-collision/eviction must NOT re-place them (it would
    # shove the cap back against the now-gap-facing power pin and strand it, ERC
    # pin_not_connected). Both returned to _run_once.
    merged = {upstream, downstream} | {o[1] for o in ordered if o[1] is not None}
    return (merged, placed_decaps, ndecap_dn_placed)
