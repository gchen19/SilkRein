"""Slice 3c — saturated-edge 2D fan-out machinery (UP/DOWN channel router).

When a single IC pin-edge carries more appendages than its pin span can hold in one staircase
column (u3's left edge: 10 appendages on a 20 mm span — see
``design/greenfield/region_reservation/SLICE3_DESIGN_2026-06-23.md``), the staircase piles, and
its connection legs run at pin-Y straight THROUGH inner-lane sibling bodies (the
``leg_through_sibling_body`` cram). The fix is to REDUCE the on-edge density: spread the
appendages OFF the pin rows into the OPEN AREA above the top pin and below the bottom pin, then
route each one to its IC pin through a clean per-appendage CHANNEL lane.

This module is the MACHINERY only. ``place_edge_fan`` is invoked by the ``build_edge_fan`` toy
directly; it is NOT wired into ``auto_build``/``auto_build_best`` for the corpus (that integration
is the next step), so the 4 clusters + 7 synthetics stay byte-identical.

The split (SLICE3_DESIGN §D point 2b — the user-review primary axis):

  * UP-group   — appendages whose pin sits in the UPPER half of the edge → rows climb ABOVE the
                 top pin into the open area there.
  * DOWN-group — appendages whose pin sits in the LOWER half → rows descend BELOW the bottom pin.

This leaves the MID-edge clear, halves each group's height (so the reserved column is shorter),
and uses the real free space (the same way a human lays out a saturated edge). Each group then
fans into its own region; the channel router (centre-deepest, with an edge-deepest measure-and-
choose fallback) routes each appendage's leg to its IC pin without crossing a foreign wire or
another leg, and without running through a sibling's body.

Geom-local mm. ``o`` (outward) is a cardinal unit; this build targets a HORIZONTAL outward edge
(vertical pin stack), the only saturation case in the corpus — the math generalises but the
caller gates on it.
"""
from __future__ import annotations

from collections import defaultdict

from kicad_mcp.authoring.sch.geometry import pin_world_position, pin_outward_unit, body_world_bbox
from kicad_mcp.authoring.sch_gd._util import _lib_id

from dataclasses import replace

from kicad_mcp.authoring.sch_gd.ir import WireSeg, PowerSym

from motifs import (
    _snap, _snap_pt, _perp, _segs_cross_existing, rail_marker,
)

# The 2-column split (SLICE3_DESIGN §H) is a sound lever for a one-sided fan that can't be made
# planar in one column, but on the corpus's only saturation (u3) it never beats one column AND its
# snapshot/rollback interacts badly with the multi-member trial rollback (a leaked channel leg). It
# is kept (machinery + the toy exercises the geometry) but GATED OFF for the integrated build until
# a fixture actually benefits; flip ``_TWO_COLUMN`` on once one does.
_TWO_COLUMN = False

VPITCH = 7.62          # saturation demand unit (count * VPITCH vs pin span)
ROW_PITCH = 12.7       # vertical spacing BETWEEN fan rows — generous, so a member's body + its
                       # value/ref text clears the next row's (fan OUT into the open area; don't
                       # pack rows tight)
CH_BASE = 5.08         # the first channel lane's X offset outboard of the pin column
CH_STEP = 2.54         # each deeper channel steps this much further out
BODY_GAP = 6.35        # the body column sits this far outboard of the DEEPEST channel
GLYPH_STUB = 2.54      # rail/GND glyph stub off the far pin


def _is_gnd_net(net):
    from auto import _is_gnd
    return bool(net) and _is_gnd(net)


def _is_local_autonet(net):
    """A ``Net-(Ref-PadN)`` auto-generated name = a single internal node (not a global rail). The
    fan's channel leg already bonds such a net to its IC pin, so a separate rail glyph/label on it
    is redundant (and gets pruned, orphaning the stub)."""
    return isinstance(net, str) and net.startswith("Net-(")


def _appendage_pin(a):
    if a.get("kind") == "decap_band":
        return None        # drawn in a band BELOW the IC, not on the pin's edge — don't count it
    return a.get("pin", a.get("pin_a"))


def edge_appendage_demand(parts, cat, anchor, edge, appendages):
    """Per-edge appendage demand on ``anchor`` for the outward octant ``edge``: ``(count,
    needed_height)`` where ``needed_height = count * VPITCH``. Pure measurement — NO drawing.

    ``count`` is the number of ``appendages`` whose pin sits on ``edge``; an appendage with no
    pin (a pinless bulk cap) does not count. ``edge`` is a cardinal outward unit (e.g.
    ``(-1.0, 0.0)`` for a left edge). ``appendages`` is the anchor's full appendage list (the
    decap/pullup/fb_divider/gnd dicts ``_place_anchor`` builds)."""
    ic = parts[anchor]
    count = 0
    for a in appendages:
        pin = _appendage_pin(a)
        if pin is None:
            continue
        try:
            if pin_outward_unit(ic, pin, cat) == tuple(edge):
                count += 1
        except Exception:
            continue
    return count, count * VPITCH


def _pin_span(parts, cat, anchor, edge):
    """The tangential extent (mm) of ``anchor``'s pins on ``edge`` — max-min along the edge's
    tangent. 0 if <2 pins."""
    ic = parts[anchor]
    t = _perp(tuple(edge))
    coords = []
    for pn in cat.pin_numbers(_lib_id(ic)):
        try:
            if pin_outward_unit(ic, pn, cat) != tuple(edge):
                continue
            P = _snap_pt(pin_world_position(ic, pn, cat))
            coords.append(P[0] * t[0] + P[1] * t[1])
        except Exception:
            continue
    return (max(coords) - min(coords)) if len(coords) >= 2 else 0.0


def saturated_edges(parts, cat, anchor, appendages, *, span_factor=1.5, min_count=5):
    """The set of outward edges of ``anchor`` that are SATURATED — too dense for a single
    staircase column. An edge is saturated iff ``needed_height > span_factor * pin_span`` AND
    ``count >= min_count`` (SLICE3_DESIGN §E: ``demand > 1.5*span AND n >= 5``). Pure measurement.

    ``count`` is the number of fan-drawable appendage pins on the edge (``_appendage_pin``). With
    the PLACE-AT-PIN rule every decap/pull/divider/indicator sits on its own pin, so a busy edge
    (u3's RIGHT: 2 PMID decaps + 2 i2c pulls + GND + the STAT indicator = 6) registers naturally —
    no special-casing of the buck/band needed. Returns cardinal outward tuples."""
    ic = parts[anchor]
    by_edge = defaultdict(int)
    for a in appendages:
        pin = _appendage_pin(a)
        if pin is None:
            continue
        try:
            by_edge[pin_outward_unit(ic, pin, cat)] += 1
        except Exception:
            continue
    out = set()
    for edge, count in by_edge.items():
        span = _pin_span(parts, cat, anchor, edge)
        needed = count * VPITCH
        if count >= min_count and needed > span_factor * span:
            out.add(edge)
    return out


# --------------------------------------------------------------------------------------------
# The fan placer.
# --------------------------------------------------------------------------------------------

def _draw_appendage_at(geom, parts, cat, anchor, a, channel_x, body_x, row_y, *, seen_pin_net):
    """Place ONE appendage's body in the fan body-column (a HORIZONTAL part at ``(body_x, row_y)``,
    near-pin = the connection pad facing the channels, far-pin = rail/GND facing OUTBOARD with its
    glyph stubbed further outboard), and route its connection leg from the IC pin through the
    CHANNEL lane at ``channel_x`` to the near-pin.

    The body sits OUTBOARD of every channel (``body_x`` is past the deepest channel), so the long
    vertical leg run stays in the thin channel column, clear of every sibling body — never the
    pin-Y straight-across run that is the ``leg_through_sibling_body`` cram. GND glyphs / rail
    markers ride the spread bodies (outboard) so they never collide with the channels or the IC
    pins. Honours ``seen_pin_net`` (one rail glyph per (net,pin)) so co-pin decaps merge. Returns
    the channel-leg SEGMENTS for the planarity check, or None if the kind is unsupported."""
    ic = parts[anchor]
    pin = _appendage_pin(a)
    T = _snap_pt(pin_world_position(ic, pin, cat))
    o = pin_outward_unit(ic, pin, cat)          # outward (e.g. (-1,0) for a left edge)
    kind = a["kind"]
    if kind == "decap":
        near, far_pin, far_net, conn_net = _place_two_pin(
            geom, parts, cat, a["ref"], (body_x, row_y), o,
            near_pad=a.get("rail_r_pin"), near_net=a["net"], far_net="GND")
        # Each fanned decap ties its rail pad to the rail by its OWN by-name glyph (a power symbol
        # / net label bonds by NAME, so two co-pin decaps in SEPARATE fan channels are both whole —
        # unlike the staircase, where co-pin decaps share one wired glyph). seen_pin_net is still
        # tracked (so the integration step can dedup the VISUAL glyph for a TRUE shared-junction
        # merge), but the glyph is never SUPPRESSED here — suppressing it without a shared wire
        # islands the second cap (the net-merge/islanding guard the toy's netlist check enforces).
        seen_pin_net.add((a["net"], pin))
        # The rail glyph/label is the by-name bond for a co-pin decap pair sharing a GLOBAL rail
        # (+3V0/+BATT/...). But when the decap's rail net is an auto-named LOCAL stub
        # (``Net-(C5-Pad1)`` = a single internal node already bonded to the IC pin by THIS decap's
        # channel leg), the label is redundant — and auto_build's ``_redundant_local`` prune drops
        # it, orphaning the stub wire (an ERC unconnected_wire_endpoint). Skip the glyph for those
        # local stubs; the channel leg IS the connection.
        if not _is_local_autonet(a["net"]):
            _rail_glyph_outboard(geom, near, o, a["net"])         # rail glyph off the near pad
        _gnd_glyph_outboard(geom, far_pin, o)                     # GND glyph off the far pad
    elif kind == "pullup":
        near, far_pin, far_net, conn_net = _place_two_pin(
            geom, parts, cat, a["ref"], (body_x, row_y), o,
            near_pad=("2" if str(a.get("rail_r_pin", "1")) == "1" else "1"),
            near_net=a["io"], far_net=a["rail"])
        if _is_gnd_net(a["rail"]):
            _gnd_glyph_outboard(geom, far_pin, o)
        else:
            _rail_glyph_outboard(geom, far_pin, o, a["rail"])
    elif kind == "fb_divider":
        near, conn_net = _place_divider(geom, parts, cat, a, (body_x, row_y), o)
    else:
        return None
    legs = _channel_leg(geom, T, channel_x, near, conn_net)
    return legs


def _place_two_pin(geom, parts, cat, ref, center, o, *, near_pad, near_net, far_net):
    """Place a 2-pin passive HORIZONTALLY at ``center`` with its NEAR pad (``near_net``) facing the
    IC (along -o, toward the channels) and its FAR pad (``far_net``) outboard (along o). Returns
    ``(near_world, far_world, far_net, near_net)``. Pad-aware: ``near_pad`` is the spec's pad on
    ``near_net`` (so the (ref,pin)-keyed netlist lands), defaulting to the nearer pad by geometry."""
    cx, cy = _snap_pt(center)
    # horizontal: rot 270 stands a Device:C/R so pin1/pin2 run along X
    parts[ref] = replace(parts[ref], at_mm=(cx, cy), rotation_deg=270.0)
    pw = lambda n: _snap_pt(pin_world_position(parts[ref], n, cat))
    nums = list(cat.pin_numbers(_lib_id(parts[ref])))
    if near_pad is None or str(near_pad) not in [str(x) for x in nums]:
        near_pad = min(nums, key=lambda n: (pw(n)[0] - (cx - o[0] * 5)) ** 2)
    far_pad = next(n for n in nums if str(n) != str(near_pad))
    # NEAR pad must be on the IC side (toward -o); flip 180 if it isn't
    if (pw(near_pad)[0] - cx) * (-o[0]) < (pw(far_pad)[0] - cx) * (-o[0]):
        parts[ref] = replace(parts[ref], rotation_deg=90.0)
    geom.part_poses[ref] = (parts[ref].at_mm, parts[ref].rotation_deg)
    return pw(near_pad), pw(far_pad), far_net, near_net


def _place_divider(geom, parts, cat, a, center, o):
    """Place an FB divider as a VERTICAL 2-R stack at the fan body row: Rtop above, Rbot below, the
    FB tap on the IC side (-o). top_net (rail) glyph above Rtop, GND glyph below Rbot. Returns
    ``(tap_world, mid_net)`` — the tap is the channel leg's target."""
    cx, cy = _snap_pt(center)
    rtop, rbot = a["rtop"], a["rbot"]
    top_net, gnd_net, mid_net = a["top_net"], a["gnd"], a["mid"]
    # the tap sits on the IC side of the stack; the Rs stand vertical centred above/below it
    tap = _snap_pt((cx, cy))
    parts[rtop] = replace(parts[rtop], at_mm=_snap_pt((cx, cy - (2.54 + 3.81))), rotation_deg=0.0)
    parts[rbot] = replace(parts[rbot], at_mm=_snap_pt((cx, cy + (2.54 + 3.81))), rotation_deg=0.0)
    tp = lambda r, n: _snap_pt(pin_world_position(parts[r], n, cat))
    t1, t2 = tp(rtop, "1"), tp(rtop, "2")
    r_rail, r_top_mid = (t1, t2) if t1[1] < t2[1] else (t2, t1)
    b1, b2 = tp(rbot, "1"), tp(rbot, "2")
    r_bot_mid, r_gnd = (b1, b2) if b1[1] < b2[1] else (b2, b1)
    geom.part_poses[rtop] = (parts[rtop].at_mm, 0.0)
    geom.part_poses[rbot] = (parts[rbot].at_mm, 0.0)
    geom.wires.append(WireSeg(a=tap, b=r_top_mid, net=mid_net))
    geom.wires.append(WireSeg(a=tap, b=r_bot_mid, net=mid_net))
    rail_marker(geom, _snap_pt((r_rail[0], r_rail[1] - GLYPH_STUB)), top_net, (0.0, -1.0))
    geom.wires.append(WireSeg(a=r_rail, b=_snap_pt((r_rail[0], r_rail[1] - GLYPH_STUB)), net=top_net))
    geom.power_symbols.append(PowerSym(at=r_gnd, net=gnd_net, outward=(0.0, 1.0)))
    return tap, mid_net


def _rail_glyph_outboard(geom, pad, o, net):
    """A rail marker on a short same-net stub OUTBOARD (along o) of ``pad`` — off the body, clear
    of the channels."""
    end = _snap_pt((pad[0] + o[0] * GLYPH_STUB, pad[1] + o[1] * GLYPH_STUB))
    if end != pad:
        geom.wires.append(WireSeg(a=pad, b=end, net=net))
    rail_marker(geom, end, net, o)


def _gnd_glyph_outboard(geom, pad, o):
    """A GND power symbol stubbed OUTBOARD of ``pad`` (pointing along o, off the body)."""
    from motifs import _glyph_rotation_along
    end = _snap_pt((pad[0] + o[0] * GLYPH_STUB, pad[1] + o[1] * GLYPH_STUB))
    if end != pad:
        geom.wires.append(WireSeg(a=pad, b=end, net="GND"))
    geom.power_symbols.append(PowerSym(at=end, net="GND", outward=o,
                                       rotation=_glyph_rotation_along("GND", o)))


def _pt_eq(a, b, tol=0.05):
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def _channel_leg(geom, T, channel_x, near, conn_net):
    """Draw IC pin ``T`` → channel knee ``(channel_x, T_y)`` → vertical in the channel to the
    body's near-pin row → into ``near``. The horizontal runs are SHORT (the T row + the near row
    only); the long vertical run stays in the channel column, clear of every sibling body (which
    sit one BODY_GAP further outboard). Returns the drawn segments."""
    knee1 = _snap_pt((channel_x, T[1]))            # out to the channel at the pin row
    knee2 = _snap_pt((channel_x, near[1]))         # up/down the channel to the body row
    segs = []
    for sa, sb in ((T, knee1), (knee1, knee2), (knee2, near)):
        if not _pt_eq(sa, sb):
            geom.wires.append(WireSeg(a=sa, b=sb, net=conn_net))
            segs.append((sa, sb))
    return segs


def place_edge_fan(geom, parts, cat, anchor, edge, appendages, canvas, *,
                   seen_pin_net=None, vpitch=ROW_PITCH, verbose=False):
    """The UP/DOWN 2D fan for a SATURATED outward ``edge`` of ``anchor`` (SLICE3_DESIGN §D 2b).

    Splits ``edge``'s appendages into an UP-group (pins in the upper half → bodies fan ABOVE the
    top pin) and a DOWN-group (lower half → bodies fan BELOW the bottom pin), each fanning into
    the open area so the mid-edge stays clear. Each appendage's body is placed at a distinct fan
    ROW (vpitch apart) and its leg routed to the IC pin through a per-appendage CHANNEL lane (a
    distinct X just outboard of the pins), chosen with ``canvas.first_free`` /
    ``is_free(include_phase1=True)`` so no leg crosses a foreign wire, another leg, or a sibling
    body (``_segs_cross_existing``). Centre-deepest channel nesting, with an edge-deepest measure-
    and-choose fallback when a row-horizontal still crosses a deeper vertical.

    Reservation-aware: rejects any row/channel overlapping ``canvas.reservations_except(owner)``
    (the buck band below / bootstrap above), so the fan never reaches into them — the literal fix
    for the first-pass "fan spreads into the buck/bootstrap zone" net-merge break.

    seen_pin_net: the (net,pin) set so co-pin decaps share ONE rail glyph (carried across the
    staircase + fan). A fresh set is used if None. Returns a report dict (groups, rows, channels,
    leg-cross count) for the toy to assert on. ONLY the toy calls this — NOT auto_build."""
    if seen_pin_net is None:
        seen_pin_net = set()
    edge = tuple(edge)
    ic = parts[anchor]
    # The up-front demand reservation for this edge (``_reserve_phase1``) is owned by the
    # PHASE1-prefixed tag ``p1:edgefan:<edge>``. Match it EXACTLY so ``reservations_except(owner)``
    # excludes the fan's OWN reservation — otherwise the fan treats its own reserved column as an
    # obstacle and sends the whole DOWN group UP (the all-UP left-column regression). Other motifs'
    # reservations (bootstrap/buck/indicator/the OTHER edge's fan) are still seen as obstacles.
    from canvas import PHASE1
    owner = f"{PHASE1}edgefan:{edge}"

    apps = _edge_appendages_explicit(parts, cat, anchor, edge, appendages)
    if not apps:
        return {"placed": 0, "up": 0, "down": 0, "leg_crosses": 0, "rows": []}

    # Bare GND pins don't FAN (no body) — give each its own outboard glyph ON its pin, out of the
    # row allocation, and count it placed. The real fan handles the body-bearing appendages.
    gnd_placed = 0
    from motifs import gnd_pin_glyph
    for a in list(apps):
        if a["kind"] == "gnd":
            gnd_pin_glyph(geom, parts, cat, anchor, _appendage_pin(a), a.get("net", "GND"))
            apps.remove(a)
            gnd_placed += 1
    if not apps:
        return {"placed": gnd_placed, "up": 0, "down": 0, "leg_crosses": 0, "rows": []}

    # Split by SHEET Y (world y): "up" = above the top pin (open region above the cluster), "down"
    # = below the bottom pin. This is the primary spreading axis (SLICE3_DESIGN §D 2b) — it uses
    # the real free space above/below the pin stack and leaves the mid-edge clear.
    def pin_world_y(a):
        return _snap_pt(pin_world_position(ic, _appendage_pin(a), cat))[1]
    apps.sort(key=pin_world_y)
    ys = [pin_world_y(a) for a in apps]
    y_top, y_bot = min(ys), max(ys)
    y_mid = (y_top + y_bot) / 2.0
    up = [a for a in apps if pin_world_y(a) <= y_mid]      # fan ABOVE the top pin
    down = [a for a in apps if pin_world_y(a) > y_mid]     # fan BELOW the bottom pin

    # reservations the fan must avoid (buck band below / bootstrap above), if a canvas carries them
    obstacles = canvas.reservations_except(owner) if canvas is not None else []
    # On a real cluster the DOWN region below the bottom fan pin is often already taken by the buck
    # output stage (SYS/L1 fans LEFT off the bottom pin), and the bootstrap takes the UP region
    # above the top pin — both drawn BEFORE the fan. A down-group fanning into the buck merges nets
    # (the first-pass +BATT-into-+VSYS break). So fold the live OCCUPIED geometry (foreign bodies +
    # wires, not the IC and not parts this fan owns) into the obstacle set, and if a group's
    # projected fan region overlaps an obstacle, send those members to the OTHER group instead —
    # the open region — so the fan stops where the buck/bootstrap begin (SLICE3_DESIGN §D 2b/3).
    own_refs = {anchor}
    for a in apps:
        from oracle import _appendage_part_refs
        own_refs |= _appendage_part_refs(a)
    occ_obstacles = []
    occ_wires = []                  # foreign WIRES only — the channel legs must clear THESE (a
                                    # channel crossing a foreign-net wire endpoint MERGES the nets)
    if canvas is not None:
        for bx, kind, ow in canvas.occupied:
            if ow in own_refs or kind == "glyph":
                continue
            occ_obstacles.append((bx, ow))
            if kind == "wire":
                occ_wires.append((bx, ow))
    all_obstacles = obstacles + occ_obstacles

    def _group_region(members, grow_dir, start_y):
        """A coarse box for where a group's bodies will land (the side fan column + its rows),
        for the OVERLAP test that reassigns blocked members to the other group."""
        px = _snap_pt(pin_world_position(ic, _appendage_pin(members[0]), cat))[0]
        x_out = px + tuple(edge)[0] * (CH_BASE + len(members) * CH_STEP + BODY_GAP + 7.62)
        x0, x1 = sorted((px, x_out))
        h = sum(_member_height(a) for a in members) + 1.5 * vpitch
        ya = start_y
        yb = start_y + grow_dir * h
        y0, y1 = sorted((ya, yb))
        return (x0, y0, x1, y1)

    def _blocked(box):
        return any(_box_overlap(box, bx) for bx, _o in all_obstacles)

    def _clear_base_ch(members, grow_dir, start_y):
        """The shallowest channel offset (outboard of the pin column) that clears every foreign
        WIRE lying in this group's LEG ZONE — the band between the pin row and the first body row,
        which the channel legs cross. On u3's down group the SYS ``+VSYS`` output stub sits one
        pitch below the bottom fan pin; a channel at the default ``CH_BASE`` would cross it and
        merge BAT↔+VSYS. Pushing the whole channel nest OUTBOARD of the stub's reach routes the
        down legs clear (a wider but planar fan), so the down region IS usable — the fan balances
        up/down instead of piling into one all-UP column. NO-OP when no foreign wire intrudes."""
        base_ch = CH_BASE
        if not occ_wires:
            return base_ch
        base_row = start_y + grow_dir * 1.5 * vpitch
        y0, y1 = sorted((start_y, base_row))
        px = _snap_pt(pin_world_position(ic, _appendage_pin(members[0]), cat))[0]
        ed = tuple(edge)[0]
        for bx, _net in occ_wires:
            if bx[3] < y0 - 1.27 or bx[1] > y1 + 1.27:    # not in the leg-zone y-band
                continue
            reach = (px - bx[0]) if ed < 0 else (bx[2] - px)   # the wire's outward reach from px
            if reach >= 0:
                base_ch = max(base_ch, reach + CH_STEP)
        return base_ch

    # Test the BODY region (start at the body row), NOT the leg zone: the gap between the bottom
    # fan pin and the first body is crossed only by the (outboard-cleared) channel legs, so a
    # foreign wire THERE — u3's SYS ``+VSYS`` output stub one pitch below the bottom fan pin —
    # must NOT veto the whole group. ``_clear_base_ch`` routes the legs around it.
    #
    # PIN-HALF FAN-DOWN (the user's rule): a bottom-half pin's companion fans DOWN into the open
    # area below the IC, a top-half pin's UP — the natural, short-wire layout. The OLD resolver
    # flipped the WHOLE down-group UP the moment ANY obstacle clipped its coarse body box; on u3
    # one buck output decap (C7) sits right at the first down row, so all of pins 6/7/8 (the TS
    # divider, QON pull, BAT decap) were forced up — the tall all-up left column the user flagged.
    # Instead, SHIFT the fan PAST a small inboard obstacle: push the group's start row along its
    # grow direction until its body region clears, and only flip to the other side when no clear
    # start exists within ``max_push`` (a genuinely occupied region — the buck band proper).
    def _clear_start(members, grow_dir, start_y, max_push=3.0 * vpitch):
        if not members:
            return start_y
        ms = sorted(members, key=pin_world_y, reverse=(grow_dir < 0))
        s, pushed = start_y, 0.0
        while pushed <= max_push + 1e-6:
            if not _blocked(_group_region(ms, grow_dir, s + grow_dir * 1.5 * vpitch)):
                return s
            s += grow_dir * (vpitch / 2.0)
            pushed += vpitch / 2.0
        return None

    down_start = _clear_start(down, +1.0, y_bot) if down else y_bot
    up_start = _clear_start(up, -1.0, y_top) if up else y_top
    if down and down_start is None:        # down region truly occupied → fall back to UP
        up, down, down_start = up + down, [], y_bot
        up_start = _clear_start(up, -1.0, y_top) or y_top
    if up and up_start is None:            # UP also occupied: relocate to DOWN only if DOWN is open
        down_start2 = _clear_start(up, +1.0, y_bot)
        if not down and down_start2 is not None:
            down, up, down_start, up_start = up, [], down_start2, y_top
        else:
            up_start = y_top               # least-bad: keep UP at its natural start

    report = {"up": len(up), "down": len(down), "placed": gnd_placed,
              "leg_crosses": 0, "rows": [], "all_up": down == [], "all_down": up == []}

    # Fan each group. UP rows climb upward from the top pin; DOWN rows descend from the bottom pin.
    # Within a group, order by pin so legs stay short; assign channels centre-deepest then verify.
    for group, grow_dir, start_y in (("up", -1.0, up_start), ("down", +1.0, down_start)):
        grp0 = up if group == "up" else down
        if not grp0:
            continue
        n = len(grp0)
        # rows step OUTWARD past the first pin row, leaving a clear gap (1.5*vpitch) so the first
        # body + its rail/GND glyph + value text clears the pin row it fans off.
        base_row = start_y + grow_dir * 1.5 * vpitch
        # shallowest channel offset that clears any foreign wire in this group's leg zone (the SYS
        # output stub for u3's down group) so its legs route around it instead of merging.
        grp_base_ch = _clear_base_ch(grp0, grow_dir, start_y)
        # MEASURE-AND-CHOOSE over BOTH the row order (which pin maps to the nearest fan row) and the
        # channel depth nesting. A balanced up/down split is planar with the nearest-pin-nearest-row
        # rule, but a one-sided fan (the whole edge forced UP because the buck blocks DOWN — u3) is
        # only planar when the row order matches the channel nesting; the cluster gives the wrong
        # default. So try both row orders × both depth orderings and keep the cleanest (fewest leg
        # crosses), the same self-correcting strategy the channel router already used.
        best = None
        for row_rev in (group == "up", group != "up"):
            members = sorted(grp0, key=pin_world_y, reverse=row_rev)
            for ordering in ("centre_deepest", "edge_deepest"):
                depths = _channel_depths(n, ordering)
                placed, crosses, rows = _route_group(
                    geom, parts, cat, anchor, edge, members, base_row, grow_dir, vpitch,
                    depths, canvas, obstacles, seen_pin_net, trial=True, base_ch=grp_base_ch)
                if best is None or crosses < best[2]:
                    best = (members, depths, crosses)
                if crosses == 0:
                    break
            if best[2] == 0:
                break
        members, depths, best_crosses = best
        # If one column can't be made planar (a one-sided fan whose pins span the whole edge —
        # u3's 6 left appendages all forced UP because the buck blocks the DOWN region), the
        # bottom pins' deep-channel legs cross the shallower verticals no matter the ordering.
        # SPLIT into TWO columns (SLICE3_DESIGN §H): the pins nearest the fan exit fan into an
        # INNER column, the farther pins into an OUTER column placed past the inner bodies. Each
        # column then carries a CONTIGUOUS pin range, so its own legs nest planar and the two
        # columns' legs stay disjoint (inner horizontals are all on the exit side of the pin span,
        # outer channels are outboard of the inner bodies). Keep it only if it measures cleaner.
        two_col = None
        if best_crosses > 0 and n >= 5 and _TWO_COLUMN:
            # try 2-column on a snapshot; roll back so the chosen layout (this or the 1-column
            # below) draws exactly once.
            snap = _geom_snapshot(geom, parts, seen_pin_net)
            tc = _try_two_columns(
                geom, parts, cat, anchor, edge, grp0, base_row, grow_dir, vpitch,
                canvas, obstacles, seen_pin_net, pin_world_y, group)
            _geom_restore(geom, parts, seen_pin_net, snap)
            if tc is not None and tc[0] < best_crosses:
                two_col = True
        if two_col:
            tc = _try_two_columns(
                geom, parts, cat, anchor, edge, grp0, base_row, grow_dir, vpitch,
                canvas, obstacles, seen_pin_net, pin_world_y, group)
            report["leg_crosses"] += tc[0]
            report["placed"] += tc[1]
            report["rows"] += tc[2]
            if verbose:
                print(f"  fan {group}: {tc[1]} placed via 2-column, {tc[0]} leg-crosses")
        else:
            placed, crosses, rows = _route_group(
                geom, parts, cat, anchor, edge, members, base_row, grow_dir, vpitch,
                depths, canvas, obstacles, seen_pin_net, trial=False, base_ch=grp_base_ch)
            report["placed"] += placed
            report["leg_crosses"] += crosses
            report["rows"] += rows
            if verbose:
                print(f"  fan {group}: {placed} placed (1-column), {crosses} leg-crosses")
    return report


def _try_two_columns(geom, parts, cat, anchor, edge, members, base_row, grow_dir, vpitch,
                     canvas, obstacles, seen_pin_net, pin_world_y, group):
    """Route a one-sided fan as TWO outboard-nested columns. Split the (pin-Y-sorted) members so
    the half nearest the fan EXIT goes inner, the far half outer; the outer column's channels +
    bodies start past the inner bodies (a larger ``base_ch``). Each column is routed with the same
    measure-and-choose (row order × channel depth). Returns ``(crosses, placed, rows)`` for the
    COMMITTED draw, or None if it doesn't beat one column. The two halves' legs are disjoint by
    construction (the exit side carries the inner horizontals; the outer channels are outboard)."""
    by_pin = sorted(members, key=pin_world_y)
    # the exit is at the TOP for an up-fan (rows climb above y_top) / BOTTOM for a down-fan; the
    # half nearest the exit is the inner column.
    if group == "up":
        inner, outer = by_pin[: len(by_pin) // 2], by_pin[len(by_pin) // 2:]
    else:
        outer, inner = by_pin[: len(by_pin) // 2], by_pin[len(by_pin) // 2:]
    if not inner or not outer:
        return None
    # outer column's channels start past the inner bodies: inner uses depths 0..len(inner)-1 from
    # CH_BASE; the inner body column sits at CH_BASE+(len(inner)-1)*CH_STEP+BODY_GAP+3.81, so the
    # outer base_ch begins one BODY_GAP beyond that.
    inner_body_off = CH_BASE + (len(inner) - 1) * CH_STEP + BODY_GAP + 7.62
    outer_base_ch = inner_body_off + CH_BASE
    # The outer column's rows START past the inner column's rows (stacked FURTHER along grow_dir),
    # so the two columns occupy disjoint row bands — without this they overlap at the same rows and
    # the outer body-entry horizontals cross the inner channels (the 3-cross first try). The inner
    # band is len(inner) rows tall (a 2-row fb_divider counts double); add a 1-row gap.
    inner_band = sum(_member_height(a) for a in inner) + 1.5 * vpitch
    outer_base_row = base_row + grow_dir * inner_band

    total_crosses, total_placed, total_rows = 0, 0, []
    for col, base_ch, col_base_row in ((inner, CH_BASE, base_row),
                                       (outer, outer_base_ch, outer_base_row)):
        nc = len(col)
        best = None
        for row_rev in (group == "up", group != "up"):
            cm = sorted(col, key=pin_world_y, reverse=row_rev)
            for ordering in ("centre_deepest", "edge_deepest"):
                depths = _channel_depths(nc, ordering)
                _p, crosses, _r = _route_group(
                    geom, parts, cat, anchor, edge, cm, col_base_row, grow_dir, vpitch,
                    depths, canvas, obstacles, seen_pin_net, trial=True, base_ch=base_ch)
                if best is None or crosses < best[2]:
                    best = (cm, depths, crosses)
                if crosses == 0:
                    break
            if best[2] == 0:
                break
        cm, depths, _c = best
        placed, crosses, rows = _route_group(
            geom, parts, cat, anchor, edge, cm, col_base_row, grow_dir, vpitch,
            depths, canvas, obstacles, seen_pin_net, trial=False, base_ch=base_ch)
        total_crosses += crosses
        total_placed += placed
        total_rows += rows
    return (total_crosses, total_placed, total_rows)


def _edge_appendages_explicit(parts, cat, anchor, edge, appendages):
    ic = parts[anchor]
    out = []
    for a in appendages:
        pin = _appendage_pin(a)
        if pin is None:
            continue
        try:
            if pin_outward_unit(ic, pin, cat) == tuple(edge):
                out.append(a)
        except Exception:
            continue
    return out


def _box_overlap(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _member_height(a):
    """The vertical band (mm) a fan member occupies = its row spacing. A 2-R fb_divider stack is
    ~2 rows tall; a single decap/pull is one ``ROW_PITCH`` row. ROW_PITCH is generous so adjacent
    rows' bodies + value text don't graze (fan OUT, not packed)."""
    return 2.0 * ROW_PITCH if a["kind"] == "fb_divider" else ROW_PITCH


def _channel_depths(n, ordering):
    """Assign a channel DEPTH index (0 = shallowest, nearest the pins) to each of ``n`` members,
    by their position in the (already pin-ordered) list.

    centre-deepest: the member nearest the cluster edge (index 0) is shallowest; depth grows
    monotonically outward. edge-deepest: reversed (the farthest member is shallowest)."""
    if ordering == "centre_deepest":
        return list(range(n))
    return list(range(n - 1, -1, -1))


def _geom_snapshot(geom, parts, seen_pin_net):
    """Snapshot enough to roll back a whole multi-group draw (the 2-column trial)."""
    return (len(geom.wires), len(geom.power_symbols), len(geom.labels),
            dict(geom.part_poses), dict(parts), set(seen_pin_net))


def _geom_restore(geom, parts, seen_pin_net, snap):
    w0, ps0, lb0, poses, parts_snap, spn = snap
    del geom.wires[w0:]
    del geom.power_symbols[ps0:]
    del geom.labels[lb0:]
    geom.part_poses.clear(); geom.part_poses.update(poses)
    parts.clear(); parts.update(parts_snap)
    seen_pin_net.clear(); seen_pin_net.update(spn)


def _route_group(geom, parts, cat, anchor, edge, members, base_row, grow_dir, vpitch,
                 depths, canvas, obstacles, seen_pin_net, *, trial, base_ch=CH_BASE):
    """Place + route one fan group. Each member i: body at row ``base_row + i*grow_dir*vpitch``,
    leg via a channel at depth ``depths[i]``. ``trial`` rolls back all drawn geometry (so the
    caller can measure-and-choose channel ordering without committing).

    ``base_ch`` is the shallowest channel's outboard offset (defaults to ``CH_BASE``); a SECOND
    fan column passes a larger ``base_ch`` so its channels + bodies sit OUTBOARD of the first
    column's bodies, keeping the two columns' legs disjoint (the 2-column split for a one-sided
    saturated edge whose single column can't be made planar — SLICE3_DESIGN §H).

    Returns ``(placed, leg_crosses, rows)``. A leg crosses if its segments cross an EXISTING
    foreign-net wire (``_segs_cross_existing``) or a sibling appendage body (segment-vs-bbox)."""
    ic = parts[anchor]
    o = tuple(edge)
    # snapshot for trial rollback
    w0 = len(geom.wires)
    ps0 = len(geom.power_symbols)
    lb0 = len(geom.labels)
    pose_snap = dict(geom.part_poses)
    part_snap = {}
    spn_snap = set(seen_pin_net)

    n = len(members)
    # The body column sits OUTBOARD of the DEEPEST channel (one shared X for the group's bodies),
    # so every channel leg's long vertical run stays inboard of the bodies. The reference pin X is
    # the edge's pin column (all pins share it on a single-row connector); use the first member's.
    px = _snap_pt(pin_world_position(ic, _appendage_pin(members[0]), cat))[0]
    deepest = max(depths) if depths else 0
    body_x = _snap(px + o[0] * (base_ch + deepest * CH_STEP + BODY_GAP + 3.81))
    group_h = sum(_member_height(a) for a in members)
    # If the reserved buck/bootstrap zone overlaps the body column, step it further outboard.
    if obstacles:
        for _ in range(8):
            col = (body_x - 3.81, min(base_row, base_row + grow_dir * group_h),
                   body_x + 3.81, max(base_row, base_row + grow_dir * group_h))
            if all(not _box_overlap(col, bx) for bx, _ow in obstacles):
                break
            body_x = _snap(body_x + o[0] * CH_STEP)

    placed, crosses, rows = 0, 0, []
    from oracle import _appendage_part_refs
    # Rows advance by each member's HEIGHT (a 2-R fb_divider stack is ~2 rows tall), so a tall
    # appendage doesn't overlap its neighbours (the divider-crams-R3/C3 collision). Each member's
    # row is the CENTRE of its allotted band.
    cursor = base_row
    for i, a in enumerate(members):
        h = _member_height(a)
        row_y = _snap(cursor + grow_dir * (h / 2.0))
        cursor = _snap(cursor + grow_dir * h)
        T = _snap_pt(pin_world_position(ic, _appendage_pin(a), cat))
        depth = depths[i]
        channel_x = _snap(px + o[0] * (base_ch + depth * CH_STEP))
        # record pre-draw part poses for the refs this appendage will move
        for r in _appendage_part_refs(a):
            if r in parts and r not in part_snap:
                part_snap[r] = (parts[r], geom.part_poses.get(r))
        nbefore = len(geom.wires)
        legs = _draw_appendage_at(geom, parts, cat, anchor, a, channel_x, body_x, row_y,
                                  seen_pin_net=seen_pin_net)
        if legs is None:
            continue
        placed += 1
        cx = channel_x
        # planarity: do this appendage's CHANNEL legs cross a foreign wire (pre-group OR an
        # already-drawn sibling leg in THIS group) or run through a sibling body? Exclude this
        # member's OWN just-drawn wires (indices >= nbefore) so a leg never flags itself.
        net = _leg_net(a)
        if _segs_cross_existing_excluding(geom, legs, net, nbefore):
            crosses += 1
        elif _legs_through_sibling(geom, parts, cat, anchor, a, legs, members):
            crosses += 1
        rows.append({"ref": _appendage_part_refs_first(a), "row_y": row_y, "channel_x": cx})

    if trial:
        # roll back EVERYTHING this group drew
        del geom.wires[w0:]
        del geom.power_symbols[ps0:]
        del geom.labels[lb0:]
        geom.part_poses.clear()
        geom.part_poses.update(pose_snap)
        for r, (p, _pose) in part_snap.items():
            parts[r] = p
        seen_pin_net.clear()
        seen_pin_net.update(spn_snap)
    return placed, crosses, rows


def _leg_net(a):
    """The net an appendage's connection leg carries (for the foreign-cross test)."""
    if a["kind"] == "decap":
        return a["net"]
    if a["kind"] == "pullup":
        return a["io"]
    if a["kind"] == "fb_divider":
        return a["mid"]
    return None


def _segs_cross_existing_excluding(geom, segs, net, w_before):
    """Like ``_segs_cross_existing`` but only against wires that existed BEFORE this group started
    drawing (index < ``w_before``) — so a member doesn't flag its OWN just-drawn legs."""
    # temporarily view only the pre-existing wires
    saved = geom.wires
    try:
        geom.wires = saved[:w_before]
        return _segs_cross_existing(geom, segs, net)
    finally:
        geom.wires = saved


def _appendage_part_refs_first(a):
    from oracle import _appendage_part_refs
    refs = sorted(_appendage_part_refs(a))
    return refs[0] if refs else a.get("kind")


def _legs_through_sibling(geom, parts, cat, anchor, a, legs, members):
    """True if any of this appendage's leg segments runs through a SIBLING appendage's body bbox
    (the leg_through_sibling_body signature, measured live during routing)."""
    from oracle import _appendage_part_refs, _seg_crosses_box
    own = _appendage_part_refs(a)
    for sib in members:
        if sib is a:
            continue
        for r in _appendage_part_refs(sib):
            if r in own or r not in parts:
                continue
            try:
                box = body_world_bbox(parts[r], _lib_id(parts[r]), cat)
            except Exception:
                continue
            for (sa, sb) in legs:
                if _seg_crosses_box(sa, sb, box):
                    return True
    return False
