"""BypassCapRail motif (Slice 2 of the bypass-cap rail placement pass) — OPT-IN.

Lays a consumer IC's bypass-cap banks (see ``sch_gd.bypass_bank``) as cap ROWS
hanging off horizontal supply rails OFFSET above the IC's pin band — the gold
``hand_wired`` pattern — instead of the default fan-along-the-pin-band that lets the
supply trunk weave the caps (the user-reported bq25622 cram). The motif OWNS the
supply nets (``handled_nets``) so Layer-1 never re-routes them; GND is left to the
generic power pass (it stubs each placed cap's GND pin downward).

Gated behind ``TemplateContext.use_bypass_rail`` (default False) → byte-identical
default path. V1 targets a single IC edge whose banks tap RIGHT-edge pins
(outward +X), the bq/dual_ldo shape. Oscillator load caps are excluded.
"""
from __future__ import annotations

import math
from dataclasses import replace

from ..bypass_bank import SOURCE_IC, detect_bypass_banks
from ..ir import LocalLayout, PinRef, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 1.27


def _snap(v: float) -> float:
    return round(v / _GRID) * _GRID


def _osc_caps(ctx) -> set:
    try:
        from ...sch.oscillator_template import detect_oscillator_motifs
        out = set()
        for m in detect_oscillator_motifs(ctx.circuit, ctx.catalog):
            out |= {m.cap_in_ref, m.cap_out_ref}
        return out
    except Exception:
        return set()


def _filter_caps(ctx) -> set:
    """SR-2021: the shunt caps of the first-order RC low-passes on this sheet.

    ``detect_bypass_banks`` is pure structure — one IC pin plus a cap to GND —
    and an ADC anti-alias filter's shunt cap (``AIN -> R -> pin``, ``C`` to GND
    at the pin) has exactly that shape. ``rc_lowpass`` runs LATER and re-places
    the cap beside its series R, but the bank row's rail and lead had already
    been drawn to where this motif put it and the net was claimed, so they
    shipped as a spur ending on nothing. rs485_node: both ADC inputs, one spur
    ending on the crystal's wire (ERC ``unconnected_wire_endpoint``). The
    filter node is a signal, not a rail: leave it to the motif that draws it.
    The same guard as ``_osc_caps``, for the same reason."""
    try:
        from .rc_lowpass import RcLowpassPrimitive
        return {m.meta["c_ref"] for m in RcLowpassPrimitive().detect(ctx)}
    except Exception:
        return set()


def bypass_rail_caps(ctx) -> set:
    """The caps this motif would OWN (for the generic-pass exclusion guards).
    Empty unless the motif is enabled AND a usable cluster exists."""
    if not getattr(ctx, "use_bypass_rail", False):
        return set()
    owned = set()
    for cl in _edge_clusters(ctx):
        owned |= cl["caps"]
        owned |= {pu[0] for pu in cl.get("pullups", [])}  # signal pull-ups too
    return owned


def _supply_gnd_pads(ctx, cap_ref, supply_net):
    """(supply_pad, gnd_pad) of ``cap_ref`` for ``supply_net`` from the netlist."""
    sp = gp = None
    for net in ctx.circuit.nets:
        for (r, pad) in net.nodes:
            if r != cap_ref:
                continue
            if net.name == supply_net:
                sp = str(pad)
            else:
                gp = str(pad)
    return sp, gp


def _r_pads(ctx, rref, sig_net, rail_net):
    """(signal_pad, rail_pad) of resistor ``rref``: the pad on ``sig_net`` (the IC
    signal net) and the pad on ``rail_net`` (the supply rail)."""
    sp = rp = None
    for net in ctx.circuit.nets:
        for (r, pad) in net.nodes:
            if r != rref:
                continue
            if net.name == sig_net:
                sp = str(pad)
            elif net.name == rail_net:
                rp = str(pad)
    return sp, rp


def _pullup_members(ctx, consumer):
    """Right-edge SIGNAL pull-ups / series resistors of ``consumer``: a 2-pin
    resistor whose IC-side net is a DEDICATED 2-ref point-to-point to a RIGHT-edge
    signal pin of ``consumer`` (the other pin on a power rail). These are the
    I2C-style pull-ups (bq25622 R1/R2 on SCL/SDA→+3V3) the cluster placer strands
    above the IC, so the bus then rakes the pin column. Returns
    ``[(ref, ic_pad, sig_net, rail_net, ic_pin_world), …]`` sorted by ref.

    A net that carries a THIRD component is a driver/divider, NOT a pin pull-up
    (e.g. bq25622 R3's STAT_DRV fans to D1 — left in its own LED motif)."""
    cpart = ctx.part_at.get(consumer)
    if cpart is None:
        return []
    nets = ctx.circuit.nets
    pin_counts: dict = {}
    for net in nets:
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
    out = []
    for net in nets:
        refs = {r for (r, _p) in net.nodes}
        if consumer not in refs or len(refs) != 2:
            continue
        other = next(r for r in refs if r != consumer)
        if not other.startswith("R") or pin_counts.get(other, 0) != 2:
            continue
        ic_pad = next((p for (r, p) in net.nodes if r == consumer), None)
        if ic_pad is None:
            continue
        pw = ctx.pin_world(consumer, ic_pad)
        if pw is None or pw[0] <= cpart.at_mm[0] + 1.0:
            continue  # not a right-edge pin
        rail_net = None
        for n2 in nets:
            if n2.name == net.name:
                continue
            if other in {r for (r, _p) in n2.nodes}:
                rail_net = n2.name
                break
        if rail_net is None:
            continue
        out.append((other, str(ic_pad), net.name, rail_net, pw))
    return sorted(out)


def _lead_wires(ic_pts, lead_x, rail_y, net):
    """The IC-pin lead(s) for one bank: each pin tip out to the shared ``lead_x``
    column, plus the vertical run joining that column to the rail.

    With ONE pin this is the V1 elbow, endpoint order included (byte-identical).
    With a pad GROUP (SR-838 case A) it becomes a COMB — a lead per tip and ONE
    trunk spanning the tips and the rail — so every pin the motif CLAIMS is
    actually drawn onto the rail. The tips' leads land mid-trunk, which bonds
    exactly like the cap stubs landing mid-rail.

    ⚠ The comb is a DRAWING contract, not a netlist rescue — don't "simplify" it
    back to one lead because the gates stay green. Sabotage-measured on
    mcu_quad_decoupling + lmr33630: wiring only the first pad leaves
    netlist==spec and ERC clean, because the power pass still stubs the undrawn
    supply pins and they rejoin by NAME. The reader is what breaks — the sheet
    then shows a rail bypassing pins it visibly does not touch — and a rail the
    power pass does NOT glyph has no such safety net at all.
    """
    iys = [_snap(p[1]) for p in ic_pts]
    out = [WireSeg(a=(_snap(p[0]), _snap(p[1])), b=(lead_x, _snap(p[1])), net=net)
           for p in ic_pts]
    if len(iys) == 1:
        if iys[0] != rail_y:
            out.append(WireSeg(a=(lead_x, iys[0]), b=(lead_x, rail_y), net=net))
    else:
        lo, hi = min(rail_y, *iys), max(rail_y, *iys)
        if lo != hi:
            out.append(WireSeg(a=(lead_x, lo), b=(lead_x, hi), net=net))
    return out


def _edge_clusters(ctx):
    """Group a consumer IC's bypass banks tapping the SAME side's pin band into one
    layout cluster. RIGHT-edge clusters (pin outward +X) are the default
    (bq/right-side shape). When ``ctx.bypass_rail_all_edges`` is set, LEFT-edge
    clusters (pin outward -X, e.g. dual_ldo's VIN/VDD input-side decaps) are
    ALSO laid out — the row simply mirrors in x (``edge_sign``). Each cluster dict
    carries ``edge_sign`` (+1 right / -1 left) and ``edge_pin_x`` (the pin coord
    furthest out along the edge). Returns dicts {consumer, banks, pins, caps,
    edge_pin_x, edge_sign, pullups}."""
    all_edges = bool(getattr(ctx, "bypass_rail_all_edges", False))
    osc = _osc_caps(ctx) | _filter_caps(ctx)
    # SR-838 case B: detection now also returns INDUCTOR-sourced banks (a buck's
    # passive-only output rail). This motif reasons about a consumer IC's body
    # edge — ``pin_world(consumer, ic_pad)`` vs the body centre below, and a
    # ``PinRef`` anchor further down — none of which means anything for a 2-pin
    # inductor. Filter them out HERE rather than in the detector, so the rails
    # stay visible to the placement work that will own them (slice 2) while this
    # motif's output stays byte-identical.
    banks = [b for b in detect_bypass_banks(
                 ctx.circuit, ctx.catalog,
                 multi_pin_consumer=bool(
                     getattr(ctx, "bypass_bank_multi_pin", False)))
             if b.source_kind == SOURCE_IC and not (set(b.cap_refs) & osc)]
    by_consumer: dict[str, list] = {}
    for b in banks:
        by_consumer.setdefault(b.consumer_ref, []).append(b)

    clusters = []
    for consumer, blist in by_consumer.items():
        cpart = ctx.part_at.get(consumer)
        if cpart is None:
            continue
        cx = cpart.at_mm[0]
        # Bucket each bank by which side of the body its supply pin tips sit on.
        # SR-838 case A: a bank may tap a GROUP of pins (``ic_pads``). The motif
        # CLAIMS the supply net (``handled_nets``), so it must be able to draw
        # every one of those pins — a group straddling two edges cannot be
        # served by one row without dragging a lead across the body, so the
        # bank is DECLINED here (detection still reports it; the row simply
        # isn't the right pose for it). Single-pad banks are the V1 case and
        # take the identical path.
        by_edge: dict[int, list] = {1: [], -1: []}
        for b in blist:
            pws = [ctx.pin_world(consumer, pad) for pad in b.ic_pads]
            if any(pw is None for pw in pws):
                continue
            if all(pw[0] > cx + 1.0 for pw in pws):   # tips clearly right of body
                by_edge[1].append((b, tuple(pws)))
            elif all_edges and all(pw[0] < cx - 1.0 for pw in pws):  # left (opt-in)
                by_edge[-1].append((b, tuple(pws)))
        for edge_sign, members in by_edge.items():
            if not members:
                continue
            # Only act on a multi-cap cram risk (≥2 caps total tapping this side) —
            # single isolated caps are left alone.
            if sum(len(b.cap_refs) for b, _ in members) < 2:
                continue
            caps = set()
            for b, _ in members:
                caps |= set(b.cap_refs)
            # Pull-ups are a right-edge-only concern (the SCL/SDA bus rake); the
            # left-edge row carries no signal pull-ups.
            pullups = _pullup_members(ctx, consumer) if edge_sign == 1 else []
            pin_xs = [pw[0] for _, pws in members for pw in pws] \
                + [pu[4][0] for pu in pullups]
            edge_pin_x = max(pin_xs) if edge_sign == 1 else min(pin_xs)
            clusters.append({"consumer": consumer,
                             "banks": [b for b, _ in members],
                             # net → the bank's pin tips, in ``ic_pads`` order
                             # (a 1-tuple for every V1 bank).
                             "pins": {b.supply_net: pws for b, pws in members},
                             "caps": caps, "edge_pin_x": edge_pin_x,
                             "edge_sign": edge_sign, "pullups": pullups})
    return clusters


def _row_start_mm(ctx, banks, column_reach: float = 0.0) -> float:
    """SR-2142: how far OUTWARD of the IC's pin tips a bank row starts.

    The row's first cap has the IC lead column on its inboard side, the rail
    above, its GND glyph below and a sibling 7.62 mm outboard, so the inboard
    side is the one place its Reference can go — and at the old fixed 6.35 mm
    it could not: the lead ran 2.54 mm past the tips and the cap body began
    4.32 mm past them, 1.78 mm apart, less than the caption clearance alone.
    tps61235's C2 then took the slot above (grazing its own rail stub) for its
    Reference and the only place left for ``22uF`` was its own body (SR-2142).

    Start the row where the first cap's inboard slot — ``PROP_CLEARANCE`` past
    the body edge, the longest member Reference wide, the padded lead column
    past that — is clear of the outermost lead (one column per bank, 1.27 mm
    apart): never less than the old 6.35 mm, rounded UP to the grid.
    """
    from ...sch.geometry import body_world_bbox
    from ...sch.text_layout import PROP_CLEARANCE
    lead_reach = 2.54 + max(0, len(banks) - 1) * 1.27 + 0.3   # outermost lead + wire pad
    refs = [c for b in banks for c in b.cap_refs]
    ref_w = max((len(r) for r in refs), default=2) * 1.27 * 0.85 + 0.3   # scorer text box
    half_w = 2.032   # Device:C plates
    for r in refs:
        part = ctx.part_at.get(r)
        if part is None:
            continue
        try:
            lib = ctx.symbol_of(r) or "Device:C"
            x0, _y0, x1, _y1 = body_world_bbox(
                replace(part, at_mm=(0.0, 0.0), rotation_deg=0.0), lib, ctx.catalog)
            half_w = (x1 - x0) / 2.0
        except Exception:
            pass
        break
    need = lead_reach + PROP_CLEARANCE + ref_w + half_w
    if column_reach > 0.0:
        # SR-2142: a feedback-divider column is about to stand inboard of the
        # row, and its captions go outboard. The first cap's inboard caption
        # (its Value as likely as its Reference: the column's VOUT run takes
        # the slot above) starts past them, and its body past that.
        cap_w = max((len(str(t)) for r in refs for t in (
            r, getattr(ctx.part_at.get(r), "value", "") or "")),
            default=2) * 1.27 * 0.85 + 0.3
        need = max(need, column_reach + cap_w + half_w)
    return max(6.35, math.ceil(need / _GRID - 1e-9) * _GRID)


class BypassCapRailPrimitive:
    name = "bypass_rail"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        if not getattr(ctx, "use_bypass_rail", False):
            return []
        out = []
        for cl in _edge_clusters(ctx):
            # The anchor is a PinRef, so it picks ONE pad regardless — the first
            # of the group (``ic_pads[0]`` == ``ic_pad``).
            out.append(Match(primitive_name=self.name,
                             anchor=PinRef(cl["consumer"], cl["banks"][0].ic_pads[0]),
                             member_refs=tuple(sorted(cl["caps"])),
                             meta={"cluster": cl}))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_world_position
        cl = match.meta["cluster"]
        # Gold horizontal-row model: each net is a ROW of rot-0 caps to the right of
        # the IC; a horizontal rail runs ABOVE the row (cap pin1→rail), GND hangs below
        # (generic power pass). Rows stack top→down (one net per band) so no rail spans
        # another net's caps. The IC-pin lead is staggered off the pin-tip column.
        CAP_PITCH = 7.62      # x-spacing between caps in a row (gold ≈ 3.56mm body gap)
        BAND_GAP = 5.08       # vertical gap between one row's GND and the next row's rail
        ex = cl.get("edge_sign", 1)                 # +1 = row right of IC, -1 = left (mirror)
        # process banks top→down by their IC pin's y (topmost supply pin first)
        banks = sorted(cl["banks"],
                       key=lambda b: min(p[1] for p in cl["pins"][b.supply_net]))
        # SR-2142: the row starts where its first cap's inboard side can hold that
        # cap's Reference past the lead column (was a fixed 6.35 mm).
        cur_top = _snap(min(p[1] for pws in cl["pins"].values() for p in pws) - 7.62)
        # ...and past a feedback-divider column about to stand inboard of it
        # (rail → GND glyph is 13.97 mm a band).
        from .fb_divider import inboard_column_reach_mm
        column_reach = inboard_column_reach_mm(
            ctx, cl["consumer"], ex, cl["edge_pin_x"],
            (cur_top, cur_top + 13.97 * len(banks)))
        cap_x0 = _snap(cl["edge_pin_x"]
                       + ex * _row_start_mm(ctx, banks, column_reach))
        placed, wires, handled = {}, [], set()
        for bi, b in enumerate(banks):
            ic_pts = cl["pins"][b.supply_net]
            ic = ic_pts[0]
            cap_y = _snap(cur_top + 5.08)            # caps one band below the running top
            sup_xs, sup_y, gnd_ys = [], None, []
            x = cap_x0
            for cap in b.cap_refs:
                sp, gp = _supply_gnd_pads(ctx, cap, b.supply_net)
                if sp is None:
                    continue
                part = ctx.part_at.get(cap)
                if part is None:
                    continue
                # orient so the SUPPLY pad is at TOP (toward the rail), GND at bottom.
                rot = 0.0 if sp == "1" else 180.0
                cap_at = (x, cap_y)
                trial = replace(part, at_mm=cap_at, rotation_deg=rot)
                sxy = pin_world_position(trial, sp, ctx.catalog)   # supply (top) pin
                gxy = pin_world_position(trial, gp, ctx.catalog)   # gnd (bottom) pin
                placed[cap] = (cap_at, rot)
                sup_xs.append(_snap(sxy[0]))
                sup_y = _snap(sxy[1])
                gnd_ys.append(_snap(gxy[1]))
                x = _snap(x + ex * CAP_PITCH)
            if not sup_xs:
                continue
            rail_y = _snap(sup_y - 2.54)             # rail 2 grid above the cap top pins
            lead_x = _snap(ic[0] + ex * (2.54 + bi * 1.27))  # staggered, off the pin-tip column
            # cap pin1 → rail (vertical stubs)
            if rail_y != sup_y:
                for sx in sup_xs:
                    wires.append(WireSeg(a=(sx, sup_y), b=(sx, rail_y), net=b.supply_net))
            # horizontal rail across the row (lead column ↔ furthest cap; min/max span
            # works whether the row extends right (+x) or left (-x))
            wires.append(WireSeg(a=(min(lead_x, *sup_xs), rail_y),
                                 b=(max(lead_x, *sup_xs), rail_y), net=b.supply_net))
            # lead: IC pin → out to lead_x → up/down to the rail. With a pad
            # GROUP (SR-838 case A) this becomes a COMB: one horizontal lead per
            # pin tip into the shared lead_x column, and ONE vertical trunk
            # spanning the tips and the rail, so every pin the motif CLAIMS is
            # actually drawn onto the rail. The tips' leads land mid-trunk,
            # which bonds exactly like the cap stubs landing mid-rail below.
            #
            # ⚠ The comb is a DRAWING contract, not a netlist rescue — don't
            # "simplify" it back to one lead because the gates stay green.
            # Sabotage-measured on mcu_quad_decoupling + lmr33630: wiring only
            # the first pad leaves netlist==spec and ERC clean, because the
            # power pass still stubs the undrawn supply pins and they rejoin by
            # NAME. The reader is what breaks — the sheet then shows a rail
            # bypassing pins it visibly does not touch — and a rail the power
            # pass does NOT glyph has no such safety net at all.
            wires.extend(_lead_wires(ic_pts, lead_x, rail_y, b.supply_net))
            handled.add(b.supply_net)
            cur_top = _snap(max(gnd_ys) + BAND_GAP)   # next row below this row's GND

        # --- signal pull-up row: the I2C / series pull-ups (bq25622 R1/R2 on
        #     SCL/SDA→+3V3), placed in a row BELOW the cap rows with their IC-side
        #     leads drawn RIGHT of the pin tips — so the SCL/SDA bus can NEVER rake
        #     the pin column (the default cluster placer stranded them above the IC,
        #     forcing the rake). The motif OWNS the signal nets (Layer-1 won't
        #     re-route them); the +3V3 rail is left to the generic power pass (like
        #     the caps' GND), which rails the now-collinear pull-up tops.
        row_y = _snap(cur_top + 5.08)
        x = cap_x0
        for (rref, ic_pad, sig_net, rail_net, pw) in cl.get("pullups", []):
            part = ctx.part_at.get(rref)
            if part is None:
                continue
            sig_pad, rail_pad = _r_pads(ctx, rref, sig_net, rail_net)
            if sig_pad is None or rail_pad is None:
                continue
            rot = 0.0 if rail_pad == "1" else 180.0   # rail pad UP, signal pad DOWN
            r_at = (x, row_y)
            trial = replace(part, at_mm=r_at, rotation_deg=rot)
            sxy = pin_world_position(trial, sig_pad, ctx.catalog)   # signal (bottom)
            placed[rref] = (r_at, rot)
            ix, iy = _snap(pw[0]), _snap(pw[1])
            sx, sy = _snap(sxy[0]), _snap(sxy[1])
            wires.append(WireSeg(a=(ix, iy), b=(sx, iy), net=sig_net))   # right of tips
            if iy != sy:
                wires.append(WireSeg(a=(sx, iy), b=(sx, sy), net=sig_net))
            handled.add(sig_net)
            x = _snap(x + CAP_PITCH)

        # drop any degenerate (zero-length) segments
        wires = [w for w in wires if w.a != w.b]
        return LocalLayout(placed_parts=placed, wires=wires,
                           handled_nets=frozenset(handled))


_bypass_rail: Primitive = register(BypassCapRailPrimitive())
