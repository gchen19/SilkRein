"""Two-phase fanout — the architecture the user asked for (motif synthesis decoupled from
placement).

PHASE 1 — MOTIF SYNTHESIS.  Each sub-circuit (decap, pull, divider, LED indicator, ...) is a
``synth_*`` function that draws a CLEAN, conventional block at a given attach-port world point,
GRAVITY-LOCKED (a decap's GND glyph always points global-down; a pull's rail glyph always points
global-up), and returns a ``MotifBlock`` describing where its port is, how far the body reaches,
and how wide it is.  The block is correct + legible in ISOLATION and knows nothing about where it
will sit.

PHASE 2 — FANOUT PLACEMENT.  ``fanout_place`` sees only each block's (port, reach, half-width,
gravity) — never its internals.  It packs the blocks into the open area around the IC by the pin's
EDGE and near-CORNER, never rotating a block out of its gravity lock (move the body, keep the
orientation), and routes ONE wire port -> IC pin.  This is the clean replacement for edge_fan's
shared-column + channel-nesting tangle: collisions are block-vs-block bbox packing, legs are one
L each.

Generalises to all four sides: a LEFT/RIGHT-edge block fans straight out (its gravity axis is
perpendicular to the outward axis, so the cap stands vertical and wires across); a TOP/BOTTOM-edge
block fans toward its near CORNER (the gravity axis is parallel to outward, so the block sits beside
the corner and the leg L's around) — the user's "top and bottom fan out left and right".
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable

from kicad_mcp.authoring.sch.geometry import (
    pin_world_position, pin_outward_unit, body_world_bbox)
from kicad_mcp.authoring.sch_gd._util import _lib_id
from kicad_mcp.authoring.sch_gd.ir import WireSeg, PowerSym
from motifs import _snap, _snap_pt, _perp, rail_marker


# -------------------------------------------------------------------------------------------------
# The block contract
# -------------------------------------------------------------------------------------------------
@dataclass
class MotifBlock:
    """A synthesized sub-circuit ready to be placed + wired. ``grav`` is the gravity-lock: the
    body grows from the port along +Y (down, ``grav=+1``: a decap with GND below) or -Y (up,
    ``grav=-1``: a pull with the rail above). The placer never rotates this away."""
    refs: list
    kind: str
    ports: list                 # [(net, world_xy, ic_pin), ...] — each PAD that wires to an IC pin.
                                #   single-port (decap/pull) has one; a divider has TWO (mid + top);
                                #   rail/GND ends bind by a glyph and are NOT ports.
    reach: float                # body extent from the anchor port along the gravity axis (mm)
    grav: int                   # +1 body grows DOWN from anchor, -1 grows UP
    gnd_glyphs: list = None     # GND power-syms this block emitted (for the GND-down invariant check)


# -------------------------------------------------------------------------------------------------
# Phase 1 — motif synthesis (each draws a clean block at a port world-point, gravity-locked)
# -------------------------------------------------------------------------------------------------
def _vertical_2pin(parts, cat, ref, port_world, *, port_pad, body_grav):
    """Stand a 2-pin part vertically with its ``port_pad`` EXACTLY at ``port_world`` and the other
    pad one body-length away along the gravity axis (``body_grav`` = +1 below / -1 above). Picks the
    base rotation that makes the part vertical (a Device:LED is horizontal at rot 0, so it needs 90),
    then re-centres so the port pad lands precisely (so the placer's L-wire touches copper). Returns
    (port_pad_world, other_pad_world)."""
    px, py = _snap_pt(port_world)
    nums = [str(n) for n in cat.pin_numbers(_lib_id(parts[ref]))]
    other = next(n for n in nums if n != str(port_pad))
    parts[ref] = replace(parts[ref], at_mm=(px, py), rotation_deg=0.0)
    a0, b0 = pin_world_position(parts[ref], str(port_pad), cat), pin_world_position(parts[ref], other, cat)
    base = 0.0 if abs(a0[1] - b0[1]) >= abs(a0[0] - b0[0]) else 90.0  # rotate so pads separate in Y

    def place(rot):
        parts[ref] = replace(parts[ref], at_mm=(px, py), rotation_deg=rot)
        cur = pin_world_position(parts[ref], str(port_pad), cat)      # where the port pad landed
        center = _snap_pt((2 * px - cur[0], 2 * py - cur[1]))         # shift so it lands at (px,py)
        parts[ref] = replace(parts[ref], at_mm=center, rotation_deg=rot)

    place(base)
    pw = lambda n: _snap_pt(pin_world_position(parts[ref], str(n), cat))
    if (pw(other)[1] - py) * body_grav < 0:                          # other pad on the wrong side
        place((base + 180.0) % 360.0)
    return pw(port_pad), pw(other)


def synth_decap(geom, parts, cat, *, ref, power_net, gnd_net, anchor_pin, port_world,
                port_pad="1") -> MotifBlock:
    """A decoupling cap: port pad on the power net AT ``port_world`` (wired to the IC power pin by
    the placer), GND pad below with a GND glyph pointing DOWN. A named-rail port also carries a rail
    glyph so the power net binds by name across all its decaps. Gravity-locked grav=+1."""
    port, gnd = _vertical_2pin(parts, cat, ref, port_world, port_pad=port_pad, body_grav=+1)
    geom.part_poses[ref] = (parts[ref].at_mm, parts[ref].rotation_deg)
    g = PowerSym(at=gnd, net=gnd_net, outward=(0.0, 1.0))            # GND DOWN (the invariant)
    geom.power_symbols.append(g)
    if not _is_local_autonet(power_net):
        rail_marker(geom, _snap_pt((port[0], port[1] - 2.54)), power_net, (0.0, -1.0))
        geom.wires.append(WireSeg(a=port, b=_snap_pt((port[0], port[1] - 2.54)), net=power_net))
    return MotifBlock([ref], "decap", ports=[(power_net, port, anchor_pin)],
                      reach=abs(gnd[1] - port[1]) + 2.54, grav=+1, gnd_glyphs=[g])


def _bond_edge_pins(geom, ic, cat, pins, net, *, lead=2.54):
    """Bond a set of same-edge IC rail pins into ONE named node: a short stub off each pin to a
    common edge-bus (perpendicular to the pins' outward direction), the stubs joined, with ONE rail
    marker one grid beyond the end stub.

    Used by a NAMED-rail decap bank whose caps moved to a remote comb: the bare anchor pins (u5's
    IN1 2/3 + IN2 4 on +5V) would otherwise each get a separate ``bind_rail_remnants`` glyph, and N
    adjacent same-net glyphs chain-cluster into a ``dense_anchor_cluster`` HARD. One edge-bus + one
    marker is how a doubled input pin is actually drawn, and it marks the pins BOUND so
    ``bind_rail_remnants`` skips them."""
    pts = [_snap_pt(pin_world_position(ic, p, cat)) for p in pins]
    o = pin_outward_unit(ic, pins[0], cat)
    stubs = []
    for T in pts:
        s = _snap_pt((T[0] + o[0] * lead, T[1] + o[1] * lead))
        if s != T:
            geom.wires.append(WireSeg(a=T, b=s, net=net))
        stubs.append(s)
    stubs.sort(key=lambda p: p[1] if o[0] != 0 else p[0])   # vertical bus on a side edge, else horizontal
    for a, b in zip(stubs, stubs[1:]):
        geom.wires.append(WireSeg(a=a, b=b, net=net))
    end = stubs[0]
    rm = _snap_pt((end[0] + o[0] * lead, end[1] + o[1] * lead))   # marker one grid beyond the end stub
    geom.wires.append(WireSeg(a=end, b=rm, net=net))
    rail_marker(geom, rm, net, o)
    return stubs


def synth_decap_array(geom, parts, cat, ic_ref, *, refs, power_net, gnd_net, anchor_pins,
                      origin, port_pads=None, pitch=7.62) -> MotifBlock:
    """A PARALLEL ARRAY ('bank') of decoupling caps on ONE NAMED rail — the clean comb that replaces
    N separately-fanned decaps (the user's note on u5's +5V staircase). N caps stand vertical SIDE BY
    SIDE (``pitch`` apart, wide enough that the value text doesn't collide) from ``origin``: rail pads
    (tops) join ONE horizontal RAIL BUS with a single rail marker, GND pads join ONE bottom GND BUS
    with a single GND glyph DOWN. The bank ties into the rail's PARTITION by a real leg from the bus
    to the NEAREST anchor IC pin (NOT pure name-bind — that lost u2's unnamed +VSYS buck output); the
    rail's OTHER IC pins bind by name (``bind_rail_remnants`` glyphs them). Port-less (the tie-leg is
    internal), so the placer draws it without per-cap legs."""
    ic = parts[ic_ref]
    ox, oy = _snap_pt(origin)
    refs = list(refs)
    port_pads = port_pads or ["1"] * len(refs)
    rail_pads, gnd_pads = [], []
    for i, (ref, pad) in enumerate(zip(refs, port_pads)):
        port, gnd = _vertical_2pin(parts, cat, ref, (ox + i * pitch, oy), port_pad=pad, body_grav=+1)
        geom.part_poses[ref] = (parts[ref].at_mm, parts[ref].rotation_deg)
        rail_pads.append(port)
        gnd_pads.append(gnd)
    xs = [p[0] for p in rail_pads]
    rail_y = min(p[1] for p in rail_pads) - 2.54                     # rail bus one grid above the tops
    gnd_y = max(p[1] for p in gnd_pads) + 2.54                       # GND bus one grid below the bottoms
    for bus_y, pads, net in ((rail_y, rail_pads, power_net), (gnd_y, gnd_pads, gnd_net)):
        # Bus as SEGMENTS between consecutive taps (NOT one min->max wire): each cap pad then sits at a
        # shared wire ENDPOINT, so the in-process union-find (oracle's netlist pre-filter, endpoint-only)
        # traces the whole comb. A single bus wire leaves the MIDDLE caps tapping mid-segment T-junctions
        # the pre-filter can't follow — it wrongly read u5's 4-cap +5V comb as a split net and the oracle
        # rejected it (kicad-cli handled the T's, so it was a false positive). 2-cap banks are byte-id
        # (one segment == min->max). Stubs tie each pad up/down to its tap point.
        taps = [_snap_pt((x, bus_y)) for x in sorted(set(p[0] for p in pads))]
        for a, b in zip(taps, taps[1:]):
            geom.wires.append(WireSeg(a=a, b=b, net=net))
        for p in pads:
            geom.wires.append(WireSeg(a=p, b=_snap_pt((p[0], bus_y)), net=net))
    # Rail marker + GND glyph each ONE GRID OFF the bus on a short vertical stub (synth_decap
    # convention) — NOT on the bus line itself, where the bus/tie/pad-stubs converge and a glyph in
    # the middle of that junction reads as a wire-across-glyph (issue SR-79: the comb's own glyph grazes).
    # Named rail → a by-name rail marker (also binds the rail's OTHER IC pins). A SHARED AUTONET (the
    # co-pin C2/C3 PMID bank) has no meaningful name and no other pins — its only binding is the
    # geometric tie-leg below — so drawing the autonet label would be ugly + redundant; skip it.
    if not _is_local_autonet(power_net):
        rm_at = _snap_pt((min(xs), rail_y - 2.54))
        rail_marker(geom, rm_at, power_net, (0.0, -1.0))
        geom.wires.append(WireSeg(a=_snap_pt((min(xs), rail_y)), b=rm_at, net=power_net))
    g = PowerSym(at=_snap_pt((max(xs), gnd_y)), net=gnd_net, outward=(0.0, 1.0))    # ONE GND glyph DOWN
    geom.power_symbols.append(g)
    # TIE the bank into the rail partition. A NAMED rail already merges by name — the bank's rail
    # marker (above) names the comb +5V, and bind_rail_remnants glyphs EVERY bare IC rail pin (IN1/
    # IN2) with the same name, so a geometric leg is redundant AND harmful: on u5's crowded left edge
    # the single tie-leg from a far-outboard comb to the nearest IN pin can't reach without crossing
    # C19.1 (+3V0) and overlapping foreign wires (3 lethals — issue SR-79 R1, the leg the 2-D router
    # still couldn't dodge). So tie ONLY an AUTONET bank (the co-pin C2/C3 PMID comb), whose nameless
    # rail has no by-name binding and whose group is co-pin (one short, clean leg). Named rails skip
    # the leg and bind by name — the standard decoupling-cap idiom (you label decaps, not wire each
    # to the pin).
    if _is_local_autonet(power_net):
        bus_end = _snap_pt((min(xs), rail_y))
        near = min(anchor_pins, key=lambda pn: (pin_world_position(ic, str(pn), cat)[0] - bus_end[0]) ** 2
                   + (pin_world_position(ic, str(pn), cat)[1] - bus_end[1]) ** 2)
        pT = pin_world_position(ic, str(near), cat)
        o = pin_outward_unit(ic, str(near), cat)
        boxes, pin_pts, wire_obs = _route_obstacles(geom, parts, cat, exclude_refs=refs, net=power_net)
        path = _route_leg_2d(pT, bus_end, outward=o, boxes=boxes, pins=pin_pts, wires=wire_obs)
        _emit_path(geom, path, power_net)
    else:
        # Named rail: bond the bank's bare anchor IC pins with one edge-bus + one marker (instead of
        # the per-pin bind_rail_remnants glyphs that chain-cluster on a multi-IN-pin rail). Only the
        # pins on the dominant edge (the anchors' shared outward) — a stray pin on another edge keeps
        # its own remnant glyph.
        o0 = pin_outward_unit(ic, str(anchor_pins[0]), cat)
        edge_pins = sorted({str(p) for p in anchor_pins
                            if pin_outward_unit(ic, str(p), cat) == o0}, key=lambda p: int(p))
        if edge_pins:
            _bond_edge_pins(geom, ic, cat, edge_pins, power_net)
    return MotifBlock(refs, "decap_array", ports=[], reach=0.0, grav=+1, gnd_glyphs=[g])


def synth_pull(geom, parts, cat, *, ref, rail_net, sig_net, anchor_pin, port_world,
               sig_pad="2") -> MotifBlock:
    """A pull resistor. PULL-UP (rail = a VCC rail): signal pad at ``port_world``, rail pad ABOVE
    with a rail glyph UP (grav=-1). PULL-DOWN (rail = GND): signal pad at ``port_world``, GND pad
    BELOW with a GND glyph DOWN (grav=+1) — same motif, polarity from the rail net."""
    is_pd = _is_gnd(rail_net)
    grav = +1 if is_pd else -1                  # pull-down grows toward GND (down); pull-up toward VCC (up)
    port, far = _vertical_2pin(parts, cat, ref, port_world, port_pad=sig_pad, body_grav=grav)
    geom.part_poses[ref] = (parts[ref].at_mm, parts[ref].rotation_deg)
    gnd_glyphs = []
    if is_pd:
        g = PowerSym(at=far, net=rail_net, outward=(0.0, 1.0))      # GND DOWN
        geom.power_symbols.append(g)
        gnd_glyphs = [g]
    else:
        rail_marker(geom, _snap_pt((far[0], far[1] - 2.54)), rail_net, (0.0, -1.0))   # rail up
        geom.wires.append(WireSeg(a=far, b=_snap_pt((far[0], far[1] - 2.54)), net=rail_net))
    return MotifBlock([ref], "pull", ports=[(sig_net, port, anchor_pin)],
                      reach=abs(far[1] - port[1]) + 5.08, grav=grav, gnd_glyphs=gnd_glyphs)


def synth_fb_divider(geom, parts, cat, *, rtop, rbot, top_net, mid_net, gnd_net,
                     anchor_pin, top_pin, port_world, rtop_mid_pad="2", rbot_mid_pad="1") -> MotifBlock:
    """A feedback voltage divider — the MULTI-PORT case. A vertical 2-R stack, gravity-locked:

        top_net ── Rtop ──┬── (mid tap = ANCHOR port, here) ──┐
                          │                                   Rbot ── GND (glyph DOWN)
        the mid tap wires to the IC OUTPUT pin (``anchor_pin``); the top tap wires to the IC's
        sampled pin (``top_pin``). TWO ports, one GND glyph. ``port_world`` = the mid tap (the anchor
        the placer positioned off ``anchor_pin``).

    Pad-aware: ``rtop_mid_pad`` / ``rbot_mid_pad`` are the R pads that sit on the shared mid node
    (the others carry top_net / GND), so the (ref,pin)-keyed netlist lands regardless of pad order.
    """
    mid = _snap_pt(port_world)
    # Rtop: its mid pad AT the junction, body grows UP → the other pad (top_net) above.
    rt_mid, rt_top = _vertical_2pin(parts, cat, rtop, mid, port_pad=rtop_mid_pad, body_grav=-1)
    geom.part_poses[rtop] = (parts[rtop].at_mm, parts[rtop].rotation_deg)
    # Rbot: its mid pad AT the junction, body grows DOWN → the other pad (GND) below.
    rb_mid, rb_gnd = _vertical_2pin(parts, cat, rbot, mid, port_pad=rbot_mid_pad, body_grav=+1)
    geom.part_poses[rbot] = (parts[rbot].at_mm, parts[rbot].rotation_deg)
    # top_net stub + rail/by-name marker above Rtop; GND glyph below Rbot (DOWN, the invariant).
    if not _is_local_autonet(top_net):
        rail_marker(geom, _snap_pt((rt_top[0], rt_top[1] - 2.54)), top_net, (0.0, -1.0))
        geom.wires.append(WireSeg(a=rt_top, b=_snap_pt((rt_top[0], rt_top[1] - 2.54)), net=top_net))
    g = PowerSym(at=rb_gnd, net=gnd_net, outward=(0.0, 1.0))         # GND DOWN
    geom.power_symbols.append(g)
    reach = abs(rb_gnd[1] - mid[1]) + 2.54
    return MotifBlock([rtop, rbot], "fb_divider",
                      ports=[(mid_net, rt_mid, anchor_pin), (top_net, rt_top, top_pin)],
                      reach=reach, grav=+1, gnd_glyphs=[g])


def synth_indicator(geom, parts, cat, *, led_ref, r_ref, anchor_pin, ic_net, mid_net, far_net,
                    port_world, rail_anode=True, r_port_pad="2", r_mid_pad="1",
                    led_mid_pad="2", led_far_pad="1", leg=2.54) -> MotifBlock:
    """A status-LED indicator — a 3-element vertical chain IC-pin ── R ── (mid) ── LED ── far,
    where ``far`` is a RAIL (active-low, the u3 BQ PG/STAT LEDs: pin→R→LED→+3V0, gravity-UP) or GND
    (active-high: pin→R→LED→GND, gravity-DOWN). The R's drive pad (on ``ic_net``) is the single
    PORT; the LED + far glyph hang off it gravity-locked.

    Pad-aware (``r_port_pad``/``r_mid_pad``, ``led_mid_pad``/``led_far_pad``) so the (ref,pin)-keyed
    netlist lands and the LED's anode/cathode follow the SPEC's pad assignment (which encodes the
    active-low vs -high polarity)."""
    grav = -1 if rail_anode else +1            # rail-anode grows UP (rail on top); gnd-cathode DOWN
    # R: its drive pad (port, on ic_net) at port_world; mid pad one body away along gravity.
    port, r_mid = _vertical_2pin(parts, cat, r_ref, port_world, port_pad=r_port_pad, body_grav=grav)
    geom.part_poses[r_ref] = (parts[r_ref].at_mm, parts[r_ref].rotation_deg)
    # LED one leg beyond the R mid pad: its mid pad toward the R, far pad toward the glyph.
    led_mid_target = _snap_pt((r_mid[0], r_mid[1] + grav * leg))
    led_mid, led_far = _vertical_2pin(parts, cat, led_ref, led_mid_target,
                                      port_pad=led_mid_pad, body_grav=grav)
    geom.part_poses[led_ref] = (parts[led_ref].at_mm, parts[led_ref].rotation_deg)
    geom.wires.append(WireSeg(a=r_mid, b=led_mid, net=mid_net))      # R mid → LED mid
    # far terminator one stub beyond the LED far pad.
    glyph_at = _snap_pt((led_far[0], led_far[1] + grav * 2.54))
    geom.wires.append(WireSeg(a=led_far, b=glyph_at, net=far_net))
    gnd_glyphs = []
    if rail_anode:
        rail_marker(geom, glyph_at, far_net, (0.0, grav))           # rail glyph (points up)
    else:
        g = PowerSym(at=glyph_at, net=far_net, outward=(0.0, 1.0))  # GND DOWN (the invariant)
        geom.power_symbols.append(g)
        gnd_glyphs = [g]
    return MotifBlock([r_ref, led_ref], "indicator", ports=[(ic_net, port, anchor_pin)],
                      reach=abs(glyph_at[1] - port[1]) + 2.54, grav=grav, gnd_glyphs=gnd_glyphs)


def _is_local_autonet(net):
    return isinstance(net, str) and net.startswith("Net-(")


def _is_gnd(net):
    return isinstance(net, str) and net.upper() in ("GND", "GNDA", "AGND", "DGND", "VSS", "GNDPWR")


# A registry so the placer can dispatch by kind without knowing the synth signatures.
_SYNTH = {"decap": synth_decap, "pull": synth_pull, "fb_divider": synth_fb_divider,
          "indicator": synth_indicator}


# -------------------------------------------------------------------------------------------------
# Phase 2 — fanout placement (packs blocks around the IC; one L-wire each; never rotates a block)
# -------------------------------------------------------------------------------------------------
_DEPTH = 11.43          # first block's port stand-off outward from the pin
_STEP = 6.35            # each successive same-edge block steps this much further out (its own lane)
# body growth: +1 down (GND end), -1 up (rail end). The indicator default is rail-anode (grows up).
_GRAV = {"decap": +1, "pull": -1, "fb_divider": +1, "indicator": -1}
_REACH = {"decap": 8.89, "pull": 11.43, "fb_divider": 16.51, "indicator": 20.32}  # body extent (mm)


def _l_wire(geom, ic_pin_world, port_world, net, o):
    """One L from the IC pin to the block's port. The KNEE orientation follows the edge: a LEFT/
    RIGHT pin goes horizontal-first (out along the pin, then up/down to the port); a TOP/BOTTOM pin
    goes vertical-first (out along the pin, then across to the SIDE-offset port) — so the leg runs
    in the open lane beside the block, never through its body. Endpoints are EXACT (snapping would
    slide the wire off an off-grid pin)."""
    T = tuple(ic_pin_world)
    P = tuple(port_world)
    knee = (P[0], T[1]) if abs(o[0]) > abs(o[1]) else (T[0], P[1])
    for a, b in ((T, knee), (knee, P)):
        if a != b:
            geom.wires.append(WireSeg(a=a, b=b, net=net))


_RT_TOL = 0.25          # point / collinear tolerance (mm) — shared by the leg helpers + the 2-D router
_RT_G = 1.27            # bracket gap outside an obstacle span (one fine grid)


def _leg_around_segs(ic_pin_world, port_world, lane_x):
    """The 3 Z-segments of a gravity-vs-fan leg at vertical lane ``lane_x`` (pin tip -> across to the
    lane -> down the lane -> stub to the port). Returns the non-degenerate (a, b) pairs."""
    T = tuple(ic_pin_world)
    P = tuple(port_world)
    return [(a, b) for a, b in ((T, (lane_x, T[1])), ((lane_x, T[1]), (lane_x, P[1])),
                                ((lane_x, P[1]), P)) if a != b]


def _leg_around(geom, ic_pin_world, port_world, lane_x, net):
    """The gravity-vs-fan leg: a Z that runs the vertical part in a CLEAR LANE inboard of the body
    (``lane_x``, one body-reach short of the port — past the IC pin tips, before the body), then a
    short stub across to the port. The body grows back across the pin row, so a plain L would run
    down it and a vertical-first L would run along the IC edge through the neighbouring pins; this
    threads between the two. Endpoints EXACT (off-grid pin tips)."""
    for a, b in _leg_around_segs(ic_pin_world, port_world, lane_x):
        geom.wires.append(WireSeg(a=a, b=b, net=net))


def _seg_touch(a, b, w, *, tol=_RT_TOL):
    """Classify how axis-aligned segment ``a``-``b`` meets foreign-net wire ``w`` = (c, d), with KiCad
    connectivity semantics: a COLLINEAR overlap or a T-junction (an endpoint landing on the other
    segment) electrically BONDS the nets → ``"short"``; a clean perpendicular interior crossing does
    NOT connect → ``"cross"`` (a lethal *visual* defect but netlist-whole); otherwise ``"none"``."""
    (ax, ay), (bx, by) = a, b
    (cx, cy), (dx, dy) = w
    a_h = abs(ay - by) < 1e-6
    w_h = abs(cy - dy) < 1e-6
    if a_h == w_h:                                            # parallel — short only if collinear+overlap
        if a_h:
            if abs(ay - cy) > tol:
                return "none"
            lo, hi = max(min(ax, bx), min(cx, dx)), min(max(ax, bx), max(cx, dx))
        else:
            if abs(ax - cx) > tol:
                return "none"
            lo, hi = max(min(ay, by), min(cy, dy)), min(max(ay, by), max(cy, dy))
        return "short" if hi - lo > tol else "none"
    if a_h:                                                  # perpendicular intersection at (vx, hy)
        (hx0, hx1), hy, (vy0, vy1), vx = sorted((ax, bx)), ay, sorted((cy, dy)), cx
    else:
        (hx0, hx1), hy, (vy0, vy1), vx = sorted((cx, dx)), cy, sorted((ay, by)), ax
    if not (hx0 - tol <= vx <= hx1 + tol and vy0 - tol <= hy <= vy1 + tol):
        return "none"
    if any(abs(vx - ex) <= tol and abs(hy - ey) <= tol for ex, ey in (a, b, (cx, cy), (dx, dy))):
        return "short"                                       # T-junction (endpoint on the other wire)
    return "cross"


# -------------------------------------------------------------------------------------------------
# 2-D leg router (issue SR-79) — route an axis-aligned pin->port path that DODGES obstacles.
#
# Obstacles come in three flavours, matching the three lethal wire-placement detectors:
#   * boxes  — part-body bboxes (``wire_through_body``)
#   * pins   — foreign pin/pad points (``wire_through_foreign_pin``)
#   * wires  — foreign-net wire segments (``inter_net_wire_crossing`` / ``_overlap``)
# The plain L is tried first (both knee orders); if every plain L hits an obstacle the router LIFTS
# the blocked dominant-axis run over the union obstacle span on a clear track, sweeping tracks
# outward until one is clean. Returns the polyline waypoints [T, ..., P] (>=2 points). If nothing is
# clean it returns the plain L unchanged — the oracle re-scores every candidate, so a dirty fallback
# simply never gets picked (improvement-or-no-op).
# -------------------------------------------------------------------------------------------------


def _seg_hits_box(a, b, box, *, pad=0.0):
    """True iff axis-aligned segment a-b passes through the INTERIOR of ``box`` (x0,y0,x1,y1).
    Edge-grazing (a wire running exactly along a body edge) does NOT count — only penetration."""
    x0, y0, x1, y1 = box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad
    (ax, ay), (bx, by) = a, b
    if abs(ay - by) < 1e-6:                                       # horizontal
        if not (y0 + 1e-6 < ay < y1 - 1e-6):
            return False
        lo, hi = sorted((ax, bx))
        return hi > x0 + 1e-6 and lo < x1 - 1e-6
    if abs(ax - bx) < 1e-6:                                       # vertical
        if not (x0 + 1e-6 < ax < x1 - 1e-6):
            return False
        lo, hi = sorted((ay, by))
        return hi > y0 + 1e-6 and lo < y1 - 1e-6
    return False


def _seg_hits_point(a, b, pt, *, tol=_RT_TOL):
    """True iff axis-aligned segment a-b passes over point ``pt`` (a foreign pin tip)."""
    (ax, ay), (bx, by) = a, b
    px, py = pt
    if abs(ax - bx) < 1e-6:                                       # vertical
        return abs(px - ax) <= tol and min(ay, by) - tol <= py <= max(ay, by) + tol
    if abs(ay - by) < 1e-6:                                       # horizontal
        return abs(py - ay) <= tol and min(ax, bx) - tol <= px <= max(ax, bx) + tol
    return False


def _seg_hits_wire(a, b, w, *, tol=_RT_TOL):
    """True iff axis-aligned segment a-b TOUCHES foreign-net wire ``w`` = (wa, wb) at ANY point —
    a proper crossing, a collinear overlap, OR a T-junction / shared endpoint. Any shared point
    bonds the two nets (the netlister merges on contact), so for a foreign net every touch is a
    short and must be avoided (issue SR-79: the plain tie ran through C19.1 and bonded +5V↔+3V0)."""
    (ax, ay), (bx, by) = a, b
    (cx, cy), (dx, dy) = w
    a_h = abs(ay - by) < 1e-6
    w_h = abs(cy - dy) < 1e-6
    if a_h != w_h:                                               # perpendicular -> closed-interval touch
        (hx0, hx1), hy = (sorted((ax, bx)), ay) if a_h else (sorted((cx, dx)), cy)
        (vy0, vy1), vx = (sorted((cy, dy)), cx) if a_h else (sorted((ay, by)), ax)
        return (hx0 - tol <= vx <= hx1 + tol) and (vy0 - tol <= hy <= vy1 + tol)
    if a_h:                                                      # both horizontal -> collinear touch/overlap
        if abs(ay - cy) > tol:
            return False
        lo, hi = max(min(ax, bx), min(cx, dx)), min(max(ax, bx), max(cx, dx))
        return hi - lo >= -tol
    if abs(ax - cx) > tol:                                       # both vertical
        return False
    lo, hi = max(min(ay, by), min(cy, dy)), min(max(ay, by), max(cy, dy))
    return hi - lo >= -tol


def _leg_net_pins(circuit, ic_ref, ic_pin):
    """The set of ``(ref,pad)`` on the leg's TRUE spec net — the net that contains the IC pin the leg
    wires to. Returns ``None`` if it can't be resolved (caller then falls back to name-based)."""
    want = (str(ic_ref), str(ic_pin))
    for net in circuit.nets:
        nodes = {(str(r), str(p)) for r, p in net.nodes}
        if want in nodes:
            return nodes
    return None


def _geo_foreign_wires(geom, parts, cat, circuit, leg_net_pins):
    """Classify each placed wire as same-net (safe to touch) or FOREIGN (avoid) by GEOMETRIC identity,
    not by the unreliable ``wire.net`` name. Coincidence union-find over placed copper + every spec pin
    tip (the same connectivity ``emitted_netlist_inprocess`` uses); a wire is FOREIGN iff its connected
    component contains a pin NOT on the leg's net — i.e. touching it would bond the leg's net to another
    net (a SHORT). A wire whose component holds only leg-net pins (or none) is safe. Returns the list of
    foreign ``(a, b)`` segments for ``_route_leg_2d``."""
    from kicad_mcp.authoring.sch_gd.verification.netlist import _UF, _q
    uf = _UF()
    pt_pins = {}                                          # quantized pt -> [(ref,pad), ...]
    pin_net_foreign = {}                                  # (ref,pad) -> True if NOT on the leg net
    for net in circuit.nets:
        for ref, pad in net.nodes:
            part = parts.get(ref)
            if part is None:
                continue
            try:
                qp = _q(pin_world_position(part, str(pad), cat))
            except Exception:
                continue
            key = ("pin", str(ref), str(pad))
            uf.add(key)
            pt_pins.setdefault(qp, []).append(key)
            pin_net_foreign[key] = (str(ref), str(pad)) not in leg_net_pins
    node = lambda qp: ("xy", qp)
    wsegs = []
    for w in geom.wires:
        a, b = _q(w.a), _q(w.b)
        na, nb = node(a), node(b)
        uf.add(na); uf.add(nb); uf.union(na, nb)
        for qp, nd in ((a, na), (b, nb)):
            for pk in pt_pins.get(qp, []):
                uf.union(nd, pk)
        wsegs.append((w, na))
    # power symbols / labels group by name and can carry GND etc. across the component — include them so
    # a wire touching e.g. a GND glyph is classified against GND's pins.
    for ps in geom.power_symbols:
        grp = ("power", ps.net); uf.add(grp)
        nd = node(_q(ps.at)); uf.add(nd); uf.union(grp, nd)
        for pk in pt_pins.get(_q(ps.at), []):
            uf.union(grp, pk)
    for lg in geom.labels:
        grp = ("label", lg.net); uf.add(grp)
        nd = node(_q(lg.at)); uf.add(nd); uf.union(grp, nd)
        for pk in pt_pins.get(_q(lg.at), []):
            uf.union(grp, pk)
    # a component is foreign iff it contains any non-leg-net pin
    comp_foreign = {}
    for pk, is_foreign in pin_net_foreign.items():
        r = uf.find(pk)
        comp_foreign[r] = comp_foreign.get(r, False) or is_foreign
    return [(w.a, w.b) for w, na in wsegs if comp_foreign.get(uf.find(na), False)]


def _foreign_pin_pts(parts, cat, circuit, leg_net_pins):
    """World points of every spec pin NOT on the leg's net — a leg segment running over one bonds the
    nets (T-junction short), so the relocation search must avoid them too."""
    pts = []
    for net in circuit.nets:
        for ref, pad in net.nodes:
            if (str(ref), str(pad)) in leg_net_pins:
                continue
            part = parts.get(ref)
            if part is None:
                continue
            try:
                pts.append(tuple(pin_world_position(part, str(pad), cat)))
            except Exception:
                pass
    return pts


_LANE_FRACS = (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8)   # vconf leg lane candidates (fraction pin->port)
_PWR_PIERCE_TOL = 1.5                                # mm — a leg run within this of a glyph anchor pierces it


def _leg_lane_cost(segs, foreign_wires, foreign_pins, power_pts, T, P):
    """Static cost of one candidate leg (its ``segs``) against the FIXED copper: (shorts, crossings,
    pierces). ``_seg_touch`` separates a short (collinear/T overlap, bonds nets) from a perpendicular
    crossing (lethal-but-whole); a foreign-pin hit is a short; a run over a power-glyph anchor pierces it."""
    shorts = crossings = pierces = 0
    for a, b in segs:
        for w in foreign_wires:
            tt = _seg_touch(a, b, w)
            if tt == "short":
                shorts += 1
            elif tt == "cross":
                crossings += 1
        for pt in foreign_pins:
            if not (_close(pt, T) or _close(pt, P)) and _seg_hits_point(a, b, pt):
                shorts += 1
        for pt in power_pts:
            if _seg_hits_point(a, b, pt, tol=_PWR_PIERCE_TOL):
                pierces += 1
    return [shorts, crossings, pierces]


def _legs_pair_cost(segs_i, segs_j):
    """(shorts, crossings) between two candidate vconf legs of DIFFERENT nets — the leg-vs-leg
    interaction the greedy per-leg search couldn't see (it scored each leg only against PRIOR legs)."""
    s = c = 0
    for a, b in segs_i:
        for w in segs_j:
            tt = _seg_touch(a, b, w)
            if tt == "short":
                s += 1
            elif tt == "cross":
                c += 1
    return s, c


def _relocate_vconf_legs_global(geom, parts, cat, circuit, legs):
    """Block-RELOCATION placer, GLOBAL (non-greedy): jointly choose every vconf leg's vertical lane to
    minimise the TOTAL ``(shorts, crossings, pierces)`` over the whole set — INCLUDING leg-vs-leg
    crossings — instead of routing each leg against only the legs emitted before it. This fixes the two
    greedy failures: (a) mutual vconf-leg crossings are now counted, and (b) the power-glyph-pierce term
    is a pure global tie-break (third in the lex, after shorts+crossings) so it can NEVER trade a lethal
    crossing for a hard pierce — the greedy coupling that made the per-leg pierce penalty cost a lethal
    is gone. Foreign identity is the geometric net-id (computed against the static copper, before any
    vconf leg is emitted). Legs are grouped by IC edge (distant edges don't interact); each group is
    solved exhaustively when small, else by iterated conditional modes (coordinate descent). ``legs`` =
    list of ``(refs, net, pworld, po, pT, ic_ref, ic_pin)``."""
    from collections import defaultdict
    import itertools
    power_pts = [tuple(ps.at) for ps in geom.power_symbols]
    info = []
    for refs, net, pworld, po, pT, ic_ref, ic_pin in legs:
        leg_pins = _leg_net_pins(circuit, ic_ref, ic_pin)
        fw = _geo_foreign_wires(geom, parts, cat, circuit, leg_pins)
        fp = _foreign_pin_pts(parts, cat, circuit, leg_pins)
        T, P = tuple(pT), tuple(pworld)
        cands = []                                           # (lane_x, segs, [s,c,pierce], tie)
        seen_lanes = set()
        for f in _LANE_FRACS:
            # SNAP the lane to the emit grid: the serializer grid-snaps every wire, so two legs at
            # distinct fractions whose lanes round to the SAME grid line become collinear AFTER emit
            # (a different-net inter_net_wire_overlap LETHAL the unsnapped model never saw — it scored
            # them as distinct lanes). Scoring the snapped lane makes the model match the artifact, so
            # _legs_pair_cost counts the real overlap and the solver spreads the legs to distinct lanes.
            lane_x = _snap(T[0] + f * (P[0] - T[0]))
            if lane_x in seen_lanes:                          # fractions collapsing to one grid line
                continue
            seen_lanes.add(lane_x)
            segs = _leg_around_segs(T, P, lane_x)
            cands.append((lane_x, segs, _leg_lane_cost(segs, fw, fp, power_pts, T, P), abs(f - 0.6)))
        info.append({"net": net, "T": T, "P": P, "po": (round(po[0]), round(po[1])), "cands": cands})

    groups = defaultdict(list)
    for idx, it in enumerate(info):
        groups[it["po"]].append(idx)

    chosen = {}
    for idxs in groups.values():
        n = len(idxs)
        sizes = [len(info[i]["cands"]) for i in idxs]
        # pairwise leg-leg cost cache: (a,ci,b,cj) -> (s,c); 0 for same-net (legal to touch)
        pcache = {}

        def pair_cost(a, ci, b, cj):
            ia, ib = idxs[a], idxs[b]
            if info[ia]["net"] == info[ib]["net"]:
                return (0, 0)
            k = (a, ci, b, cj)
            if k not in pcache:
                pcache[k] = _legs_pair_cost(info[ia]["cands"][ci][1], info[ib]["cands"][cj][1])
            return pcache[k]

        def total(assign):
            s = c = pc = 0
            tie = 0.0
            for k, i in enumerate(idxs):
                st = info[i]["cands"][assign[k]][2]
                s += st[0]; c += st[1]; pc += st[2]; tie += info[i]["cands"][assign[k]][3]
            for a in range(n):
                for b in range(a + 1, n):
                    ps, pc2 = pair_cost(a, assign[a], b, assign[b])
                    s += ps; c += pc2
            return (s, c, pc, tie)

        prod = 1
        for sz in sizes:
            prod *= sz
        if prod <= 20000:                                    # exhaustive — guaranteed optimal
            best = None
            for assign in itertools.product(*[range(sz) for sz in sizes]):
                t = total(assign)
                if best is None or t < best[0]:
                    best = (t, assign)
            sol = list(best[1])
        else:                                                # ICM / coordinate descent on the big groups
            sol = [min(range(sizes[k]), key=lambda ci, k=k: tuple(info[idxs[k]]["cands"][ci][2]))
                   for k in range(n)]
            for _ in range(8):
                changed = False
                for k in range(n):
                    bestci, bestt = sol[k], None
                    for ci in range(sizes[k]):
                        trial = list(sol); trial[k] = ci
                        t = total(trial)
                        if bestt is None or t < bestt:
                            bestt, bestci = t, ci
                    if bestci != sol[k]:
                        sol[k] = bestci; changed = True
                if not changed:
                    break
        for k, i in enumerate(idxs):
            chosen[i] = info[i]["cands"][sol[k]][0]

    for idx, it in enumerate(info):
        _leg_around(geom, it["T"], it["P"], chosen[idx], it["net"])


_GLYPH_BODY_DEPTH = 3.4   # mm — power-glyph body+text reach from the anchor (matches the detector clip)
_GLYPH_BODY_HALF = 1.5    # mm — glyph half-width perpendicular to its body axis


def _glyph_body_box(anchor, direction):
    """The box swept by a power glyph's arrow+text when both extend ``direction`` from ``anchor``
    (the pin tip). Used to test whether a wire runs THROUGH the glyph body — the
    ``wire_through_own_power_body`` HARD — and to find a clear re-orientation."""
    ax, ay = anchor
    dx, dy = direction
    if abs(dx) >= abs(dy):
        sx = 1.0 if dx >= 0 else -1.0
        x0, x1 = sorted((ax, ax + sx * _GLYPH_BODY_DEPTH))
        return (x0, ay - _GLYPH_BODY_HALF, x1, ay + _GLYPH_BODY_HALF)
    sy = 1.0 if dy >= 0 else -1.0
    y0, y1 = sorted((ay, ay + sy * _GLYPH_BODY_DEPTH))
    return (ax - _GLYPH_BODY_HALF, y0, ax + _GLYPH_BODY_HALF, y1)


def _boxes_overlap(a, b, *, margin=0.1):
    return not (a[2] <= b[0] + margin or b[2] <= a[0] + margin
                or a[3] <= b[1] + margin or b[3] <= a[1] + margin)


def _wire_through_box(wires, box, anchor):
    """True iff any wire (not terminating at ``anchor``) penetrates ``box``."""
    return any(_seg_hits_box(w.a, w.b, box)
               and not (_close(w.a, anchor) or _close(w.b, anchor))
               for w in wires)


def _reorient_pierced_glyphs(geom, parts, cat):
    """Relocate-path post-pass (item #1, the BODY move). A relocated leg's horizontal stub must reach
    its port, so when a same-net power glyph stands in the lane->port corridor the wire runs straight
    through the glyph body+text (``wire_through_own_power_body`` HARD) and NO lane can dodge it — the
    leg lane is the wrong DOF. The serializer's stub-relocation only fires on FOREIGN-net crossings, so
    a same-net pierce survives. Here we re-orient each pierced in-place glyph: turn its arrow+text to
    the first axis whose body box is wire-clear (perpendicular to the offending rail wire first) and
    collides with no part body or other glyph, keeping the SAME anchor pin (the glyph's connection
    point is the anchor, invariant under rotation). Only flips on a genuine clear; otherwise leaves the
    glyph put (the oracle would reject a worse relocate build, so this is improvement-or-no-op)."""
    from kicad_mcp.authoring.sch_gd.occupancy import rotation_for_outward
    bodies = []
    for ref in geom.part_poses:
        p = parts.get(ref)
        if p is None:
            continue
        try:
            bodies.append(body_world_bbox(p, _lib_id(p), cat))
        except Exception:
            pass
    n = 0
    for ps in geom.power_symbols:
        if ps.sym_at is not None and tuple(ps.sym_at) != tuple(ps.at):
            continue                                         # on a stub — leave the keepout placement
        anchor = tuple(ps.at)
        if not _wire_through_box(geom.wires, _glyph_body_box(anchor, ps.outward), anchor):
            continue
        # perpendicular-first candidate order (rail wires here are horizontal, so up/down clear first)
        for d in ((0.0, -1.0), (0.0, 1.0), (1.0, 0.0), (-1.0, 0.0)):
            if d == tuple(ps.outward):
                continue
            box = _glyph_body_box(anchor, d)
            if _wire_through_box(geom.wires, box, anchor):
                continue
            if any(_boxes_overlap(box, bb) for bb in bodies):
                continue
            if any(_boxes_overlap(box, _glyph_body_box(tuple(o.at), o.outward))
                   for o in geom.power_symbols if o is not ps and o.sym_at is None):
                continue
            ps.outward = d
            ps.rotation = float(rotation_for_outward(ps.net, d))
            n += 1
            break
    return n


def route_deferred_legs(geom, parts, cat, circuit=None):
    """Place the vconf legs that ``fanout_place`` stashed (``route_vconf`` in {"last","relocate"}) — call
    this AFTER every motif's copper is down, so the leg sees the FULL geometry. ``geom.deferred_mode``
    selects how:

    * ``"relocate"`` (the block-RELOCATION placer) — keep the gravity-locked ``_leg_around`` Z but
      GLOBALLY assign every vconf leg's vertical lane to minimise the total shorts + crossings + pierces,
      leg-vs-leg interaction included (``_relocate_vconf_legs_global``). It moves the legs off shared
      columns instead of routing detours, so it cannot create the collinear short the 2-D router did, and
      it jointly minimises the visual crossings. Foreign identity is geometric (``_geo_foreign_wires`` /
      ``_foreign_pin_pts``), so the same-net wires are correctly free.
    * ``"last"`` — the 2-D router variant (REFUTED: it makes collinear shorts on the dense edges; kept as
      the regression case). Uses geometric net-id when ``circuit`` is given, else the name-based set.

    No-op when nothing was stashed."""
    mode = getattr(geom, "deferred_mode", "last")
    if mode == "relocate" and circuit is not None:
        relocatable = [lg for lg in getattr(geom, "deferred_legs", ())
                       if _leg_net_pins(circuit, lg[5], lg[6]) is not None]
        if relocatable:
            _relocate_vconf_legs_global(geom, parts, cat, circuit, relocatable)
    for refs, net, pworld, po, pT, ic_ref, ic_pin in getattr(geom, "deferred_legs", ()):
        leg_pins = _leg_net_pins(circuit, ic_ref, ic_pin) if circuit is not None else None
        if mode == "relocate" and leg_pins is not None:
            continue                                         # already placed by the global solver above
        if leg_pins is not None:
            boxes, pin_pts, _ = _route_obstacles(geom, parts, cat, exclude_refs=refs, net=net)
            wire_obs = _geo_foreign_wires(geom, parts, cat, circuit, leg_pins)
        else:
            boxes, pin_pts, wire_obs = _route_obstacles(geom, parts, cat, exclude_refs=refs, net=net)
        path = _route_leg_2d(pT, pworld, outward=po, boxes=boxes, pins=pin_pts, wires=wire_obs)
        _emit_path(geom, path, net)
    geom.deferred_legs = []
    if mode == "relocate":
        # BODY move (item #1): re-orient any same-net power glyph a relocated leg now runs through —
        # the lane search can't dodge a glyph in the lane->port corridor, so turn the glyph instead.
        _reorient_pierced_glyphs(geom, parts, cat)


def _route_obstacles(geom, parts, cat, *, exclude_refs, net):
    """Collect obstacle geometry from everything placed so far, for ``_route_leg_2d``. Skips the
    routed block's own refs (``exclude_refs``) and same-net wires (legal to touch). Returns
    (boxes, pins, wires)."""
    exclude_refs = set(exclude_refs)
    boxes, pins = [], []
    for ref, _pose in geom.part_poses.items():
        if ref in exclude_refs or ref not in parts:
            continue
        try:
            boxes.append(body_world_bbox(parts[ref], _lib_id(parts[ref]), cat))
        except Exception:
            pass
        try:
            for pn in cat.pin_numbers(_lib_id(parts[ref])):
                p = pin_world_position(parts[ref], str(pn), cat)
                pins.append((p[0], p[1]))
        except Exception:
            pass
    wires = [(w.a, w.b) for w in geom.wires if w.net != net]
    return boxes, pins, wires


_RAKE_BODY_MAX = 7.0    # bodies larger than this (IC/connector) are never "raked" — mirrors the scorer
_RAKE_TOL = 0.1         # collinear-with-edge tolerance (boundary_score._RAKE_EDGE_TOL_MM)
_RAKE_SPAN = 0.9        # a rake covers >= this fraction of the body edge (boundary_score._RAKE_SPAN_FRAC)


def _seg_rakes_box(a, b, box):
    """True iff axis-aligned segment ``a``->``b`` runs collinear with a COMPACT body edge and spans
    (nearly) the whole edge — the exact ``wire_through_body`` RAKE the production scorer flags HARD
    (boundary_score._wire_rakes_compact_body_edge), reimplemented on raw points so the relocator can
    find culprits in-process without constructing scorer Obstacles."""
    x0, y0, x1, y1 = box
    if max(x1 - x0, y1 - y0) > _RAKE_BODY_MAX:
        return False
    (ax, ay), (bx, by) = a, b
    if abs(ay - by) < 1e-6:                                    # horizontal vs top/bottom edge
        if min(abs(ay - y0), abs(ay - y1)) > _RAKE_TOL:
            return False
        lo, hi = sorted((ax, bx))
        return (hi - lo) >= _RAKE_SPAN * (x1 - x0) and lo <= x0 + _RAKE_TOL and hi >= x1 - _RAKE_TOL
    if abs(ax - bx) < 1e-6:                                    # vertical vs left/right edge
        if min(abs(ax - x0), abs(ax - x1)) > _RAKE_TOL:
            return False
        lo, hi = sorted((ay, by))
        return (hi - lo) >= _RAKE_SPAN * (y1 - y0) and lo <= y0 + _RAKE_TOL and hi >= y1 - _RAKE_TOL
    return False


def _raked_block_refs(geom, parts, cat, refs):
    """The subset of single-body ``refs`` whose compact body is RAKED by a wire that does NOT connect
    to it — the placement-bound rake the relocator targets (U3's R1 ILIM pull, raked by the divider's
    TS_BIAS top-tap leg). A wire endpoint AT the body's own pad is its own leg wiring into the part,
    not a rake, so it's excluded. Returns refs in ``refs`` order."""
    out = []
    for ref in refs:
        p = parts.get(ref)
        if p is None:
            continue
        try:
            box = body_world_bbox(p, _lib_id(p), cat)
            pads = [pin_world_position(p, str(pn), cat) for pn in cat.pin_numbers(_lib_id(p))]
        except Exception:
            continue
        for w in geom.wires:
            if _seg_rakes_box(tuple(w.a), tuple(w.b), box) and not any(
                    _close(tuple(w.a), q) or _close(tuple(w.b), q) for q in pads):
                out.append(ref)
                break
    return out


def _port_blocking_own_boxes(blk, parts, cat, T, P, outward):
    """The block's OWN body boxes that sit BETWEEN the IC-pin row and the port pad along the
    perpendicular axis — so a plain drop into the pad's column would thread the block's own body.
    This is the fb_divider top tap (drive pad perpendicular-offset above its R body); empty for the
    normal IC-facing anchor pad (decap/pull), so those legs route exactly as before."""
    horiz = abs(outward[0]) >= abs(outward[1])
    out = []
    for ref in getattr(blk, "refs", ()):
        if ref not in parts:
            continue
        try:
            bx = body_world_bbox(parts[ref], _lib_id(parts[ref]), cat)
        except Exception:
            continue
        if _box_contains(bx, P):                  # pad sunk in this body — the leg wires INTO it
            continue
        if horiz:
            if (bx[0] - _RT_TOL <= P[0] <= bx[2] + _RT_TOL
                    and min(T[1], P[1]) < bx[3] and bx[1] < max(T[1], P[1])):
                out.append(bx)
        else:
            if (bx[1] - _RT_TOL <= P[1] <= bx[3] + _RT_TOL
                    and min(T[0], P[0]) < bx[2] and bx[0] < max(T[0], P[0])):
                out.append(bx)
    return out


def _route_leg_2d(T, P, *, outward, boxes=(), pins=(), wires=(), own_boxes=(), tracks=10, step=2.54):
    """Axis-aligned path from IC-pin tip ``T`` to block port ``P`` that avoids ``boxes`` (part
    bodies), ``pins`` (foreign pin points) and ``wires`` (foreign-net segments). ``outward`` picks
    the dominant axis (the long run). Returns a list of waypoints [T, ..., P].

    ``own_boxes`` = the block's OWN body boxes that the leg must STILL avoid because its port pad
    sits beyond them (the fb_divider top tap: its drive pad is perpendicular-offset above its R
    body, so a plain drop into the pad column threads that body). When non-empty, GRAZE templates
    are enabled — the leg reaches the pad along the pad's own row from a clear lane instead of
    dropping at the port column. Empty (the normal IC-facing pad) ⇒ byte-identical to before."""
    T = tuple(T)
    P = tuple(P)
    graze = bool(own_boxes)
    # An obstacle pin coincident with our own endpoints is a LEGAL connection, not a hazard. Likewise
    # a body box that CONTAINS an endpoint is the part we're wiring INTO (a pad sunk in its own body),
    # so exempt it — the leg has to reach that pad.
    pins = [pt for pt in pins
            if not (_close(pt, T) or _close(pt, P))]
    boxes = [bx for bx in boxes
             if not (_box_contains(bx, T) or _box_contains(bx, P))]
    # The block's OWN offset bodies are obstacles for CLEANLINESS (a drop into the pad column must
    # not thread them) but are kept OUT of the span-bracketing below: the lift brackets only the
    # FOREIGN span so its climb lane lands in the clear gap beside the pad's own body (between R1 and
    # R2 for the fb_divider top tap), not outside the whole own+foreign union (which would re-cross a
    # neighbour's leg). The graze tail then climbs that gap and runs along the pad row.
    own = [bx for bx in own_boxes
           if not (_box_contains(bx, T) or _box_contains(bx, P))]

    def clean(path):
        for a, b in zip(path, path[1:]):
            if a == b:
                continue
            if any(_seg_hits_box(a, b, bx) for bx in boxes):
                return False
            if any(_seg_hits_box(a, b, bx) for bx in own):
                return False
            if any(_seg_hits_point(a, b, pt) for pt in pins):
                return False
            if any(_seg_hits_wire(a, b, w) for w in wires):
                return False
        return True

    horiz = abs(outward[0]) >= abs(outward[1])
    # 1) the two plain Ls (dominant knee first).
    knees = ([(P[0], T[1]), (T[0], P[1])] if horiz else [(T[0], P[1]), (P[0], T[1])])
    for kn in knees:
        path = [T, kn, P]
        if clean(path):
            return path
    # 2) LIFT the blocked dominant-axis run over the union obstacle span on a clear track.
    if horiz:
        ya = T[1]
        lo, hi = sorted((T[0], P[0]))
        span = _span_blocking_h(ya, lo, hi, boxes, pins, wires)
        if span:
            bx0, bx1 = span
            near = bx1 + _RT_G if T[0] > (bx0 + bx1) / 2 else bx0 - _RT_G
            far = bx0 - _RT_G if T[0] > (bx0 + bx1) / 2 else bx1 + _RT_G
            for k in range(1, tracks + 1):
                for s in (-1, +1):
                    yc = _snap(ya + s * k * step)
                    path = [T, (near, ya), (near, yc), (far, yc), (far, ya), (P[0], ya), P]
                    if clean(path):
                        return path
                    if graze and abs(P[1] - ya) > _RT_TOL:
                        # GRAZE tail: instead of dropping into the pad at its own column (which would
                        # thread the offset pad's own body), climb the cleared lane and run along the
                        # PAD'S row into it (the fb_divider top tap reached from the open side).
                        gz = [T, (near, ya), (near, yc), (far, yc), (far, P[1]), P]
                        if clean(gz):
                            return gz
    else:
        xa = T[0]
        lo, hi = sorted((T[1], P[1]))
        span = _span_blocking_v(xa, lo, hi, boxes, pins, wires)
        if span:
            by0, by1 = span
            near = by1 + _RT_G if T[1] > (by0 + by1) / 2 else by0 - _RT_G
            far = by0 - _RT_G if T[1] > (by0 + by1) / 2 else by1 + _RT_G
            for k in range(1, tracks + 1):
                for s in (-1, +1):
                    xc = _snap(xa + s * k * step)
                    path = [T, (xa, near), (xc, near), (xc, far), (xa, far), (xa, P[1]), P]
                    if clean(path):
                        return path
                    if graze and abs(P[0] - xa) > _RT_TOL:
                        gz = [T, (xa, near), (xc, near), (xc, far), (P[0], far), P]
                        if clean(gz):
                            return gz
    if graze:
        # GRAZE sweep — no blocking span (or the lift found none clean): reach the offset pad along
        # its own row/column from a lane swept outward from the pad. Both sides; nearest wins.
        if horiz:
            for k in range(1, 2 * tracks + 1):
                for xc in (_snap(P[0] - step * k), _snap(P[0] + step * k)):
                    path = [T, (xc, T[1]), (xc, P[1]), P]
                    if clean(path):
                        return path
        else:
            for k in range(1, 2 * tracks + 1):
                for yc in (_snap(P[1] - step * k), _snap(P[1] + step * k)):
                    path = [T, (T[0], yc), (P[0], yc), P]
                    if clean(path):
                        return path
    return [T, knees[0], P]                                       # no clean track — plain L fallback


def _close(p, q, tol=_RT_TOL):
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


def _box_contains(box, p, tol=_RT_TOL):
    return box[0] - tol <= p[0] <= box[2] + tol and box[1] - tol <= p[1] <= box[3] + tol


def _span_blocking_h(ya, x_lo, x_hi, boxes, pins, wires):
    """Union X-extent of everything that blocks the horizontal run at ``ya`` over [x_lo,x_hi]
    (or None if clear)."""
    lo = hi = None

    def grow(a, b):
        nonlocal lo, hi
        lo = a if lo is None else min(lo, a)
        hi = b if hi is None else max(hi, b)

    for bx in boxes:
        if bx[1] + 1e-6 < ya < bx[3] - 1e-6 and bx[2] > x_lo and bx[0] < x_hi:
            grow(bx[0], bx[2])
    for (px, py) in pins:
        if abs(py - ya) <= _RT_TOL and x_lo - _RT_TOL <= px <= x_hi + _RT_TOL:
            grow(px, px)
    for w in wires:
        if _seg_hits_wire((x_lo, ya), (x_hi, ya), w):
            xs = sorted((w[0][0], w[1][0]))
            grow(max(xs[0], x_lo), min(xs[1], x_hi)) if abs(w[0][1] - w[1][1]) < 1e-6 else grow(w[0][0], w[0][0])
    return (lo, hi) if lo is not None else None


def _span_blocking_v(xa, y_lo, y_hi, boxes, pins, wires):
    """Union Y-extent of everything that blocks the vertical run at ``xa`` over [y_lo,y_hi]."""
    lo = hi = None

    def grow(a, b):
        nonlocal lo, hi
        lo = a if lo is None else min(lo, a)
        hi = b if hi is None else max(hi, b)

    for bx in boxes:
        if bx[0] + 1e-6 < xa < bx[2] - 1e-6 and bx[3] > y_lo and bx[1] < y_hi:
            grow(bx[1], bx[3])
    for (px, py) in pins:
        if abs(px - xa) <= _RT_TOL and y_lo - _RT_TOL <= py <= y_hi + _RT_TOL:
            grow(py, py)
    for w in wires:
        if _seg_hits_wire((xa, y_lo), (xa, y_hi), w):
            ys = sorted((w[0][1], w[1][1]))
            grow(max(ys[0], y_lo), min(ys[1], y_hi)) if abs(w[0][0] - w[1][0]) < 1e-6 else grow(w[0][1], w[0][1])
    return (lo, hi) if lo is not None else None


def _emit_path(geom, path, net):
    """Append one WireSeg per polyline leg (skipping zero-length)."""
    for a, b in zip(path, path[1:]):
        if a != b:
            geom.wires.append(WireSeg(a=tuple(a), b=tuple(b), net=net))


def _item_primary_ref(it):
    """The single-body block's own ref (the one the ``block_offsets`` relocator nudges). Single-body
    kinds (decap/pull) carry ``ref``; multi-body kinds (fb_divider/indicator) aren't relocated by the
    one-ref actuator, so return None for them."""
    return it.get("ref")


def _item_leg_net(it):
    """The net the block's port LEG carries to the IC pin (the one whose lane can cross a neighbour):
    a pull's signal pad, an indicator's drive net, a divider's mid tap, a decap's power rail."""
    for k in ("sig_net", "ic_net", "mid_net", "power_net", "net"):
        if k in it and it[k] is not None:
            return it[k]
    return ""


def _net_priority(net):
    """Connection-priority rank (EEschematic / W2 order) — LOWER = higher priority = innermost,
    straightest lane: power rail, then GND, then a named signal, then a local autonet."""
    if _is_gnd(net):
        return 1
    s = str(net).upper()
    if s.startswith("+") or any(tok in s for tok in
                                ("VDD", "VCC", "VBUS", "VSYS", "VIN", "VBAT", "BATT", "3V", "5V", "VPWR")):
        return 0
    if _is_local_autonet(net):
        return 3
    return 2


def _lane_sort_key(it, lane_order, vconf, pin_y):
    """Within-half lane ordering key for the ``lane_order`` knob. ``conflict_inner`` (default)
    reproduces the prior sort EXACTLY (vconf blocks inner). Each alternative is a single candidate the
    oracle scores on the full production lex — improvement-or-no-op."""
    if lane_order == "pin":
        return (pin_y[id(it)],)
    if lane_order == "reach_desc":
        return (-_REACH[it["kind"]], id(it) not in vconf)
    if lane_order == "net_priority":
        return (_net_priority(_item_leg_net(it)), id(it) not in vconf)
    if lane_order == "conflict_outer":               # de-densify: vconf legs to the OUTERMOST lanes,
        return (id(it) in vconf, pin_y[id(it)])      # deep outboard, off the fan's shallow plain-L legs
    return (id(it) not in vconf,)                    # conflict_inner — the byte-identical default


def _extract_decap_arrays(ic, cat, items):
    """Split out groups of >=2 decaps on the SAME rail (named OR a shared autonet) + same edge —
    candidates for a parallel comb (``synth_decap_array``). Returns (array-kwargs list, remaining
    non-array items). Lone decaps stay in the per-pin fan. A SHARED autonet (e.g. two PMID bypass caps
    both on ``Net-(U3-Pad17)``, the user-flagged C2/C3 case) is named after a single pad, so its group
    is always co-pin: the comb ties to that one pin by a real leg and skips the (nameless) rail marker
    — a clean parallel bank instead of the staircase fan."""
    from collections import defaultdict
    groups = defaultdict(list)
    for it in items:
        if it.get("kind") == "decap":
            o = pin_outward_unit(ic, str(it["pin"]), cat)
            groups[(o, it["power_net"])].append(it)
    arrays, consumed = [], set()
    for (o, net), grp in groups.items():
        if len(grp) < 2:
            continue
        arrays.append(dict(refs=[g["ref"] for g in grp], power_net=net,
                           gnd_net=grp[0].get("gnd_net", "GND"), anchor_pins=[g["pin"] for g in grp],
                           port_pads=[str(g.get("port_pad", "1")) for g in grp]))
        consumed.update(id(g) for g in grp)
    return arrays, [it for it in items if id(it) not in consumed]


def _placed_extent(geom, parts, cat):
    """World bbox of everything placed so far (part bodies + wires) — used to find clear lanes."""
    xs, ys = [], []
    for ref, (xy, _rot) in geom.part_poses.items():
        try:
            bb = body_world_bbox(parts[ref], _lib_id(parts[ref]), cat)
            xs += [bb[0], bb[2]]; ys += [bb[1], bb[3]]
        except Exception:
            xs.append(xy[0]); ys.append(xy[1])
    for w in geom.wires:
        xs += [w.a[0], w.b[0]]; ys += [w.a[1], w.b[1]]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else (0.0, 0.0, 0.0, 0.0)


def _band_extent_x(geom, parts, cat, cy, half=6.0):
    """Min/max X of placed bodies + wires whose Y overlaps the horizontal band ``[cy-half, cy+half]``
    — the ROW a side-edge comb would occupy. Lets a comb origin clear only the obstacles in its own
    row (u5's +5V comb just needs to miss C19 in the IN-pin band), not the global placed extent that
    a far part on another row (the relocated divider) would otherwise inflate."""
    xs = []
    for ref, (xy, _rot) in geom.part_poses.items():
        try:
            bb = body_world_bbox(parts[ref], _lib_id(parts[ref]), cat)
        except Exception:
            bb = (xy[0], xy[1], xy[0], xy[1])
        if bb[3] > cy - half and bb[1] < cy + half:
            xs += [bb[0], bb[2]]
    for w in geom.wires:
        for px, py in (w.a, w.b):
            if cy - half < py < cy + half:
                xs.append(px)
    return (min(xs), max(xs)) if xs else None


def _clear_array_origin(geom, parts, cat, ic, anchor_pins, k, n, pitch=7.62, variant="outboard"):
    """Origin (leftmost rail pad) for decap bank ``k``, OUTBOARD of its OWN rail pins at their
    tangential centre, so the tie-leg to the nearest pin is short. ``variant`` is an oracle-searched
    placement knob (the comb's clear spot is a placement problem — issue SR-79 R2/R3 — so the oracle
    scores each candidate and keeps the lowest-lex):

      * ``outboard`` — beyond the whole PLACED extent on the rail edge (the original; clears the
        below-IC collision but can strand the comb far from the IC -> ``critical_attach_far``).
      * ``near`` — just outboard of the anchor PINS themselves (pin-based, ignores far placed
        geometry), keeping the caps within decoupler distance of the IC.
      * ``far`` — outboard like ``outboard`` but with extra margin (for combs that collide closer in).

    Banks on the same edge step further out by ``k``."""
    o = pin_outward_unit(ic, str(anchor_pins[0]), cat)
    pins = [pin_world_position(ic, str(p), cat) for p in anchor_pins]
    cx = sum(p[0] for p in pins) / len(pins)
    cy = sum(p[1] for p in pins) / len(pins)
    x0, y0, x1, y1 = _placed_extent(geom, parts, cat)
    span = (n - 1) * pitch
    if variant == "near":
        # Stand the comb just outboard of the anchor pins (NOT beyond the far placed geometry), so
        # the caps stay close to the IC. The oracle rejects this if it collides (scores worse).
        stand = 12.7 + k * (max(20.0, span) + 10.16)
        if o[0] < 0:
            return _snap_pt((cx - stand - span, cy))
        if o[0] > 0:
            return _snap_pt((cx + stand, cy))
        if o[1] < 0:
            return _snap_pt((cx - span / 2.0, cy - stand))
        return _snap_pt((cx - span / 2.0, cy + stand))
    if variant == "band" and o[0] != 0:
        # Side-edge comb: clear only the obstacles in the comb's ROW (the IN-pin y-band), so a far
        # part on another row doesn't strand it. Stand just past the band's near extent toward the
        # pins; falls through to the pin-centre if the band is empty.
        be = _band_extent_x(geom, parts, cat, cy, half=max(6.0, 0.5 * span))
        bx0, bx1 = be if be else (cx, cx)
        gap = 3.81 + k * (max(20.0, span) + 10.16)
        if o[0] < 0:
            return _snap_pt((bx0 - gap - span, cy))
        return _snap_pt((bx1 + gap, cy))
    margin = 20.32 + k * (max(20.0, span) + 10.16)   # stand clear so cap value text + the comb's
    if variant == "far":                             # cluster don't graze the IC's
        margin += 20.0
    if o[0] < 0:                                   # LEFT edge — comb to the left, origin = its left end
        return _snap_pt((x0 - margin - span, cy))
    if o[0] > 0:                                   # RIGHT edge
        return _snap_pt((x1 + margin, cy))
    if o[1] < 0:                                   # TOP edge — comb above
        return _snap_pt((cx - span / 2.0, y0 - margin))
    return _snap_pt((cx - span / 2.0, y1 + margin))    # BOTTOM edge — comb below


def fanout_place(geom, parts, cat, ic_ref, items, *, strategy=None):
    """items: list of dicts {pin, kind, ...synth kwargs (without geom/parts/cat/port_world)}.

    Groups by IC edge; places each block in the open area off its pin and wires port -> pin.
      * LEFT/RIGHT edge: block stands vertical OUTWARD off the pin (gravity axis ⟂ outward) —
        straight, tangent-stacked when several share an edge.
      * TOP/BOTTOM edge: block fans toward its NEAR CORNER (gravity axis ∥ outward, so a straight
        push would grow the body into the IC) — placed beside the corner, leg L's around.
    """
    ic = parts[ic_ref]
    strategy = strategy or {}
    from collections import defaultdict

    blocks = []
    # KNOB ``decap_array``: draw each >=2-decap named-rail group as one clean comb (tied into the rail
    # partition by a leg + name) instead of staircase-fanning each. EXTRACTED here (removed from the
    # fan) but PLACED AFTER the fan, in a clear spot below all placed geometry (so the bank doesn't
    # collide with the fanned blocks the way a fixed below-IC origin did).
    array_kwargs = []
    if strategy.get("decap_array"):
        array_kwargs, items = _extract_decap_arrays(ic, cat, items)

    by_edge = defaultdict(list)
    for it in items:
        o = pin_outward_unit(ic, str(it["pin"]), cat)
        by_edge[o].append(it)

    for o, grp in by_edge.items():
        t = _perp(o)

        def s_of(it):
            T = pin_world_position(ic, str(it["pin"]), cat)
            return T[0] * t[0] + T[1] * t[1]

        grp.sort(key=s_of)
        ss = [s_of(it) for it in grp]
        centre = (min(ss) + max(ss)) / 2.0 if ss else 0.0
        tb = abs(o[1]) > abs(o[0])              # TOP/BOTTOM edge?
        pin_y = {id(it): pin_world_position(ic, str(it["pin"]), cat)[1] for it in grp}

        # PIN-HALF SPLIT (L/R edges): the dense-edge fix (the user's idea — beat the corner-drain on
        # u3, crossings 22 -> ~5). Split the edge's blocks by PIN POSITION: pins above the edge
        # midline fan UP, pins below fan DOWN. Each block then stays in its OWN half, NEAR its pin —
        # so up/down legs never interleave at the shared pin column and legs stay short (the
        # corner-drain's gravity split forced a low pin's up-block to cross every down-leg above it).
        # Pack each half OUTWARD from the midline by body REACH (the "mid_y fan", fewer crossings than
        # packing from the edge ends), each block in its own DEPTH LANE.
        #
        # GRAVITY-VS-FAN (the conflict the split exposes): a block's gravity is LOCKED (a pull's rail
        # glyph must point up, a decap's GND down — the placer can't rotate it). After the pin-half
        # assignment a block can land in the half that fans AGAINST its gravity — e.g. a pull-up
        # (body grows UP) on a bottom-half pin, fanned DOWN: its body grows back UP across the pin
        # row. Marked in ``vconf`` and handled two ways: (a) push the body an extra reach OUTWARD so
        # it clears the pin row, and (b) route every leg with ``_leg_around`` — a Z that runs in a
        # CLEAR LANE inboard of the body (past the pin tips, before the body) then stubs across to the
        # port, BESIDE the body. The body always grows into the open fan; the leg goes around.
        slot, lane, vconf, _GAP = {}, {}, set(), 3.81
        pending_legs = []                            # deferred legs for route_legs (place-then-route)
        if not tb and grp:
            # A divider is a vertical 2-R stack wired to TWO ADJACENT pins (mid tap -> mid_pin, top
            # tap -> top_pin one pin up). It is placed ALIGNED with its pins (mid tap straight out
            # from mid_pin), NOT fanned: the stack already spans the pin region so both legs run
            # straight out. Fanning it would push an arm of the stack back across the pins (a self-
            # short). Held out of the up/down fan; its DEPTH lane is assigned AFTER the fan (below),
            # at the deepest lane on the edge, so neighbouring fanned blocks' legs don't cross it.
            fanned = [it for it in grp if it["kind"] != "fb_divider"]
            dividers = [it for it in grp if it["kind"] == "fb_divider"]
            for it in dividers:
                slot[id(it)] = pin_y[id(it)]

            top_y, bot_y = min(pin_y.values()), max(pin_y.values())
            mid_y = (top_y + bot_y) / 2.0
            # KNOB ``half_split`` (A2b — attack the vconf ROOT, not the routed symptom): which half a
            # block fans to. ``midline`` (default, byte-identical) splits by PIN position about the edge
            # midline; ``gravity`` splits by the block's GRAVITY (pull→UP half, decap→DOWN half) so a
            # block is NEVER fanned against its gravity ⇒ ``vconf`` stays empty and every leg is a clean
            # plain-L instead of a sibling-crossing ``_leg_around`` Z. Trade: a block on a pin in the
            # "wrong" vertical region gets a longer leg — the oracle (netlist-gated) keeps it only where
            # the un-crossing beats the lengthening.
            if strategy.get("half_split") == "gravity":
                up = sorted((it for it in fanned if _GRAV[it["kind"]] == -1),
                            key=lambda it: pin_y[id(it)], reverse=True)
                down = sorted((it for it in fanned if _GRAV[it["kind"]] != -1),
                              key=lambda it: pin_y[id(it)])
            else:
                up = sorted((it for it in fanned if pin_y[id(it)] <= mid_y),
                            key=lambda it: pin_y[id(it)], reverse=True)    # nearest-midline first
                down = sorted((it for it in fanned if pin_y[id(it)] > mid_y), key=lambda it: pin_y[id(it)])
            for half, fan in ((up, -1), (down, +1)):       # fan = -1 packs UP, +1 packs DOWN
                cur = mid_y + fan * _GAP
                for it in half:                            # SLOT packing (Y) is by pin order
                    r = _REACH[it["kind"]]
                    cur += fan * (r / 2.0); slot[id(it)] = cur; cur += fan * (r / 2.0 + _GAP)
                    if _GRAV[it["kind"]] == -fan:          # gravity points back toward the IC
                        vconf.add(id(it))
                # DEPTH lanes: a gravity-vs-fan block routes its leg with a Z whose APPROACH runs at
                # the pin's Y out to its lane — a deep lane makes that approach long and cross the
                # shallower blocks' legs. So give conflict blocks the INNERMOST lanes (short approach,
                # short Z); the plain-L blocks take the deeper lanes (their leg is a straight L that
                # crosses nothing at its own pin Y).
                #
                # KNOB ``lane_order`` (oracle-searchable — the ASSIGNMENT lever, since most lethal
                # crossings are between SHORT legs that can only be uncrossed by re-ASSIGNING blocks to
                # lanes, not routed/labelled around; see NEXT_ASSIGNMENT_SEARCH_KICKOFF.md). It picks
                # the WITHIN-HALF lane order; the oracle scores each candidate on the full production
                # lex and keeps the lowest. Default ``conflict_inner`` reproduces the prior sort EXACTLY
                # (byte-identical). ``net_priority`` is the EEschematic / W2 order (power rails get the
                # innermost straight lane, then GND, then named signals, then autonets).
                lo = strategy.get("lane_order", "conflict_inner")
                for k, it in enumerate(sorted(half, key=lambda it: _lane_sort_key(it, lo, vconf, pin_y))):
                    lane[id(it)] = _DEPTH + k * _STEP
            # A divider spans two adjacent pins and is pierced when a fanned block on a
            # NEIGHBOURING pin reaches OUT past its lane (R1@pin4, R11@pin7 crossing the
            # R2/R3 stack on pin 6). Give the divider the DEEPEST lane on its edge so no
            # fanned leg has to cross it; the divider's own two legs run straight out to
            # its adjacent pins (nothing sits at a shallower lane between them).
            # KNOB ``divider_lane`` (oracle-searchable): "deepest" (default — the hand-found win,
            # fanned neighbours don't cross the stack) vs "base" (the old shallow lane). The oracle
            # picks per-IC by wire-score, so the placer no longer hard-codes the tuning.
            if strategy.get("divider_lane", "deepest") == "base":
                for it in dividers:
                    lane[id(it)] = _DEPTH
            else:
                deepest = max((lane[id(it)] for it in fanned), default=_DEPTH - _STEP)
                for i, it in enumerate(dividers):
                    lane[id(it)] = deepest + (i + 1) * _STEP

            # KNOB ``block_offsets`` (the RELOCATOR's actuator — the block-RELOCATION placer the
            # kickoff scoped): a per-REF ``(dslot, dlane)`` nudge applied AFTER the fan's slot/lane
            # assignment, BEFORE bodies are placed — so a block whose body sits in a foreign leg's
            # corridor (the U3 R1 ILIM pull, fanned DOWN into the divider's top-tap passage) can be
            # lifted clear and its OWN leg re-routes through the normal machinery. The relocator
            # search (``_relocate_raked``) picks the nudge by re-measuring the production lex; the
            # oracle's improvement-or-no-op gate keeps it only when it clears a rake netlist-whole.
            # Empty by default ⇒ BYTE-IDENTICAL.
            offsets = strategy.get("block_offsets") or {}
            if offsets:
                for it in grp:
                    ref = _item_primary_ref(it)
                    if ref in offsets:
                        dslot, dlane = offsets[ref]
                        slot[id(it)] = slot.get(id(it), pin_y[id(it)]) + dslot
                        lane[id(it)] = lane.get(id(it), _DEPTH) + dlane

        for i, it in enumerate(grp):
            T_exact = pin_world_position(ic, str(it["pin"]), cat)   # exact pin tip (may be off-grid)
            kind = it["kind"]
            grav, reach = _GRAV[kind], _REACH[kind]
            if not tb:
                # port = the IC-facing pad: body CENTRE at its slot, port a port-offset toward the IC
                # along gravity. Single-pin blocks (decap/pull/indicator) anchor at an END pad
                # (offset = reach/2); the divider anchors at its CENTRAL mid tap (offset = 0), so its
                # legs don't shift half a body and cross the R stack.
                depth = lane[id(it)]
                poff = 0.0 if kind == "fb_divider" else reach / 2.0
                if id(it) in vconf:
                    depth += reach                          # clear the pin row (gravity-vs-fan)
                port = _snap_pt((T_exact[0] + o[0] * depth, slot[id(it)] - grav * poff))
            else:
                # TOP/BOTTOM edge: gravity ∥ the leg, so offset the block SIDEWAYS toward its near
                # corner (the user's "top/bottom fan left/right") and boost depth when gravity points
                # back at the IC, so the leg runs beside the block, not through it.
                toward_ic = (grav * o[1] < 0)
                depth = _DEPTH + i * _STEP + (reach if toward_ic else 0.0)
                side = t if (s_of(it) - centre) >= 0 else (-t[0], -t[1])
                port = _snap_pt((T_exact[0] + o[0] * depth + side[0] * 5.08,
                                 T_exact[1] + o[1] * depth + side[1] * 5.08))
            synth = _SYNTH[kind]
            kwargs = {k: v for k, v in it.items() if k not in ("pin", "kind")}
            blk = synth(geom, parts, cat, anchor_pin=it["pin"], port_world=port, **kwargs)
            blocks.append(blk)
            # wire EVERY port to its OWN IC pin (a divider has two: mid + top). Each pin's outward
            # axis picks the knee orientation, so a port on a different edge still routes cleanly.
            #
            # KNOB ``route_legs`` (oracle-searchable): when ON, DEFER every plain-L leg on this edge
            # and route it with the 2-D leg router AFTER all this edge's bodies are placed — so the
            # router can dodge a sibling body that sits on the leg's run (issue SR-79 R0: the divider's
            # top-tap leg crosses R1's body). vconf legs keep ``_leg_around`` (their own grown-back
            # body needs the inboard-lane Z, not a generic detour). Default path (knob OFF) routes
            # INLINE exactly as before — BYTE-IDENTICAL.
            for net, pworld, ic_pin in blk.ports:
                po = pin_outward_unit(ic, str(ic_pin), cat)
                pT = pin_world_position(ic, str(ic_pin), cat)
                if id(it) in vconf:                   # gravity-vs-fan: leg goes BESIDE the grown-back body
                    # KNOB ``route_vconf`` (A2 — the lethal-mass lever): the vconf leg's default
                    # ``_leg_around`` draws a FIXED inboard-lane Z that is BLIND to siblings, so stacked
                    # vconf pulls on one edge-half cross (U3-left R11×C6; U5-right R23/R24/R25).
                    #   * ``True`` — route the vconf leg with the 2-D router at the end of THIS edge.
                    #     Measured: clears the crossing (U3 7->3) but SHORTS, because the foreign copper
                    #     it must dodge (the DEFERRED motifs' wires) isn't placed until after fanout_place
                    #     RETURNS — the router can't avoid what isn't there yet.
                    #   * ``"last"`` / ``"relocate"`` — STASH the leg on ``geom.deferred_legs`` and place it
                    #     in the ``route_deferred_legs`` post-pass AFTER every motif's copper is down (the
                    #     full geometry visible). ``"last"`` routes a 2-D detour (REFUTED — collinear
                    #     shorts); ``"relocate"`` is the block-RELOCATION placer: keep the gravity-locked
                    #     Z but SEARCH its vertical lane for the column with zero shorts + fewest crossings.
                    # Default OFF keeps ``_leg_around`` — BYTE-IDENTICAL.
                    rv = strategy.get("route_vconf")
                    if rv in ("last", "relocate"):
                        if not hasattr(geom, "deferred_legs"):
                            geom.deferred_legs = []
                        geom.deferred_mode = rv
                        geom.deferred_legs.append(
                            (tuple(blk.refs), net, pworld, po, pT, ic_ref, str(ic_pin)))
                    elif rv:
                        pending_legs.append((blk, net, pworld, ic_pin, po, pT))
                    else:
                        _leg_around(geom, pT, pworld, pT[0] + po[0] * lane[id(it)], net)
                elif strategy.get("route_legs"):
                    pending_legs.append((blk, net, pworld, ic_pin, po, pT))
                else:
                    _l_wire(geom, pT, pworld, net, po)

        # Place-then-route the deferred legs now that every body on this edge is down (route_legs ON).
        # Each leg dodges FOREIGN bodies / pins / wires (its own block's bodies are exempt so the leg
        # to its own pad stays a simple L); this is what cleans the cross-leg clutter on the dense
        # left edges. A pin/body coincident with the leg's own endpoints is auto-exempt in the router.
        for blk, net, pworld, ic_pin, po, pT in pending_legs:
            boxes, pin_pts, wire_obs = _route_obstacles(geom, parts, cat, exclude_refs=blk.refs, net=net)
            own = _port_blocking_own_boxes(blk, parts, cat, pT, pworld, po)
            path = _route_leg_2d(pT, pworld, outward=po, boxes=boxes, pins=pin_pts,
                                 wires=wire_obs, own_boxes=own)
            _emit_path(geom, path, net)

    # Place each decap bank AFTER the fan, outboard of its own rail's edge (clear of the fan). The
    # origin VARIANT is an oracle-searched placement knob (``array_origin``) — the comb's clear spot
    # is the R2/R3 placement residual, so the oracle scores each candidate and keeps the lowest lex.
    origin_variant = strategy.get("array_origin", "outboard")
    for k, arr in enumerate(array_kwargs):
        origin = _clear_array_origin(geom, parts, cat, ic, arr["anchor_pins"], k, len(arr["refs"]),
                                     variant=origin_variant)
        blocks.append(synth_decap_array(geom, parts, cat, ic_ref, origin=origin, **arr))
    return blocks
