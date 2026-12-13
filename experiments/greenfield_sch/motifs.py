"""Constructive schematic motifs — clean by construction (greenfield H1).

A motif takes connectivity INTENT (this cap decouples that IC pin) + pin
geometry, and emits a complete legible sub-drawing: cap placed against the pin
at the correct rotation, GND symbol outboard, VCC tie, and a straight collinear
wire. No scorer, no nudging — the geometry is correct because it's derived from
the pin's outward direction, not repaired after a random placement.

Disposable prototype. Reuses sch_gd geometry helpers + serialize only.
"""
from __future__ import annotations

import math
from dataclasses import replace

from kicad_mcp.authoring.sch.geometry import (
    pin_world_position, pin_outward_unit, body_world_bbox,
)
from kicad_mcp.authoring.sch_gd._util import _catalog_for, _lib_id
from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg, PowerSym, LabelGlyph


def _io_label_orient(o):
    """(rotation_deg, justify) so an IO net label anchored at a pin tip grows its
    text OUTWARD (off the owning body) in BOTH the serializer AND the detector's
    text-bbox model. The detector collapses rot 180 → 0 (it never emits 180), so a
    left-edge pin must use justify='right' (not rot 180) to read as growing -X; a
    top/bottom pin uses rot 90/270 with justify 'left'."""
    ox, oy = o
    if abs(ox) >= abs(oy):                      # horizontal edge
        return (0, "right" if ox < 0 else "left")
    return (90 if oy < 0 else 270, "left")      # up → rot90, down → rot270

CARD_TO_ROT = {(0.0, 1.0): 0.0, (1.0, 0.0): 270.0, (0.0, -1.0): 180.0, (-1.0, 0.0): 90.0}
STUB = 2.54        # IC pin tip -> cap near pin, short clean wire
GLYPH_STUB = 2.54  # pin -> power glyph stub length


def _rot(x, y, deg):
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return (x * c - y * s, x * s + y * c)


def _perp(o):
    """A cardinal tangent perpendicular to outward o (for sideways glyph stubs)."""
    return (-o[1], o[0])


def _io_label_far_end(geom, parts, catalog, r_ref, ic_ref, io_pin, io_net,
                      sig_pin_w, *, pin_clear=3.81, vdrop=None):
    """E-A2: emit the IO net label OFF the IC pin tip, out along the existing IC→R signal
    leg instead of AT the pin tip.

    A label anchored at the IC pin (``at=T``) sits on the chip's own pin-name band
    (``label_over_pin_text``). The pull-up's signal leg already runs from the IC pin tip
    OUTWARD (along the pin's outward axis) to the R; anchoring the label a clearance past the
    pin-name band, ON that existing leg, clears the pin name with no new wire — the label
    grows further outward (off the chip body), past the text.

    The anchor is clamped to the leg's outward span — never PAST the leg's far end (the R
    signal pin / its knee). The leg carries ``io_net``, so a point on it is guaranteed on-net;
    a point BEYOND it dangles and can bond a foreign net (e.g. land on a GND wire — a net_merge
    short). ``sig_pin_w`` is the R's signal-side pin world position = the leg's far endpoint.
    Stays on the existing leg → no new wire. Geometry-agnostic: the span is read from the live
    pin/sig positions, so it composes with E-A1's fan or a lone vertical R.

    ``vdrop`` (the around-body case): when the horizontal IC-pin leg is only one grid long (the
    signal then drops VERTICALLY inboard of the R), there's no room on it to clear the pin
    name. ``vdrop`` = the vertical leg's (x, y0, y1); the label then rides that vertical leg one
    clearance below the pin row — off the pin name (different row), still on-net."""
    T = _snap_pt(pin_world_position(parts[ic_ref], io_pin, catalog))
    o = pin_outward_unit(parts[ic_ref], io_pin, catalog)
    horiz = abs(o[0]) >= abs(o[1])
    if vdrop is not None:
        # Around-body case (signal pin BELOW its IC pin → the wire drops vertically one grid
        # inboard of the pin): the horizontal IC-pin leg is only one grid long — no room on it
        # to clear the pin name — and the vertical drop leg is hemmed by the R body just below.
        # Relocating here reliably trades the SOFT pin graze for a HARD label-in-body or a fresh
        # graze, so keep the original at-pin label (this is the package-END pull, e.g. BOOT0; its
        # at-pin label is the recorded baseline). The L-jog / fan cases below still relocate.
        T2 = _snap_pt(pin_world_position(parts[ic_ref], io_pin, catalog))
        rot_o, just_o = _io_label_orient(o)
        geom.labels.append(LabelGlyph(at=T2, net=io_net, rotation=rot_o, justify=just_o))
        return
    if horiz:
        end = sig_pin_w[0]
        want = T[0] + o[0] * pin_clear
        if (want - end) * o[0] > 0:                   # past the leg's far end → clamp to it
            want = end
        L = _snap_pt((want, T[1]))
    else:
        end = sig_pin_w[1]
        want = T[1] + o[1] * pin_clear
        if (want - end) * o[1] > 0:
            want = end
        L = _snap_pt((T[0], want))
    rot_l, just_l = _io_label_orient(o)
    geom.labels.append(LabelGlyph(at=L, net=io_net, rotation=rot_l, justify=just_l))


def decouple_pin(geom: Geometry, parts: dict, catalog, cap_ref: str,
                 ic_ref: str, ic_pin: str, vcc_net: str, gnd_net: str,
                 *, cap_pos_pin="1", cap_gnd_pin="2") -> None:
    """Place `cap_ref` decoupling `ic_ref.ic_pin`, clean by construction.

    cap pos pin -> straight wire -> IC pin tip (collinear along outward).
    cap gnd pin -> GND glyph stubbed further outboard.
    VCC glyph branches sideways off the cap pos pin (ties the net by name,
    never lying along the connecting wire).
    """
    ic = parts[ic_ref]
    T = pin_world_position(ic, ic_pin, catalog)
    o = pin_outward_unit(ic, ic_pin, catalog)
    rot = CARD_TO_ROT[o]

    cap = parts[cap_ref]
    cl = _lib_id(cap)
    # pos pin sits STUB beyond the IC pin tip along outward.
    pos_world = (T[0] + o[0] * STUB, T[1] + o[1] * STUB)
    # center = pos_world - R(rot)*Yflip(pos_local)
    lx, ly = catalog.pin_local(cl, cap_pos_pin)
    off = _rot(lx, -ly, rot)
    center = (pos_world[0] - off[0], pos_world[1] - off[1])
    parts[cap_ref] = replace(cap, at_mm=center, rotation_deg=rot)
    cap = parts[cap_ref]
    geom.part_poses[cap_ref] = (center, rot)

    gnd_world = pin_world_position(cap, cap_gnd_pin, catalog)

    # connecting wire (collinear, never crosses a body)
    geom.wires.append(WireSeg(a=T, b=pos_world, net=vcc_net))

    # GND glyph further outboard, stubbed along outward
    gnd_sym = (gnd_world[0] + o[0] * GLYPH_STUB, gnd_world[1] + o[1] * GLYPH_STUB)
    geom.power_symbols.append(PowerSym(
        at=gnd_world, net=gnd_net, outward=o, sym_at=gnd_sym,
        stub=[gnd_world, gnd_sym]))

    # VCC glyph sideways off the pos pin (tie net by name; off the wire axis)
    t = _perp(o)
    vcc_sym = (pos_world[0] + t[0] * GLYPH_STUB, pos_world[1] + t[1] * GLYPH_STUB)
    geom.power_symbols.append(PowerSym(
        at=pos_world, net=vcc_net, outward=t, sym_at=vcc_sym,
        stub=[pos_world, vcc_sym]))


def decouple_pin_v2(geom: Geometry, parts: dict, catalog, cap_ref: str,
                    ic_ref: str, ic_pin: str, vcc_net: str, gnd_net: str,
                    *, slot_sign=1.0, depth=7.62, cap_pos_pin="1", cap_gnd_pin="2"):
    """Clean-by-construction decoupling via a T-junction (attempt 2).

    IC pin --radial wire--> knee. At the knee three legs leave in THREE distinct
    directions (no collinear overlap, no pierce):
      - inboard: the wire back to the IC pin
      - outboard (radial): the VCC power glyph
      - tangential: a branch to the cap's pos pin
    Cap is tangentially OFFSET so the IC pin is free to carry its own VCC glyph;
    cap gnd pin gets a GND glyph radially beyond the cap.
    """
    ic = parts[ic_ref]
    T = pin_world_position(ic, ic_pin, catalog)
    o = pin_outward_unit(ic, ic_pin, catalog)
    t = _perp(o)
    rot = CARD_TO_ROT[o]
    knee = (T[0] + o[0] * depth, T[1] + o[1] * depth)

    # radial wire IC pin -> knee
    geom.wires.append(WireSeg(a=T, b=knee, net=vcc_net))
    # VCC glyph radial outboard off the knee
    vcc_sym = (knee[0] + o[0] * GLYPH_STUB, knee[1] + o[1] * GLYPH_STUB)
    geom.power_symbols.append(PowerSym(
        at=knee, net=vcc_net, outward=o, sym_at=vcc_sym, stub=[knee, vcc_sym]))

    # cap pos pin at knee offset tangentially
    cap = parts[cap_ref]
    cl = _lib_id(cap)
    pos_world = (knee[0] + t[0] * 5.08 * slot_sign, knee[1] + t[1] * 5.08 * slot_sign)
    lx, ly = catalog.pin_local(cl, cap_pos_pin)
    off = _rot(lx, -ly, rot)
    center = (pos_world[0] - off[0], pos_world[1] - off[1])
    parts[cap_ref] = replace(cap, at_mm=center, rotation_deg=rot)
    cap = parts[cap_ref]
    geom.part_poses[cap_ref] = (center, rot)
    # tangential branch knee -> cap pos pin
    geom.wires.append(WireSeg(a=knee, b=pos_world, net=vcc_net))
    # GND glyph radial beyond cap
    gnd_world = pin_world_position(cap, cap_gnd_pin, catalog)
    gnd_sym = (gnd_world[0] + o[0] * GLYPH_STUB, gnd_world[1] + o[1] * GLYPH_STUB)
    geom.power_symbols.append(PowerSym(
        at=gnd_world, net=gnd_net, outward=o, sym_at=gnd_sym, stub=[gnd_world, gnd_sym]))


GRID = 1.27


def _snap(v, g=GRID):
    return round(v / g) * g


def _snap_pt(p):
    return (_snap(p[0]), _snap(p[1]))


def _d2(a, b):
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def snap_parts_to_grid(parts: dict):
    """Snap every part's placement to the 1.27mm connection grid IN PLACE, so pin
    tips land on grid and motif wires actually bond. The experiment's missing
    foundation: Euclidean placement leaves wires off-grid and severed."""
    for ref, p in list(parts.items()):
        parts[ref] = replace(p, at_mm=_snap_pt(tuple(p.at_mm)))


def decouple_grid(geom: Geometry, parts: dict, catalog, cap_ref: str, ic_ref: str,
                  ic_pin: str, vcc_net: str, gnd_net: str, *, gap=2.54,
                  vcc_glyph=True, tan_shift=0.0):
    """Grid-native, ERC-correct decoupling motif. Radial cap on the IC power pin.

    Places the cap, then QUERIES its actual pin positions (no inverse-rotation —
    the bug that swapped VCC/GND and shorted the rail), flips 180° if pin1 isn't
    toward the IC, and wires to the real pins. All points snapped to grid.
    Requires `parts` already snapped to grid (call snap_parts_to_grid first).
    """
    ic = parts[ic_ref]
    T = _snap_pt(pin_world_position(ic, ic_pin, catalog))
    o = pin_outward_unit(ic, ic_pin, catalog)
    t = _perp(o)
    rot = CARD_TO_ROT[o]
    cap = parts[cap_ref]
    ts = _snap(tan_shift)
    center = _snap_pt((T[0] + o[0] * (gap + 3.81) + t[0] * ts,
                       T[1] + o[1] * (gap + 3.81) + t[1] * ts))
    parts[cap_ref] = replace(cap, at_mm=center, rotation_deg=rot)
    p1 = pin_world_position(parts[cap_ref], "1", catalog)
    p2 = pin_world_position(parts[cap_ref], "2", catalog)
    if _d2(p1, T) > _d2(p2, T):  # pin1 (VCC) must be the one toward the IC
        rot = (rot + 180) % 360
        parts[cap_ref] = replace(cap, at_mm=center, rotation_deg=rot)
        p1 = pin_world_position(parts[cap_ref], "1", catalog)
        p2 = pin_world_position(parts[cap_ref], "2", catalog)
    geom.part_poses[cap_ref] = (center, rot)
    p1, p2 = _snap_pt(p1), _snap_pt(p2)
    # VCC: IC pin -> cap pin1 (collinear, or L-jog when tangentially shifted)
    if ts:
        knee = _snap_pt((T[0] + o[0] * gap, T[1] + o[1] * gap))
        geom.wires.append(WireSeg(a=T, b=knee, net=vcc_net))
        geom.wires.append(WireSeg(a=knee, b=p1, net=vcc_net))
    else:
        geom.wires.append(WireSeg(a=T, b=p1, net=vcc_net))
    # GND glyph DOWN off cap pin2 (conventional GND orientation; also keeps the glyph
    # clear of vertically-stacked neighbours, where a radial-right glyph collides).
    geom.power_symbols.append(PowerSym(at=p2, net=gnd_net, outward=(0.0, 1.0)))
    # VCC glyph: perpendicular off the CAP pin (p1), which sits outboard of the IC
    # pin field, so it clears adjacent IC pins (perpendicular-at-the-IC-pin bridged
    # REGN→BTST on dense ICs).
    if vcc_glyph:
        from kicad_mcp.authoring.sch.power_symbols import power_symbol_for
        if power_symbol_for(vcc_net):
            rail_marker(geom, p1, vcc_net, t)  # recognised rail → power glyph (serializer stubs it)
        else:
            # Named rail (+3V0 / VBUS / ...) → a LABEL, which rail_marker drops AT p1. p1 sits at
            # the IC pin's height, so the label lands on the chip's pin-name band
            # (label_over_pin_text). E-A2: push it further OUTBOARD on a same-net stub along the
            # outward axis o (away from the chip body, past the pin names) — a perpendicular stub
            # would run ALONG the pin column onto the NEXT pin's name. Body-guarded: a crowded
            # edge falls back to the at-pin label rather than burying it in a neighbour body
            # (the decap's OWN body is excluded — the stub leaves from the decap's pin).
            _rail_label_outboard_guarded(geom, parts, catalog, p1, o, vcc_net, exclude=cap_ref)


def decouple_bridge_grid(geom: Geometry, parts: dict, catalog, cap_ref: str,
                         ic_ref: str, vcc_pin: str, gnd_pin: str, vcc_net: str,
                         gnd_net: str, *, depth=7.62):
    """Gold-faithful decoupling motif: cap oriented TANGENTIALLY, bridging the IC's
    adjacent VCC/GND pin pair. VCC/GND power symbols go COLLINEAR with the cap
    (along the edge, away from the cap) into clear space — so they never collide
    with the crowded pin field (the radial motif's failure on a populated ring).

    Wires route AROUND the cap end (radial→tangential→radial) so they never cut the
    cap body. Grid-native; queries actual pin positions (no inverse-rotation).
    """
    ic = parts[ic_ref]
    Tv = _snap_pt(pin_world_position(ic, vcc_pin, catalog))
    Tg = _snap_pt(pin_world_position(ic, gnd_pin, catalog))
    o = pin_outward_unit(ic, vcc_pin, catalog)
    tdir = _unit(Tg[0] - Tv[0], Tg[1] - Tv[1])
    rot = CARD_TO_ROT[tdir]
    mid = ((Tv[0] + Tg[0]) / 2, (Tv[1] + Tg[1]) / 2)
    center = _snap_pt((mid[0] + o[0] * depth, mid[1] + o[1] * depth))
    parts[cap_ref] = replace(parts[cap_ref], at_mm=center, rotation_deg=rot)
    p1 = _snap_pt(pin_world_position(parts[cap_ref], "1", catalog))
    p2 = _snap_pt(pin_world_position(parts[cap_ref], "2", catalog))
    if _d2(p1, Tv) > _d2(p2, Tv):  # cap pin1 (VCC) must sit on the Tv side
        rot = (rot + 180) % 360
        parts[cap_ref] = replace(parts[cap_ref], at_mm=center, rotation_deg=rot)
        p1 = _snap_pt(pin_world_position(parts[cap_ref], "1", catalog))
        p2 = _snap_pt(pin_world_position(parts[cap_ref], "2", catalog))
    geom.part_poses[cap_ref] = (center, rot)
    d1 = depth - 2.54  # tangential jog sits inboard of the cap body
    for Tc, pc, net in ((Tv, p1, vcc_net), (Tg, p2, gnd_net)):
        k1 = _snap_pt((Tc[0] + o[0] * d1, Tc[1] + o[1] * d1))
        k2 = _snap_pt((pc[0] - o[0] * (depth - d1), pc[1] - o[1] * (depth - d1)))
        geom.wires.append(WireSeg(a=Tc, b=k1, net=net))
        if (k1[0], k1[1]) != (k2[0], k2[1]):
            geom.wires.append(WireSeg(a=k1, b=k2, net=net))
        geom.wires.append(WireSeg(a=k2, b=pc, net=net))
    # Power glyphs ROTATED 90°/270° to point HORIZONTALLY out along the edge-outward o
    # (into the open space beside the cap) — the hand-ref's arrangement. Pointing them
    # along the CAP AXIS (vertical) crams the VDD body, the GND body, and the cap's value
    # text into one narrow column: at rot 0 the VDD/GND bodies point back into the cap and
    # overlap (inter_net_label_overlap); flipped to 180 the long "VDD" text drops onto the
    # "100nF" value (label_over_annotation). Horizontal glyphs sit on their own pin rows
    # (7.62 mm apart, ~3 mm tall → no overlap) and clear the below-cap value. The rotation
    # is set EXPLICITLY (not via rotation_for_outward, whose conservative gate keeps lateral
    # glyphs at rot 0 to protect dense GND banks — not what we want here).
    for pc, net in ((p1, vcc_net), (p2, gnd_net)):
        geom.power_symbols.append(PowerSym(
            at=pc, net=net, outward=o, rotation=_glyph_rotation_along(net, o)))


def pin_bridge(geom: Geometry, parts: dict, catalog, part_ref: str, ic_ref: str,
               pin_a: str, pin_b: str, net_a: str, net_b: str,
               pad_a: str, pad_b: str, *, depth=7.62):
    """Bridge a 2-pin passive TANGENTIALLY across two SAME-SIDE signal pins of an IC — a
    program/trim resistor across a REF/REF_RTN pair, or a differential cap. Same drawn shape
    as ``decouple_bridge_grid`` but the two nets are arbitrary signal nets (NO power glyphs):
    each net is a private 2-node net {part pin, IC pin}, so the bridge wires alone realise it.

    ``pad_a``/``pad_b`` are the PART pads on ``net_a``/``net_b`` — the part is oriented so the
    pad on ``net_a`` sits on the ``pin_a`` side (a passive is symmetric, but the netlist is
    (ref,pin)-keyed, so the wired pad must match the spec's). Wires route radial→tangential→
    radial around the body so they never cut it.
    """
    ic = parts[ic_ref]
    Ta = _snap_pt(pin_world_position(ic, pin_a, catalog))
    Tb = _snap_pt(pin_world_position(ic, pin_b, catalog))
    o = pin_outward_unit(ic, pin_a, catalog)
    tdir = _unit(Tb[0] - Ta[0], Tb[1] - Ta[1])
    rot = CARD_TO_ROT[tdir]
    mid = ((Ta[0] + Tb[0]) / 2, (Ta[1] + Tb[1]) / 2)
    center = _snap_pt((mid[0] + o[0] * depth, mid[1] + o[1] * depth))
    parts[part_ref] = replace(parts[part_ref], at_mm=center, rotation_deg=rot)
    pA = _snap_pt(pin_world_position(parts[part_ref], pad_a, catalog))
    pB = _snap_pt(pin_world_position(parts[part_ref], pad_b, catalog))
    if _d2(pA, Ta) > _d2(pB, Ta):     # pad_a (net_a) must sit on the pin_a side
        rot = (rot + 180) % 360
        parts[part_ref] = replace(parts[part_ref], at_mm=center, rotation_deg=rot)
        pA = _snap_pt(pin_world_position(parts[part_ref], pad_a, catalog))
        pB = _snap_pt(pin_world_position(parts[part_ref], pad_b, catalog))
    geom.part_poses[part_ref] = (center, rot)
    # Route each pin RADIALLY out to the bridge column, then TANGENTIALLY (along the column,
    # out at the body depth) to its pad. Keeping the tangential run out at the bridge — not
    # jogged inboard near the IC — keeps it clear of the SHORT stubs of any ADJACENT pins (a
    # port/GND glyph one pin over): the inboard jog merged with a neighbour's stub on a packed
    # single-row connector. The radial legs sit on their own pin rows, so they never cross.
    for Tc, pc, net in ((Ta, pA, net_a), (Tb, pB, net_b)):
        k1 = _snap_pt((Tc[0] + o[0] * depth, Tc[1] + o[1] * depth))
        geom.wires.append(WireSeg(a=Tc, b=k1, net=net))
        if (k1[0], k1[1]) != (pc[0], pc[1]):
            geom.wires.append(WireSeg(a=k1, b=pc, net=net))


def gnd_pin_glyph(geom: Geometry, parts: dict, catalog, ic_ref: str, gnd_pin: str,
                  gnd_net: str, *, direction=None):
    """A GND power symbol pointing OUTBOARD off an IC ground pin (grid-native).

    The glyph is DRAWN in its outward direction (rotation set to match), not at the
    default rot 0. On a SIDE pin (outward horizontal) the default rot-0 triangle points
    DOWN and its body hangs into the ADJACENT pin's row — e.g. mcu pin 1's GND glyph
    overhung pin 2, and the nRESET wire ran under it (wire_through_own_power_body). A
    bottom-edge GND pin (outward +Y) maps back to rot 0, so the conventional case is
    unchanged.

    ``direction`` overrides the outward axis — used when the pin's own outward lane is
    occupied (a GND pin at the package end whose outward is blocked by an adjacent pin's
    pull-up; the caller points it along the edge into the open end instead)."""
    T = _snap_pt(pin_world_position(parts[ic_ref], gnd_pin, catalog))
    o = direction or pin_outward_unit(parts[ic_ref], gnd_pin, catalog)
    geom.power_symbols.append(PowerSym(at=T, net=gnd_net, outward=o,
                                       rotation=_glyph_rotation_along(gnd_net, o)))


def connector_2pin(geom: Geometry, parts: dict, catalog, conn_ref: str, center,
                   sig_net: str, gnd_net: str, node=None, *, sig_pad="1", gnd_pad="2"):
    """Place a 2-pin connector (e.g. a DNP dev header) in OPEN SPACE at ``center`` and bind it.

    The connector's signal pad sits on ``sig_net``; the GND pad gets a GND power symbol pointing
    global-DOWN (the GND-down invariant). Query-actual-pins + a 180° flip so the spec's pad
    assignment (``sig_pad`` on ``sig_net``, ``gnd_pad`` on ``gnd_net``) is honoured regardless of
    the symbol's intrinsic pin order — the netlist is (ref,pin)-keyed.

    Signal binding: when ``node`` is given (a point already on ``sig_net``'s wire), the signal
    pad is L-wired to it (auto-junction onto the existing wire). When ``node`` is None — the
    on-net wire is hemmed in and no clean leg reaches it (J7's tap is walled off by the pull
    legs) — the signal pad is bound BY NAME with a short outward stub + a ``sig_net`` label,
    which merges into the same net in the netlister (binds by (ref,pin) membership). ``center``
    is the connector body centre (the caller picks a clear lane).
    """
    center = _snap_pt(tuple(center))
    parts[conn_ref] = replace(parts[conn_ref], at_mm=center, rotation_deg=0.0)
    cp = lambda n: _snap_pt(pin_world_position(parts[conn_ref], n, catalog))
    p_sig, p_gnd = cp(sig_pad), cp(gnd_pad)
    if p_gnd[1] < p_sig[1]:        # GND pad must be the LOWER one (GND-down convention)
        parts[conn_ref] = replace(parts[conn_ref], rotation_deg=180.0)
        p_sig, p_gnd = cp(sig_pad), cp(gnd_pad)
    geom.part_poses[conn_ref] = (center, parts[conn_ref].rotation_deg)
    o = pin_outward_unit(parts[conn_ref], sig_pad, catalog)         # signal pad's outward axis
    if node is not None:
        node = _snap_pt(tuple(node))
        knee = _snap_pt((p_sig[0], node[1]))                       # vertical in the pad column,
        if knee != p_sig:                                          # then horizontal onto the node
            geom.wires.append(WireSeg(a=p_sig, b=knee, net=sig_net))
        if knee != node:
            geom.wires.append(WireSeg(a=knee, b=node, net=sig_net))
    else:
        stub = _snap_pt((p_sig[0] + o[0] * GRID, p_sig[1] + o[1] * GRID))
        if stub != p_sig:
            geom.wires.append(WireSeg(a=p_sig, b=stub, net=sig_net))
        rot_l, just_l = _io_label_orient(o)
        geom.labels.append(LabelGlyph(at=stub, net=sig_net, rotation=rot_l, justify=just_l))
    geom.power_symbols.append(PowerSym(at=p_gnd, net=gnd_net, outward=(0.0, 1.0)))


def pull_resistor_grid(geom: Geometry, parts: dict, catalog, r_ref: str, ic_ref: str,
                       io_pin: str, vcc_net: str, io_net: str, *, depth=2.54,
                       tan_shift=0.0, rail_glyph=True):
    """Grid-native pull-up: R radial off the IC signal pin (axis along outward),
    optionally tangentially SHIFTED to clear a neighbouring appendage. R near-pin
    → IC signal pin (L-jog); far-pin → VCC glyph; IO net exits as a label."""
    ic = parts[ic_ref]
    T = _snap_pt(pin_world_position(ic, io_pin, catalog))
    o = pin_outward_unit(ic, io_pin, catalog)
    t = _perp(o)
    rot = CARD_TO_ROT[o]
    ts = _snap(tan_shift)
    center = _snap_pt((T[0] + o[0] * (depth + 3.81) + t[0] * ts,
                       T[1] + o[1] * (depth + 3.81) + t[1] * ts))
    parts[r_ref] = replace(parts[r_ref], at_mm=center, rotation_deg=rot)
    pa = _snap_pt(pin_world_position(parts[r_ref], "1", catalog))
    pb = _snap_pt(pin_world_position(parts[r_ref], "2", catalog))
    if _d2(pa, T) > _d2(pb, T):  # pa = near pin (IC side)
        pa, pb = pb, pa
    geom.part_poses[r_ref] = (center, rot)
    k = _snap_pt((T[0] + o[0] * depth, T[1] + o[1] * depth))
    geom.wires.append(WireSeg(a=T, b=k, net=io_net))
    if (k[0], k[1]) != (pa[0], pa[1]):
        geom.wires.append(WireSeg(a=k, b=pa, net=io_net))
    if rail_glyph:
        rail_marker(geom, pb, vcc_net, o)  # power sym for recognised rails, else net label
    geom.labels.append(LabelGlyph(at=T, net=io_net))


def no_connects(geom: Geometry, parts: dict, catalog, ic_ref: str, pins):
    """Mark floating IC pins with no-connects (grid-native pin tips)."""
    for pin in pins:
        geom.no_connects.append(_snap_pt(pin_world_position(parts[ic_ref], pin, catalog)))


def twin_pullup(geom: Geometry, parts: dict, catalog, ic_ref: str, pairs,
                rail_net: str, *, gap=7.62, rise=12.7, pitch=7.62, base_x=None,
                label_io_nets=frozenset()):
    """Conventional side-by-side I2C pull-up pair, force-wired. Both Rs vertical at a
    common height ABOVE their (adjacent, same-side) signal pins; tops joined by ONE
    shared rail wire (the legit single-net rail) + a rail symbol; each signal routed
    DOWN-then-in to its pin. Rs sit above the pins so a signal's horizontal leg never
    crosses the other R. pairs: [(r_ref, sig_pin, sig_net), ...].

    base_x: explicit outer-lane x for the R column (overrides gap). The spreader
    derives this from the already-placed power-decap fan extent so the lane clears it
    automatically — no per-IC magic gap (see spreader.signal_lane_x).

    label_io_nets: IO nets to NAME at the IC pin (via _io_label_far_end, on the signal
    leg). The bank otherwise realizes its IO nets by WIRE only — fine when nothing else
    ties in, but a part the bank's wire crowds out (a K1-relocated series R on the same
    net, u5 R27→FAULT_N) then has no by-name partner. Caller passes ONLY the nets that
    need it (an unhandled part is on them), so a port-only bank (i2c SCL/SDA) gets an
    empty set → byte-identical."""
    ic = parts[ic_ref]
    info = [(r, p, n, _snap_pt(pin_world_position(ic, p, catalog))) for r, p, n in pairs]
    o = pin_outward_unit(ic, pairs[0][1], catalog)
    base_x = _snap(base_x) if base_x is not None else \
        _snap(max(T[0] for *_, T in info) + o[0] * gap)
    ry = _snap(min(T[1] for *_, T in info) - rise)  # R centre, above the topmost pin
    tops = []
    for i, (r_ref, sig_pin, sig_net, T) in enumerate(info):
        rx = _snap(base_x + i * pitch)
        parts[r_ref] = replace(parts[r_ref], at_mm=(rx, ry), rotation_deg=0.0)
        p1 = _snap_pt(pin_world_position(parts[r_ref], "1", catalog))
        p2 = _snap_pt(pin_world_position(parts[r_ref], "2", catalog))
        rail_pin, sig_pin_w = (p1, p2) if p1[1] < p2[1] else (p2, p1)  # rail = top
        geom.part_poses[r_ref] = ((rx, ry), 0.0)
        knee = (sig_pin_w[0], T[1])                       # down from R, then in to pin
        geom.wires.append(WireSeg(a=sig_pin_w, b=knee, net=sig_net))
        if (knee[0], knee[1]) != (T[0], T[1]):
            geom.wires.append(WireSeg(a=knee, b=T, net=sig_net))
        if sig_net in label_io_nets:
            _io_label_far_end(geom, parts, catalog, r_ref, ic_ref, sig_pin, sig_net, sig_pin_w)
        tops.append(rail_pin)
    tops.sort()
    mid = (_snap((tops[0][0] + tops[-1][0]) / 2), tops[0][1])  # rail split for junction
    # Chain the horizontal rail wire through EVERY rail pin (+ the mid glyph-tap point),
    # so each pin is a wire VERTEX. The old two-segment tops[0]->mid->tops[-1] left the
    # MIDDLE rail pins of an N>2 bank (U5's R23/R24 of 4) sitting midspan with no wire-end
    # → no junction → islanded from the rail (netlist break). For the 2-pull case the
    # vertex set is exactly {tops[0], mid, tops[1]} → byte-identical two segments (i2c).
    verts = sorted(set(tops) | {mid})
    for k in range(len(verts) - 1):
        geom.wires.append(WireSeg(a=verts[k], b=verts[k + 1], net=rail_net))
    # rail glyph RAISED onto a vertical stub above the horizontal rail wire — drawing
    # it collinear AT mid lets the rail wire pierce the glyph body (a wire_through_
    # own_power_body lethal on a populated edge). The stub + the rail wire (mid is a
    # vertex) = a clean 3-wire T → auto-junction, glyph body clear of the wire.
    gtop = (mid[0], _snap(mid[1] - 2.54))
    geom.wires.append(WireSeg(a=mid, b=gtop, net=rail_net))
    rail_marker(geom, gtop, rail_net, (0.0, -1.0))           # +3V3 up off the rail mid


def indicator_chain(geom: Geometry, parts: dict, catalog, r_ref: str, led_ref: str,
                    ic_ref: str, stat_pin: str, rail_net: str, gnd_net: str,
                    mid_net: str, *, gap=5.08, leg=2.54, tap_drop=0.0):
    """Active-low status indicator: rail --R-- (STAT tap) --LED-- GND, drawn as a
    vertical chain beside a side pin. R on top (rail up), LED below (GND down), the
    IC status pin taps the R↔LED junction (a 3-wire T → auto-junction). `tap_drop`
    lowers the whole chain below the pin (open space) so the R doesn't climb into the
    pins above. Grid-native, query-actual-pins so anode/cathode + rail/signal land OK."""
    ic = parts[ic_ref]
    T = _snap_pt(pin_world_position(ic, stat_pin, catalog))
    o = pin_outward_unit(ic, stat_pin, catalog)
    col_x = _snap(T[0] + o[0] * gap)
    tap_y = _snap(T[1] + tap_drop)
    tap = (col_x, tap_y)

    # R above the tap: bottom pin -> tap (via leg), top pin -> rail
    parts[r_ref] = replace(parts[r_ref], at_mm=(col_x, _snap(tap_y - leg - 3.81)),
                           rotation_deg=0.0)
    r1 = _snap_pt(pin_world_position(parts[r_ref], "1", catalog))
    r2 = _snap_pt(pin_world_position(parts[r_ref], "2", catalog))
    r_rail, r_mid = (r1, r2) if r1[1] < r2[1] else (r2, r1)  # rail pin = the TOP one
    geom.part_poses[r_ref] = (parts[r_ref].at_mm, parts[r_ref].rotation_deg)

    # LED below the tap: anode (pin1, mid_net) on top, cathode (pin2, GND) bottom.
    # Device:LED is HORIZONTAL at rot 0 — rotate 90 to stand it vertical.
    parts[led_ref] = replace(parts[led_ref], at_mm=(col_x, _snap(tap_y + leg + 3.81)),
                             rotation_deg=90.0)
    d1 = _snap_pt(pin_world_position(parts[led_ref], "1", catalog))
    d2 = _snap_pt(pin_world_position(parts[led_ref], "2", catalog))
    if d1[1] > d2[1]:  # anode (pin1 = mid_net) must be the TOP one
        parts[led_ref] = replace(parts[led_ref], rotation_deg=270.0)
        d1 = _snap_pt(pin_world_position(parts[led_ref], "1", catalog))
        d2 = _snap_pt(pin_world_position(parts[led_ref], "2", catalog))
    geom.part_poses[led_ref] = (parts[led_ref].at_mm, parts[led_ref].rotation_deg)

    # wires: STAT pin -> tap; tap -> R bottom; tap -> LED anode.
    # When the chain is DROPPED below the pin, the pin->tap path must NOT run down
    # the chain column (it would pierce R/LED, which sit on that column between the
    # pin's y and the tap's y). Drop in an intermediate column LEFT of the chain,
    # then jog horizontally into the tap.
    if tap_drop and abs(T[1] - tap_y) > 1e-6:
        drop_x = _snap((T[0] + col_x) / 2)        # column clear of the chain
        geom.wires.append(WireSeg(a=T, b=(drop_x, T[1]), net=mid_net))
        geom.wires.append(WireSeg(a=(drop_x, T[1]), b=(drop_x, tap_y), net=mid_net))
        geom.wires.append(WireSeg(a=(drop_x, tap_y), b=tap, net=mid_net))
    else:
        knee = (col_x, T[1])
        geom.wires.append(WireSeg(a=T, b=knee, net=mid_net))
        if (knee[0], knee[1]) != (tap[0], tap[1]):
            geom.wires.append(WireSeg(a=knee, b=tap, net=mid_net))
    geom.wires.append(WireSeg(a=tap, b=r_mid, net=mid_net))
    geom.wires.append(WireSeg(a=tap, b=d1, net=mid_net))
    rail_marker(geom, r_rail, rail_net, (0.0, -1.0))                 # rail up off R top
    geom.power_symbols.append(PowerSym(at=d2, net=gnd_net, outward=(0.0, 1.0)))  # GND down


def fb_divider(geom: Geometry, parts: dict, catalog, rtop_ref: str, rbot_ref: str,
               ic_ref: str, fb_pin: str, top_net: str, gnd_net: str, mid_net: str,
               *, gap=7.62, leg=2.54):
    """Feedback voltage divider: top_net --Rtop-- (FB tap) --Rbot-- GND, drawn as a
    vertical 2-R stack beside the FB pin. Rtop on top (top_net rail UP), Rbot below
    (GND DOWN), the IC FB pin taps the Rtop↔Rbot junction (a 3-wire T → auto-junction).

    Structurally identical to ``indicator_chain`` (R on top, a tap in the middle, the
    bottom leg to GND), with the LED swapped for a second resistor and the tap driven
    from the FB pin's own height rather than dropped. ``top_net`` is the regulated rail
    the divider samples (VOUT); ``mid_net`` is FB. Grid-native, query-actual-pins so the
    rail/GND ends land correctly regardless of each R's pin1/pin2 order."""
    ic = parts[ic_ref]
    T = _snap_pt(pin_world_position(ic, fb_pin, catalog))
    o = pin_outward_unit(ic, fb_pin, catalog)
    col_x = _snap(T[0] + o[0] * gap)
    tap = (col_x, T[1])
    # Rtop ABOVE the tap: rail pin (top_net) up, mid pin (FB) toward the tap.
    parts[rtop_ref] = replace(parts[rtop_ref], at_mm=(col_x, _snap(T[1] - leg - 3.81)),
                              rotation_deg=0.0)
    t1 = _snap_pt(pin_world_position(parts[rtop_ref], "1", catalog))
    t2 = _snap_pt(pin_world_position(parts[rtop_ref], "2", catalog))
    r_rail, r_top_mid = (t1, t2) if t1[1] < t2[1] else (t2, t1)   # rail = the TOP pin
    geom.part_poses[rtop_ref] = (parts[rtop_ref].at_mm, 0.0)
    # Rbot BELOW the tap: mid pin (FB) toward the tap, GND pin down.
    parts[rbot_ref] = replace(parts[rbot_ref], at_mm=(col_x, _snap(T[1] + leg + 3.81)),
                              rotation_deg=0.0)
    b1 = _snap_pt(pin_world_position(parts[rbot_ref], "1", catalog))
    b2 = _snap_pt(pin_world_position(parts[rbot_ref], "2", catalog))
    r_bot_mid, r_gnd = (b1, b2) if b1[1] < b2[1] else (b2, b1)    # GND = the BOTTOM pin
    geom.part_poses[rbot_ref] = (parts[rbot_ref].at_mm, 0.0)
    # FB pin → tap (collinear in); tap → Rtop bottom; tap → Rbot top (3-wire T).
    geom.wires.append(WireSeg(a=T, b=tap, net=mid_net))
    geom.wires.append(WireSeg(a=tap, b=r_top_mid, net=mid_net))
    geom.wires.append(WireSeg(a=tap, b=r_bot_mid, net=mid_net))
    rail_marker(geom, r_rail, top_net, (0.0, -1.0))                       # top_net up
    geom.power_symbols.append(PowerSym(at=r_gnd, net=gnd_net, outward=(0.0, 1.0)))  # GND down


def series_indicator(geom: Geometry, parts: dict, catalog, r_ref: str, led_ref: str,
                     ic_ref: str, drive_pin: str, drive_net: str, gnd_net: str,
                     mid_net: str, *, gap=7.62, leg=2.54):
    """Series R→LED indicator hanging off an IC SIGNAL pin: IC pin --R-- (mid) --LED--
    GND, a vertical chain DRIVEN from the pin (no rail above). Unlike
    ``indicator_chain`` — which taps the R↔LED junction from a side pin and sits a rail
    ABOVE the R — here the IC pin IS the top of the series, so the whole R+LED hangs
    below the pin. ``drive_net`` is the IC pin's net (e.g. PG); ``mid_net`` is the R↔LED
    node. Query-actual-pins so anode/cathode and the R's drive/mid ends land correctly."""
    ic = parts[ic_ref]
    T = _snap_pt(pin_world_position(ic, drive_pin, catalog))
    o = pin_outward_unit(ic, drive_pin, catalog)
    col_x = _snap(T[0] + o[0] * gap)
    # R just below the pin: drive pin (top) wired to the IC pin, mid pin (bottom) → LED.
    r_top_y = T[1] + leg
    parts[r_ref] = replace(parts[r_ref], at_mm=(col_x, _snap(r_top_y + 3.81)),
                           rotation_deg=0.0)
    r1 = _snap_pt(pin_world_position(parts[r_ref], "1", catalog))
    r2 = _snap_pt(pin_world_position(parts[r_ref], "2", catalog))
    r_drive, r_mid = (r1, r2) if r1[1] < r2[1] else (r2, r1)      # drive = the TOP pin
    geom.part_poses[r_ref] = (parts[r_ref].at_mm, 0.0)
    # LED below: anode (pin1, mid_net) on top, cathode (pin2, GND) at the bottom.
    parts[led_ref] = replace(parts[led_ref], at_mm=(col_x, _snap(r_mid[1] + leg + 3.81)),
                             rotation_deg=90.0)
    d1 = _snap_pt(pin_world_position(parts[led_ref], "1", catalog))
    d2 = _snap_pt(pin_world_position(parts[led_ref], "2", catalog))
    if d1[1] > d2[1]:                       # anode (pin1 = mid_net) must be the TOP one
        parts[led_ref] = replace(parts[led_ref], rotation_deg=270.0)
        d1 = _snap_pt(pin_world_position(parts[led_ref], "1", catalog))
        d2 = _snap_pt(pin_world_position(parts[led_ref], "2", catalog))
    geom.part_poses[led_ref] = (parts[led_ref].at_mm, parts[led_ref].rotation_deg)
    # IC pin → R drive (L-jog: out to the column, then up/down to the R top pin).
    knee = (col_x, T[1])
    geom.wires.append(WireSeg(a=T, b=knee, net=drive_net))
    if (knee[0], knee[1]) != (r_drive[0], r_drive[1]):
        geom.wires.append(WireSeg(a=knee, b=r_drive, net=drive_net))
    geom.wires.append(WireSeg(a=r_mid, b=d1, net=mid_net))                 # R bottom → LED anode
    geom.power_symbols.append(PowerSym(at=d2, net=gnd_net, outward=(0.0, 1.0)))  # GND down


def rail_anode_indicator(geom: Geometry, parts: dict, catalog, r_ref: str, led_ref: str,
                         ic_ref: str, drive_pin: str, drive_net: str, rail_net: str,
                         mid_net: str, *, gap=7.62, leg=2.54, r_drive_pin="2",
                         led_rail_pin="1", remote_anchor=None, rail_is_anode=True,
                         grow_up=False):
    """Rail-ANODE status LED off an IC signal pin: IC pin --R-- (mid) --LED-- RAIL, a vertical
    chain where the IC pin SINKS current from the rail through the LED (active-low status —
    BQ PG/STAT → R → LED → +3V0). Like ``series_indicator`` but the far terminator is a RAIL
    glyph (not GND) and the LED is FLIPPED: cathode toward the R (top), anode toward the rail
    (bottom). ``r_drive_pin`` is the R's physical pin on ``drive_net`` (a resistor is symmetric,
    but the netlist compares by (ref,pin)). Query-actual-pins so anode/cathode land correctly.

    POLARITY GUARD: a rail-anode indicator is only correct when the rail pad IS the diode's
    ANODE (the IC pin sinks current from the rail through the LED). ``rail_is_anode`` records
    that truth, read from the catalog A/K pin NAMES upstream (NOT the pad number — the extractor's
    rot-90/270 swap reversed D4/D6). When the rail pad is NOT the anode the spec is reverse-biased
    for this topology; we orient the diode by the ACTUAL rail pad regardless (so the netlist
    pins land), but the oracle's ``reversed_indicator_diode`` rule flags the reverse draw rather
    than letting it silently ship. After the upstream data fix the rail pad is the anode for all
    corpus rail-anode LEDs (D4/D5/D6) and ``rail_is_anode`` is True.

    ``remote_anchor`` (x, y) places the chain THERE (an open lane away from the IC) instead of
    off the pin, binding the R drive pin to the IC pin by a drive_net LABEL at each end rather
    than an L-jog wire — for a pin buried in a saturated edge where the off-pin lane collides
    (u3's PG, where the whole left edge is packed). The drive_net is the IC's named signal net,
    so the label is meaningful and survives E-B1b. ``y`` is the R centre."""
    ic = parts[ic_ref]
    T = _snap_pt(pin_world_position(ic, drive_pin, catalog))
    o = pin_outward_unit(ic, drive_pin, catalog)
    r_mid_pin = "2" if str(r_drive_pin) == "1" else "1"
    if remote_anchor is not None:
        col_x, r_y = _snap(remote_anchor[0]), _snap(remote_anchor[1])
    else:
        col_x, r_y = _snap(T[0] + o[0] * gap), _snap(T[1] + leg + 3.81)
    # ``grow_up`` GROWS the chain UPWARD (rail glyph on top, R drive at the BOTTOM near the pin) —
    # for a buried MID pin whose chain can't drop straight down (u3 PG: pins 4-9 sit below it), the
    # open area is ABOVE the pin. Everything below mirrors in y by ``sgn``.
    sgn = -1.0 if grow_up else 1.0
    parts[r_ref] = replace(parts[r_ref], at_mm=(col_x, r_y), rotation_deg=0.0)
    rp = lambda n: _snap_pt(pin_world_position(parts[r_ref], n, catalog))
    # DRIVE pin nearest the IC pin: the TOP one for a down chain, the BOTTOM one for an up chain.
    if (rp(r_drive_pin)[1] > rp(r_mid_pin)[1]) != grow_up:
        parts[r_ref] = replace(parts[r_ref], rotation_deg=180.0)
    r_drive, r_mid = rp(r_drive_pin), rp(r_mid_pin)
    geom.part_poses[r_ref] = (parts[r_ref].at_mm, parts[r_ref].rotation_deg)
    # LED beyond the R's mid pad (down for a down chain, up for an up chain): MID pad toward the R,
    # RAIL pad toward the rail glyph. Orient by the spec's actual rail pad (led_rail_pin).
    led_mid_pin = "2" if str(led_rail_pin) == "1" else "1"
    parts[led_ref] = replace(parts[led_ref], at_mm=(col_x, _snap(r_mid[1] + sgn * (leg + 3.81))),
                             rotation_deg=90.0)
    lp = lambda n: _snap_pt(pin_world_position(parts[led_ref], n, catalog))
    # rail pad on the FAR side from the R (bottom for down, top for up)
    if (lp(led_rail_pin)[1] < lp(led_mid_pin)[1]) != grow_up:
        parts[led_ref] = replace(parts[led_ref], rotation_deg=270.0)
    d_rail, d_mid = lp(led_rail_pin), lp(led_mid_pin)
    geom.part_poses[led_ref] = (parts[led_ref].at_mm, parts[led_ref].rotation_deg)
    geom.wires.append(WireSeg(a=r_mid, b=d_mid, net=mid_net))     # R → LED mid pad
    # rail glyph on a short stub BEYOND the LED rail pad (clear of the LED's A/K pin-name text).
    rail_at = _snap_pt((d_rail[0], d_rail[1] + sgn * 2.54))
    geom.wires.append(WireSeg(a=d_rail, b=rail_at, net=rail_net))
    rail_marker(geom, rail_at, rail_net, (0.0, sgn))
    if remote_anchor is not None:
        # WIRE the R drive pin to the IC pin with a REAL trace (the user wants the LED wired to its
        # drive net, not bound by a label). Route: along the IC pin's row OUT to the chain's column,
        # then straight DOWN to the R drive pin. The whole leg carries drive_net, so it may run
        # alongside / touch the SAME-net pull-up wire that shares the drive pin (BQ25622_PG: R9 + D5
        # both on it). Crosses other edge nets as harmless KiCad crossovers (no junction → no short)
        # — accepted cost of wiring a buried drive pin out to its indicator.
        col_x = _snap(r_drive[0])
        elbow = _snap_pt((col_x, T[1]))
        geom.wires.append(WireSeg(a=T, b=elbow, net=drive_net))      # along the pin row to the column
        if elbow != r_drive:
            geom.wires.append(WireSeg(a=elbow, b=r_drive, net=drive_net))  # down to the R drive pin
        return
    knee = (col_x, T[1])                                          # IC pin → R drive (L-jog)
    geom.wires.append(WireSeg(a=T, b=knee, net=drive_net))
    if (knee[0], knee[1]) != (r_drive[0], r_drive[1]):
        geom.wires.append(WireSeg(a=knee, b=r_drive, net=drive_net))


def _load_cap(geom: Geometry, parts: dict, catalog, cap_ref: str, node, node_net: str,
              o, gnd_net: str, *, gap=7.62):
    """One crystal load cap: HORIZONTAL, sitting one gap OUTBOARD of `node` along the
    edge-outward ``o``. Cap pin1 (the node side) wires straight back to ``node``; pin2
    carries a GND glyph pointing further outward. Query-actual-pins + flip so pin1 lands
    on the node side (the netlist check pins Cl*.1 on the XTAL net, Cl*.2 on GND)."""
    center = _snap_pt((node[0] + o[0] * gap, node[1] + o[1] * gap))
    parts[cap_ref] = replace(parts[cap_ref], at_mm=center, rotation_deg=90.0)
    pin = lambda n: _snap_pt(pin_world_position(parts[cap_ref], n, catalog))
    if _d2(pin("1"), node) > _d2(pin("2"), node):   # pin1 must be the inner (node) pin
        parts[cap_ref] = replace(parts[cap_ref], rotation_deg=270.0)
    p1, p2 = pin("1"), pin("2")
    geom.part_poses[cap_ref] = (center, parts[cap_ref].rotation_deg)
    geom.wires.append(WireSeg(a=p1, b=node, net=node_net))               # node side
    geom.power_symbols.append(PowerSym(at=p2, net=gnd_net, outward=o,
                                       rotation=_glyph_rotation_along(gnd_net, o)))


def crystal_load_caps(geom: Geometry, parts: dict, catalog, xtal_ref: str, c1_ref: str,
                      c2_ref: str, ic_ref: str, in_pin: str, out_pin: str,
                      in_net: str, out_net: str, gnd_net: str,
                      *, xtal_gap=11.43, spread=7.62, cap_gap=7.62, knee=5.08):
    """Crystal oscillator cluster — the conventional balanced block.

    ``in_pin`` (top OSC pin, ``in_net``) and ``out_pin`` (bottom, ``out_net``) are
    adjacent on the SAME IC edge. Y1 stands VERTICAL one ``xtal_gap`` outboard of the
    pins; its pin1 carries ``in_net`` (node N1, top), pin2 ``out_net`` (node N2, bottom).
    The nodes are SPREAD ``spread`` above/below the crystal centre (a short riser off
    each crystal pin) so the two load caps — and therefore their GND glyphs — sit far
    enough apart to read as a balanced pair, not a stacked-anchor cluster (the gold's
    ~15 mm load-cap separation). A load cap hangs HORIZONTAL a further ``cap_gap``
    outboard of each node with its GND glyph pointing outward. The two OSC pins jog OUT
    to a knee column ``knee`` outboard of the pins (inboard of Y1, so the verticals never
    cut the crystal body), then up/down to their node, then in. Tight, symmetric,
    force-wired.

    ``xtal_gap`` is kept under the 12 mm critical-attach budget so Y1 reads as adjacent
    to the OSC pins (the gold sits 22 mm out and trips ``critical_attach_far``; we don't).
    Query-actual-pins so pin1/pin2 order is correct regardless of placement rotation."""
    ic = parts[ic_ref]
    Ti = _snap_pt(pin_world_position(ic, in_pin, catalog))    # top OSC pin (in_net)
    To = _snap_pt(pin_world_position(ic, out_pin, catalog))   # bottom OSC pin (out_net)
    o = pin_outward_unit(ic, in_pin, catalog)                 # edge outward (e.g. (-1,0))
    yc = _snap((Ti[1] + To[1]) / 2)
    xc = _snap(Ti[0] + o[0] * xtal_gap)
    # Y1 vertical; flip so pin1 (in_net) sits on the in_pin (top) side.
    parts[xtal_ref] = replace(parts[xtal_ref], at_mm=(xc, yc), rotation_deg=270.0)
    xpin = lambda n: _snap_pt(pin_world_position(parts[xtal_ref], n, catalog))
    if _d2(xpin("1"), Ti) > _d2(xpin("2"), Ti):
        parts[xtal_ref] = replace(parts[xtal_ref], rotation_deg=90.0)
    p1, p2 = xpin("1"), xpin("2")                             # crystal pin tips
    geom.part_poses[xtal_ref] = ((xc, yc), parts[xtal_ref].rotation_deg)
    # Nodes spread above/below centre; a riser ties each crystal pin to its node.
    sgn = -1.0 if p1[1] < p2[1] else 1.0                      # p1 is the upper pin?
    N1 = (xc, _snap(yc + sgn * spread))
    N2 = (xc, _snap(yc - sgn * spread))
    for pin_w, N, net in ((p1, N1, in_net), (p2, N2, out_net)):
        if pin_w != N:
            geom.wires.append(WireSeg(a=pin_w, b=N, net=net))            # riser
    # OSC pins jog OUT to a knee column, vertically to the node y, then in to the node.
    kx = _snap(Ti[0] + o[0] * knee)
    for T, N, net in ((Ti, N1, in_net), (To, N2, out_net)):
        geom.wires.append(WireSeg(a=T, b=(kx, T[1]), net=net))            # out to knee col
        if T[1] != N[1]:
            geom.wires.append(WireSeg(a=(kx, T[1]), b=(kx, N[1]), net=net))  # vertical
        if (kx, N[1]) != (N[0], N[1]):
            geom.wires.append(WireSeg(a=(kx, N[1]), b=N, net=net))        # in to node
    # Load caps, symmetric about the crystal, GND pointing outward.
    _load_cap(geom, parts, catalog, c1_ref, N1, in_net, o, gnd_net, gap=cap_gap)
    _load_cap(geom, parts, catalog, c2_ref, N2, out_net, o, gnd_net, gap=cap_gap)


def opamp_inv_feedback(geom: Geometry, parts: dict, catalog, ic_ref: str, out_pin: str,
                       ninv_pin: str, rin_ref: str, rf_ref: str, in_net: str,
                       ninv_net: str, out_net: str, *, gap=7.62, rise=7.62, vin_lead=7.62):
    """Inverting-amp feedback network — Rin in series from the input to the inverting
    node (NINV), Rf feeding OUT back to NINV. The conventional two-resistor block beside
    the op-amp's OUT/(−) pins.

    ``out_pin`` and ``ninv_pin`` are adjacent on the IC edge (OUT above NINV). Rin is
    HORIZONTAL at the NINV-pin row: its inboard pin sits on the NINV junction Nn (a 3-way
    node with the IC NINV pin), its outboard pin leads to the ``in_net`` port. Rf is
    HORIZONTAL one ``rise`` ABOVE Rin, spanning Nn's column to the OUT column: its NINV end
    drops to Nn, its OUT end drops to the OUT pin — the feedback loop. Rf sits above the
    top (OUT) pin, so a resistor body tops the subsystem box and the OUT pin clears the
    title strip. Query-actual-pins so each resistor end lands on the right net (Rin.1=in_net,
    Rin.2=NINV; Rf.1=NINV, Rf.2=out_net)."""
    ic = parts[ic_ref]
    T1 = _snap_pt(pin_world_position(ic, out_pin, catalog))      # OUT pin (top)
    T2 = _snap_pt(pin_world_position(ic, ninv_pin, catalog))     # NINV pin
    o = pin_outward_unit(ic, ninv_pin, catalog)                  # outward (left)
    Nn = (_snap(T2[0] + o[0] * gap), T2[1])                      # NINV junction
    geom.wires.append(WireSeg(a=T2, b=Nn, net=ninv_net))         # NINV pin → junction
    # Rin: horizontal, inboard pin on Nn, outboard pin → in_net port.
    rin_c = (_snap(Nn[0] + o[0] * 3.81), T2[1])
    parts[rin_ref] = replace(parts[rin_ref], at_mm=rin_c, rotation_deg=90.0)
    rpin = lambda n: _snap_pt(pin_world_position(parts[rin_ref], n, catalog))
    if _d2(rpin("2"), Nn) > _d2(rpin("1"), Nn):     # pin2 (NINV) must be the inboard (Nn) pin
        parts[rin_ref] = replace(parts[rin_ref], rotation_deg=270.0)
    geom.part_poses[rin_ref] = (rin_c, parts[rin_ref].rotation_deg)
    ri_in, ri_ninv = rpin("1"), rpin("2")
    if ri_ninv != Nn:
        geom.wires.append(WireSeg(a=ri_ninv, b=Nn, net=ninv_net))
    vin = (_snap(ri_in[0] + o[0] * vin_lead), ri_in[1])
    geom.wires.append(WireSeg(a=ri_in, b=vin, net=in_net))
    geom.labels.append(LabelGlyph(at=vin, net=in_net))           # input port
    # Rf: horizontal, one rise above; NINV end above Nn, OUT end above the OUT pin.
    rf_c = (_snap((Nn[0] + T1[0]) / 2), _snap(T2[1] - rise))
    parts[rf_ref] = replace(parts[rf_ref], at_mm=rf_c, rotation_deg=90.0)
    fpin = lambda n: _snap_pt(pin_world_position(parts[rf_ref], n, catalog))
    if _d2(fpin("1"), Nn) > _d2(fpin("2"), Nn):     # pin1 (NINV) must be on the Nn side
        parts[rf_ref] = replace(parts[rf_ref], rotation_deg=270.0)
    geom.part_poses[rf_ref] = (rf_c, parts[rf_ref].rotation_deg)
    rf_ninv, rf_out = fpin("1"), fpin("2")
    for end, drop_y, tip, net in ((rf_ninv, Nn[1], Nn, ninv_net),
                                  (rf_out, T1[1], T1, out_net)):
        knee = (end[0], drop_y)
        if end != knee:
            geom.wires.append(WireSeg(a=end, b=knee, net=net))   # drop to the pin row
        if knee != tip:
            geom.wires.append(WireSeg(a=knee, b=tip, net=net))   # in to the pin
    # OUT label on the feedback drop ABOVE the pin (at the pin tip it collides with the
    # connector's pin-number text).
    geom.labels.append(LabelGlyph(at=(rf_out[0], _snap(T1[1] - 3.81)), net=out_net))


def opamp_inv_feedback_real(geom: Geometry, parts: dict, catalog, ic_ref: str,
                            out_pin: str, ninv_pin: str, rin_ref: str, rf_ref: str,
                            in_net: str, ninv_net: str, out_net: str,
                            *, rin_gap=10.16, vin_lead=7.62, rf_rise=17.78):
    """Inverting-amp feedback network around a REAL triangle op-amp symbol.

    Unlike the connector-stub ``opamp_inv_feedback`` (OUT and NINV on the SAME edge),
    a real op-amp has its OUTPUT pin on the RIGHT (apex) and the inverting (−) input on
    the LEFT. The conventional inverting topology is built accordingly:

      - Rin: HORIZONTAL, just left of the (−) pin. Its inboard end sits on the NINV
        junction Nn (a 3-way node: the IC − pin, Rin, and Rf's left drop); its outboard
        end leads to the ``in_net`` (V_IN) port further left.
      - Rf: HORIZONTAL, placed ABOVE the op-amp body, spanning from the NINV column
        (left) to the OUT column (right). Its left end drops to Nn (the inverting node);
        its right end ties to the OUTPUT pin via an up-and-over wire — the feedback arc
        from OUT back to (−).

    Pins are queried so each resistor end lands on the right net regardless of the
    library's pin-1/pin-2 ordering (Rin: in_net / NINV; Rf: NINV / out_net)."""
    ic = parts[ic_ref]
    Tout = _snap_pt(pin_world_position(ic, out_pin, catalog))     # OUT pin (right, +x)
    Tninv = _snap_pt(pin_world_position(ic, ninv_pin, catalog))   # NINV pin (left, −x)
    o = pin_outward_unit(ic, ninv_pin, catalog)                   # outward (left)
    Nn = (_snap(Tninv[0] + o[0] * rin_gap), Tninv[1])             # NINV junction
    geom.wires.append(WireSeg(a=Tninv, b=Nn, net=ninv_net))       # − pin → junction

    # Rin: horizontal, inboard pin on Nn, outboard pin → in_net port.
    rin_c = (_snap(Nn[0] + o[0] * 3.81), Nn[1])
    parts[rin_ref] = replace(parts[rin_ref], at_mm=rin_c, rotation_deg=90.0)
    rpin = lambda n: _snap_pt(pin_world_position(parts[rin_ref], n, catalog))
    if _d2(rpin("2"), Nn) > _d2(rpin("1"), Nn):     # pin2 (NINV) must be the inboard (Nn) pin
        parts[rin_ref] = replace(parts[rin_ref], rotation_deg=270.0)
    geom.part_poses[rin_ref] = (rin_c, parts[rin_ref].rotation_deg)
    ri_in, ri_ninv = rpin("1"), rpin("2")
    if ri_ninv != Nn:
        geom.wires.append(WireSeg(a=ri_ninv, b=Nn, net=ninv_net))
    vin = (_snap(ri_in[0] + o[0] * vin_lead), ri_in[1])
    geom.wires.append(WireSeg(a=ri_in, b=vin, net=in_net))
    geom.labels.append(LabelGlyph(at=vin, net=in_net))           # input port

    # Rf: horizontal, one rise ABOVE the (−) pin row, spanning Nn's column → OUT's column.
    rf_y = _snap(Tninv[1] - rf_rise)
    rf_c = (_snap((Nn[0] + Tout[0]) / 2), rf_y)
    parts[rf_ref] = replace(parts[rf_ref], at_mm=rf_c, rotation_deg=90.0)
    fpin = lambda n: _snap_pt(pin_world_position(parts[rf_ref], n, catalog))
    if abs(fpin("1")[0] - Nn[0]) > abs(fpin("2")[0] - Nn[0]):  # pin1 (NINV) on the Nn (left) side
        parts[rf_ref] = replace(parts[rf_ref], rotation_deg=270.0)
    geom.part_poses[rf_ref] = (rf_c, parts[rf_ref].rotation_deg)
    rf_ninv, rf_out = fpin("1"), fpin("2")
    # left end (rf_ninv) drops to the NINV junction Nn
    if rf_ninv[0] != Nn[0]:
        geom.wires.append(WireSeg(a=rf_ninv, b=(Nn[0], rf_ninv[1]), net=ninv_net))
    geom.wires.append(WireSeg(a=(Nn[0], rf_ninv[1]), b=Nn, net=ninv_net))
    # right end (rf_out) up-and-over to the OUT pin (right side of the triangle)
    knee = (rf_out[0], rf_out[1])
    out_up = (Tout[0], rf_out[1])                                # over the body at Rf height
    if rf_out[0] != Tout[0]:
        geom.wires.append(WireSeg(a=rf_out, b=out_up, net=out_net))
    geom.wires.append(WireSeg(a=out_up, b=Tout, net=out_net))    # down to the OUT pin
    # OUT label ON the up-and-over knee (a wire vertex, so it's not dangling). The knee
    # sits at the Rf height — well above the OUT pin, clear of the pin-number text.
    geom.labels.append(LabelGlyph(at=out_up, net=out_net))


def place_opamp_supply_unit(geom: Geometry, parts: dict, catalog, anchor: str,
                            decaps, *, power_unit=None):
    """Place a multi-gate op-amp's shared SUPPLY unit (V+/V−) as its OWN symbol
    instance and bypass each rail.

    A dual op-amp like the LM358 splits its pins across KiCad *units*: gate A on
    unit 1 (already placed at ``anchor``), gate B on unit 2 (unused here), and the
    shared V± supply on a third unit. Those supply pins only render — and only
    connect — when that unit is emitted as a SEPARATE ``(symbol …)`` carrying the
    same Reference (KiCad ties the units into one component by matching Reference).
    Emitting just ``(unit 1)`` drops V± entirely (``power_pin_not_driven`` + a
    truncated netlist) — the gap this motif closes.

    We stand the supply unit just RIGHT of the gate triangle (clear of Rin on the
    left and the Rf feedback arc over the top), wire each supply pin out to its
    rail label, drop a PWR_FLAG to drive it (the supply pins are ``power_in`` —
    ERC's ``power_pin_not_driven`` needs a ``power_out`` source on the net), and
    stand each bypass cap GND-down in a column beside the unit. Returns the
    synthetic ``parts`` key of the placed supply unit."""
    from kicad_mcp.authoring.sch_gd.ir import PowerSym
    from placer import _bulk_cap                     # lazy: placer imports motifs
    lib = _lib_id(parts[anchor])
    supply_pins = {d["pin"] for d in decaps if d.get("pin")}
    if power_unit is None:
        # V± live together on the op-amp's dedicated power unit (the highest unit).
        units = {catalog.pin_unit(lib, p) for p in supply_pins}
        power_unit = max(units) if units else 1
    anchor_unit = int(getattr(parts[anchor], "unit", 1) or 1)
    bbox = body_world_bbox(parts[anchor], lib, catalog)
    if power_unit == anchor_unit:
        # Single-unit symbol (the connector-stub spec): V± already sit on the
        # placed gate-A instance — bypass them in place, no second instance.
        # Byte-identical with the pre-multi-unit at-pin op-amp bypass.
        pwr, key = parts[anchor], anchor
        col_x = _snap(bbox[2] + 5.08)
        cy0 = (bbox[1] + bbox[3]) / 2
    else:
        # True multi-gate symbol: stand the supply unit as its OWN instance just
        # right of the gate triangle, sharing U1's reference.
        px = _snap(bbox[2] + 12.7)                  # clear of Rf (top) / Rin (left)
        py = _snap((bbox[1] + bbox[3]) / 2)
        key = f"{anchor}#u{power_unit}"
        parts[key] = replace(parts[anchor], unit=power_unit, at_mm=(px, py),
                             rotation_deg=0.0)
        geom.part_poses[key] = ((px, py), 0.0)
        pwr = parts[key]
        col_x = _snap(px + 11.43)                    # bypass-cap column, right of V± pins
        cy0 = py
    from kicad_mcp.authoring.sch_gd.occupancy import rotation_for_outward
    for i, d in enumerate(sorted(decaps, key=lambda d: d["net"])):
        pin, net = d["pin"], d["net"]
        T = _snap_pt(pin_world_position(pwr, pin, catalog))
        o = pin_outward_unit(pwr, pin, catalog)
        if catalog.pin_type(lib, pin) == "power_in":
            # A real op-amp's V± are power_in pins → ERC needs a power_out driver. Place
            # the PWR_FLAG DIRECTLY ON the supply pin tip with its body extending
            # OUTWARD (the gnd_pin_glyph pattern), and a rail label on the same node.
            # No connecting stub is drawn — the flag's own pin coincides with the supply
            # pin, so there is nothing for a wire to run through (wire_through_own_power_body).
            # The bypass cap ties to the same rail by net name. Connector-stub pins are
            # passive, so this branch is skipped there and that demo is unchanged.
            geom.power_symbols.append(PowerSym(
                at=T, net=net, outward=o, rotation=rotation_for_outward(net, o),
                lib="power:PWR_FLAG"))
            geom.labels.append(LabelGlyph(at=T, net=net))
        else:
            mid = (_snap(T[0] + o[0] * 5.08), _snap(T[1] + o[1] * 5.08))
            geom.wires.append(WireSeg(a=T, b=mid, net=net))
            rail_marker(geom, mid, net, o)          # names the rail
        cy = _snap(cy0 + (1 if i else -1) * 8.89)
        _bulk_cap(geom, parts, catalog, d["ref"], (col_x, cy), net, "GND")
    return key


def _vert_2pin(geom: Geometry, parts: dict, catalog, ref: str, col_x, center_y,
               *, pin1_top=True):
    """Place a 2-pin part VERTICAL at (col_x, center_y) with pin1 (or pin2) on top.
    Handles parts that are horizontal at rot 0 (Device:LED) by falling through to rot 90.
    Returns (pin1_world, pin2_world)."""
    c = _snap_pt((col_x, center_y))
    pin = lambda n: _snap_pt(pin_world_position(parts[ref], n, catalog))
    for rot in (0.0, 90.0):
        parts[ref] = replace(parts[ref], at_mm=c, rotation_deg=rot)
        if abs(pin("1")[1] - pin("2")[1]) > 1.0:    # vertically separated
            break
    if (pin("1")[1] < pin("2")[1]) != pin1_top:     # flip so the named pin is on top
        parts[ref] = replace(parts[ref], rotation_deg=(parts[ref].rotation_deg + 180) % 360)
    geom.part_poses[ref] = (c, parts[ref].rotation_deg)
    return pin("1"), pin("2")


def nmos_low_side_switch(geom: Geometry, parts: dict, catalog, q_ref: str, rg_ref: str,
                         rpd_ref: str, rs_ref: str, led_ref: str, q_center,
                         gpio_net: str, gate_net: str, drain_net: str, load_net: str,
                         supply_net: str, gnd_net: str, *, gate_gap=10.16, leg=3.81):
    """Low-side N-MOSFET switch stage, built around a REAL MOSFET symbol
    (``Transistor_FET:Q_NMOS_GSD``: gate ← left, drain ↑ top, source ↓ bottom) rather than
    a generic connector stub. The real pin geometry lets the sub-circuit read conventionally:

      - GATE drive LEFT of Q: GPIO → Rg (vertical) → GATE node → Q.gate; Rpd (vertical) pulls
        the GATE node down to GND. The GATE node is a 3-way junction (Rg, Rpd, the gate wire).
      - DRAIN load ABOVE Q: Q.drain ↑ into D1 (LED) ↑ into Rs ↑ to the supply port — a straight
        vertical chain on the drain pin (which points up).
      - SOURCE ↓ to a GND glyph.

    Each 2-pin part is placed by `_vert_2pin` + query-actual-pins so the spec's pin→net map
    holds (Rg.1=GPIO/Rg.2=GATE, Rpd.1=GATE/Rpd.2=GND, D1.1=load/D1.2=drain, Rs.1=supply/Rs.2=load)."""
    parts[q_ref] = replace(parts[q_ref], at_mm=_snap_pt(q_center), rotation_deg=0.0)
    geom.part_poses[q_ref] = (_snap_pt(q_center), 0.0)
    G = _snap_pt(pin_world_position(parts[q_ref], "1", catalog))   # gate, points left
    S = _snap_pt(pin_world_position(parts[q_ref], "2", catalog))   # source, points down
    D = _snap_pt(pin_world_position(parts[q_ref], "3", catalog))   # drain, points up
    # --- gate drive, left of Q ---
    Gn = (_snap(G[0] - gate_gap), G[1])                            # GATE junction
    geom.wires.append(WireSeg(a=G, b=Gn, net=gate_net))
    rp1, rp2 = _vert_2pin(geom, parts, catalog, rg_ref, Gn[0], _snap(Gn[1] - leg - 3.81),
                          pin1_top=True)                           # Rg.1=GPIO top / Rg.2=GATE bot
    geom.wires.append(WireSeg(a=rp2, b=Gn, net=gate_net))
    gp = (rp1[0], _snap(rp1[1] - leg))
    geom.wires.append(WireSeg(a=rp1, b=gp, net=gpio_net))
    geom.labels.append(LabelGlyph(at=gp, net=gpio_net))           # GPIO input port
    pp1, pp2 = _vert_2pin(geom, parts, catalog, rpd_ref, Gn[0], _snap(Gn[1] + leg + 3.81),
                          pin1_top=True)                           # Rpd.1=GATE top / Rpd.2=GND bot
    geom.wires.append(WireSeg(a=Gn, b=pp1, net=gate_net))
    geom.power_symbols.append(PowerSym(at=pp2, net=gnd_net, outward=(0.0, 1.0)))  # GND down
    # --- source to GND ---
    sg = (S[0], _snap(S[1] + leg))
    geom.wires.append(WireSeg(a=S, b=sg, net=gnd_net))
    geom.power_symbols.append(PowerSym(at=sg, net=gnd_net, outward=(0.0, 1.0)))
    # --- drain load chain, above Q ---
    d1, d2 = _vert_2pin(geom, parts, catalog, led_ref, D[0], _snap(D[1] - leg - 3.81),
                        pin1_top=True)                             # D1.1=load top / D1.2=drain bot
    geom.wires.append(WireSeg(a=d2, b=D, net=drain_net))
    s1, s2 = _vert_2pin(geom, parts, catalog, rs_ref, D[0], _snap(d1[1] - leg - 3.81),
                        pin1_top=True)                             # Rs.1=supply top / Rs.2=load bot
    geom.wires.append(WireSeg(a=s2, b=d1, net=load_net))
    sp = (s1[0], _snap(s1[1] - leg))
    geom.wires.append(WireSeg(a=s1, b=sp, net=supply_net))
    rail_marker(geom, sp, supply_net, (0.0, -1.0))                # supply port up


def cap_pin_to_gnd(geom: Geometry, parts: dict, catalog, cap_ref: str, anchor, anchor_net: str,
                   gnd_net: str, *, gap=5.08):
    """A decoupling/rail cap hanging DOWN off a rail point: cap vertical, its top pin wired
    to ``anchor`` (the rail), GND glyph down off the bottom pin. The cap column sits one
    ``gap`` below the anchor so the cap body clears the rail wire."""
    c1, c2 = _vert_2pin(geom, parts, catalog, cap_ref, anchor[0], _snap(anchor[1] + gap + 3.81),
                        pin1_top=True)
    geom.wires.append(WireSeg(a=anchor, b=c1, net=anchor_net))
    geom.power_symbols.append(PowerSym(at=c2, net=gnd_net, outward=(0.0, 1.0)))


def _leg_segs(T, o, l_end, bridge_y, *, stub=2.54):
    """The orthogonal segments routing an IC pin up to the inductor end at ``bridge_y``.
    A SIDE pin stubs one grid OUTWARD (``o``) first so its vertical clears any pin stacked
    above it on the same edge (the buck's OUT directly below EN); a top/bottom pin rises
    straight up. Returns ``[(a, b), ...]``."""
    segs = []
    if abs(o[1]) < 0.5:                                   # side pin: stub outward first
        elbow = _snap_pt((T[0] + o[0] * stub, T[1]))
        if elbow != T:
            segs.append((T, elbow))
    else:
        elbow = T
    up = (elbow[0], bridge_y)
    if up != elbow:
        segs.append((elbow, up))
    if up != l_end:
        segs.append((up, l_end))
    return segs


def _segs_cross_existing(geom, segs, net) -> bool:
    """True if any proposed segment crosses an EXISTING wire of a DIFFERENT net — i.e.
    wiring this leg would draw an inter-net crossing (the buck's OUT leg over the EN/RSEL
    pull-up routing). Used to decide wire-vs-label for a bridge leg."""
    for a, b in segs:
        for w in geom.wires:
            if getattr(w, "net", None) == net:
                continue
            if _segs_cross(a, b, w.a, w.b) or _pt_on_seg(w.a, a, b) or _pt_on_seg(w.b, a, b):
                return True
    return False


def _emit_segs(geom, segs, net):
    for a, b in segs:
        if a != b:
            geom.wires.append(WireSeg(a=a, b=b, net=net))


def _rail_marker_outboard(geom: Geometry, T, o, net: str, *, lead=5.08):
    """Place a rail marker on a short same-net stub OUTWARD off a pin / inductor end, so
    its glyph (or net label) clears the pin NAME / pin NUMBER it would otherwise sit on
    (the at-pin label_over_pin_text the buck's VOUT / FB / inductor-rail-end glyphs caused).
    Connectivity is preserved by the stub; returns the marker anchor."""
    stub = _snap_pt((T[0] + o[0] * lead, T[1] + o[1] * lead))
    if stub != T:
        geom.wires.append(WireSeg(a=T, b=stub, net=net))
    rail_marker(geom, stub, net, o)
    return stub


def _rail_label_outboard_guarded(geom, parts, catalog, T, o, net, *, lead=5.08,
                                 exclude=None):
    """Body-aware outboard rail LABEL (E-A2): push a named-rail label OUTWARD off the pin onto
    a same-net stub so it clears the pin name, SLIDING the anchor further out (in 2.54 steps)
    until the label's TEXT footprint is clear of every symbol body. If nothing clears, fall
    back to the at-pin marker (no worse than today's at-pin label — a SOFT pin-text graze
    beats a HARD label-in-body). Recognised rails still get a power glyph (the serializer stubs
    those itself). Returns the anchor used.

    Uses the same ``_port_label_bbox`` text model + body-overlap test the bare-port outward
    guard uses, so the clearance decision matches the detector's (a point-in-bbox check can't
    predict the text bbox — a stub anchored at a body EDGE still grows its text INTO it)."""
    from kicad_mcp.authoring.sch.power_symbols import power_symbol_for
    if power_symbol_for(net):
        rail_marker(geom, T, net, o)                 # recognised rail → power glyph
        return T
    from kicad_mcp.authoring.sch_gd.layer1_geometry.port_label import (
        _justify_rotation_for_outward, _port_label_bbox)
    from kicad_mcp.authoring.sch_gd.occupancy import power_symbol_bbox
    bodies = []                                      # SYMBOL bodies — a label buried in one is HARD
    for r, p in parts.items():
        if r == exclude:
            continue
        try:
            bodies.append(body_world_bbox(p, _lib_id(p), catalog))
        except Exception:
            pass
    # Wire-only obstacles: a stub WIRE through a power-glyph body is a real lethal/HARD
    # (wire_through_own_power_body); the placer keepout box is generous, so it is used only for
    # the WIRE test, not the label-text test (a label grazing a glyph is a lesser concern the
    # scorer judges directly, and the keepout box over-rejects clean placements).
    seg_obstacles = list(bodies)
    for ps in geom.power_symbols:
        try:
            seg_obstacles.append(power_symbol_bbox(ps.net, ps.sym_at or ps.at,
                                                   rotation=int(ps.rotation)))
        except Exception:
            pass
    # foreign pin tips — the stub wire may not run THROUGH one (a wire_through_foreign_pin
    # lethal). Skip the source pin itself and the excluded part's pins (the stub legitimately
    # leaves from those).
    pin_tips = []
    for r, p in parts.items():
        if r == exclude:
            continue
        try:
            for pn in catalog.pin_numbers(_lib_id(p)):
                pt = _snap_pt(pin_world_position(p, pn, catalog))
                if abs(pt[0] - T[0]) > 1e-6 or abs(pt[1] - T[1]) > 1e-6:
                    pin_tips.append(pt)
        except Exception:
            pass

    def _bb_hit(bb):                                 # label TEXT bbox vs a SYMBOL body
        for ob in bodies:
            if bb[0] < ob[2] and bb[2] > ob[0] and bb[1] < ob[3] and bb[3] > ob[1]:
                return True
        return False

    def _seg_hit(a, b):                              # the stub WIRE (axis-aligned) vs bodies/glyphs/pins
        lo_x, hi_x = sorted((a[0], b[0]))
        lo_y, hi_y = sorted((a[1], b[1]))
        for ob in seg_obstacles:
            if lo_x < ob[2] and hi_x > ob[0] and lo_y < ob[3] and hi_y > ob[1]:
                return True
        for pt in pin_tips:                          # foreign pin STRICTLY interior to the stub
            if (lo_x - 0.05 <= pt[0] <= hi_x + 0.05 and lo_y - 0.05 <= pt[1] <= hi_y + 0.05
                    and (abs(pt[0] - a[0]) > 0.05 or abs(pt[1] - a[1]) > 0.05)
                    and (abs(pt[0] - b[0]) > 0.05 or abs(pt[1] - b[1]) > 0.05)):
                return True
        return False

    justify, rot = _justify_rotation_for_outward(o)
    # Conservative: take the FIRST clean step (smallest lead) only — a far slide on a crowded
    # edge wanders the stub into foreign pins/glyphs. If even that isn't clean, keep the at-pin
    # label (the original SOFT pin-text graze, no regression).
    for step in range(3):
        s = _snap_pt((T[0] + o[0] * (lead + step * 2.54),
                      T[1] + o[1] * (lead + step * 2.54)))
        if (s != T and not _bb_hit(_port_label_bbox(net, s, rot, justify))
                and not _seg_hit(T, s)):
            geom.wires.append(WireSeg(a=T, b=s, net=net))
            geom.labels.append(LabelGlyph(at=s, net=net, rotation=float(rot), justify=justify))
            return s
    rail_marker(geom, T, net, o)                     # nothing clears → at-pin (unchanged)
    return T


def _emit_bridge_leg(geom: Geometry, T, o, l_end, net: str, bridge_y, *,
                     allow_label=False, max_stub=15.24):
    """Route an IC pin up to the inductor end at ``bridge_y``.

    The minimal leg (one-grid outward stub → up → horizontal in) is used when it is
    crossing-free. Otherwise — when ``allow_label`` (the rail end, a NAMED rail the bridged
    pin also carries via its own glyph) — the inductor end is tied with a rail MARKER, so the
    NAME unifies the node with no inter-net crossing. The SW end is a private node with no
    global label, so it must WIRE: when its minimal stub would cross an appendage on the
    adjacent row (LX/OUT are middle pins, with a pin + its appendage routing directly above),
    the outward stub is EXTENDED grid-by-grid until the vertical clears that routing. Returns
    True if it wired, False if it labelled."""
    segs = _leg_segs(T, o, l_end, bridge_y)
    if not _segs_cross_existing(geom, segs, net):
        _emit_segs(geom, segs, net)
        return True
    # Minimal leg crosses. Try EXTENDING the outward stub grid-by-grid until the vertical clears —
    # this physically WIRES the inductor end to its pin (completing the buck/boost loop: L's output
    # reaches the OUT pin, not just a same-name label floating off the pad). Done for the rail end
    # too (formerly it dropped straight to a label, leaving the output node net-less — the wire that
    # then crossed a neighbouring rail read as a lethal short). The label stays only as last resort.
    s = 2.54 + 2.54
    while s <= max_stub:                                 # extend the outward stub past it
        elbow = _snap_pt((T[0] + o[0] * s, T[1]))
        legs = [(T, elbow), (elbow, (elbow[0], bridge_y)), ((elbow[0], bridge_y), l_end)]
        if not _segs_cross_existing(geom, legs, net):
            _emit_segs(geom, legs, net)
            return True
        s += 2.54
    if allow_label:
        _rail_marker_outboard(geom, l_end, (0.0, -1.0), net)  # glyph up, off the inductor pin
        return False
    _emit_segs(geom, segs, net)                          # give up: wire the minimal leg
    return True


def _rail_cap_column(geom: Geometry, parts: dict, catalog, caps, T, o, rail_net: str,
                     gnd_net: str, *, base=7.62, pitch=7.62, band=6.0):
    """Place the output caps as a FAN on the ``rail_net`` rail: vertical caps (GND down) in a
    clear lane along ``o`` from the VOUT pin ``T``, their top pins joined by a horizontal BUS so
    they read as one tied node (not N independent rail glyphs floating apart). The bus carries
    ONE rail glyph, and — when the path back to VOUT is clear of placed bodies — a wire ties the
    bus to the VOUT pin so the fan visibly hangs off the output. The lane starts beyond the
    farthest placed body within ``±band`` of ``T``'s axis."""
    start = base
    blocking = []
    for r, (pos, _rot) in geom.part_poses.items():
        d_perp = abs((pos[0] - T[0]) * (-o[1]) + (pos[1] - T[1]) * o[0])
        d_along = (pos[0] - T[0]) * o[0] + (pos[1] - T[1]) * o[1]
        if d_perp <= band and d_along > 0:
            start = max(start, d_along + pitch)
            blocking.append(r)
    head = _snap_pt((T[0] + o[0] * start, T[1] + o[1] * start))
    tops = []
    for i, cref in enumerate(caps):
        tap = _snap_pt((head[0] + o[0] * i * pitch, head[1] + o[1] * i * pitch))
        c1, c2 = _vert_2pin(geom, parts, catalog, cref, tap[0], _snap(tap[1] + 3.81),
                            pin1_top=True)
        tops.append(c1)
        geom.power_symbols.append(PowerSym(at=c2, net=gnd_net, outward=(0.0, 1.0)))  # GND down
    if not tops:
        return
    tops.sort(key=lambda p: p[0] * o[0] + p[1] * o[1])
    for a, b in zip(tops, tops[1:]):                          # bus joining the cap top pins
        geom.wires.append(WireSeg(a=a, b=b, net=rail_net))
    near = tops[0]
    # Tie the bus back to the VOUT pin when the straight run is clear of the bodies that pushed
    # the lane out (R12/R13 on the buck's output edge); else a rail glyph names the bus.
    clear = all(abs(geom.part_poses[r][0][1] - T[1]) > 3.0 or
                (geom.part_poses[r][0][0] - T[0]) * o[0] <= 0 or
                (geom.part_poses[r][0][0] - near[0]) * o[0] >= 0 for r in blocking)
    if clear and abs(near[1] - T[1]) < 0.05:
        geom.wires.append(WireSeg(a=T, b=near, net=rail_net))
    else:
        rail_marker(geom, tops[-1], rail_net, (0.0, -1.0))    # one rail glyph on the bus end


def _place_net_label_clear(geom, parts, catalog, canvas, at, o, net, *, max_steps=5):
    """Drop a net label for ``net`` at ``at`` — but if a ``Canvas`` is given and the label's text
    box would land inside a symbol body, slide it OUTWARD along ``o`` (stub back, same net) until
    its footprint clears every body. Falls back to ``at`` if nothing clears (no worse than today).
    The Slice-2 ``is_free(label_box)`` guard, generalising the exit-port "don't sit a label on a
    body" rule to a motif's own net labels. Returns the anchor used."""
    from kicad_mcp.authoring.sch.power_symbols import power_symbol_for
    if power_symbol_for(net):                  # recognised rail → symmetric power glyph, no grow
        rail_marker(geom, at, net, o)
        return at
    from kicad_mcp.authoring.sch_gd.layer1_geometry.port_label import (
        _justify_rotation_for_outward, _port_label_bbox)
    # Orient the TEXT outward (grow away from the IC) — the bare rail_marker grew it rightward
    # back over the inductor (the u3 label_inside_body). Then slide the anchor out if even the
    # outward label still hits a body.
    jst, rt = _justify_rotation_for_outward(o)
    spot = at
    if canvas is not None:
        canvas.sync_from_geom(geom, parts, catalog)
        for step in range(max_steps):
            cand = _snap_pt((at[0] + o[0] * step * 2.54, at[1] + o[1] * step * 2.54))
            if canvas.is_free(_port_label_bbox(net, cand, rt, jst), kinds={"body"}):
                spot = cand
                break
    if spot != at:
        geom.wires.append(WireSeg(a=at, b=spot, net=net))   # same-net stub keeps it connected
    geom.labels.append(LabelGlyph(at=spot, net=net, rotation=float(rt), justify=jst))
    return spot


def _buck_cut_sw_cap_band(geom, parts, catalog, ic, out_caps, rail_net, gnd_net, canvas, *,
                          cap_gap=10.16, cap_pitch=7.62):
    """Fan the cut-SW buck's OUTPUT decaps in a clear horizontal band BELOW the IC, tied to the
    rail BY NAME (one rail glyph on the bus; the rail pin is named outboard by the caller). The
    band's top comes from ``canvas.free_band`` so it stacks disjoint from the remote-indicator
    lane and K1's free lane — never across the switch-node row (the u3 +VSYS-through-L1 ratsnest
    the inline draw produced). Caps stand vertical (GND down), centred under the IC body, their
    top pins joined by a horizontal ``rail_net`` bus. When ``canvas`` is None (a direct caller),
    the band top falls back to a local geom scan + ``cap_gap``."""
    lid = _lib_id(ic)
    body = body_world_bbox(ic, lid, catalog)
    width = max(0, len(out_caps) - 1) * cap_pitch
    cx0 = _snap((body[0] + body[2]) / 2.0 - width / 2.0)
    if canvas is not None:
        canvas.sync_from_geom(geom, parts, catalog)
        row_y = canvas.free_band(below_y=body[3], gap=cap_gap, height=10.16,
                                 x_span=(cx0 - 3.81, cx0 + width + 3.81),
                                 owner="buck_cut_sw_fan")[1]
    else:
        ys = [body[3]]
        for r, (pos, _rot) in geom.part_poses.items():
            try:
                ys.append(body_world_bbox(parts[r], _lib_id(parts[r]), catalog)[3])
            except Exception:
                ys.append(pos[1])
        for w in geom.wires:
            ys.append(max(w.a[1], w.b[1]))
        row_y = _snap(max(ys) + cap_gap)
    tops = []
    for i, cref in enumerate(out_caps):
        tap = (_snap(cx0 + i * cap_pitch), row_y)
        c1, c2 = _vert_2pin(geom, parts, catalog, cref, tap[0], _snap(tap[1] + 3.81),
                            pin1_top=True)
        tops.append(c1)
        geom.power_symbols.append(PowerSym(at=c2, net=gnd_net, outward=(0.0, 1.0)))  # GND down
    tops.sort(key=lambda p: p[0])
    for a, b in zip(tops, tops[1:]):                            # bus joining the cap top pins
        geom.wires.append(WireSeg(a=a, b=b, net=rail_net))
    if tops:
        rail_marker(geom, tops[-1], rail_net, (0.0, -1.0))     # one rail glyph on the bus end


def _sys_pin_decaps(geom, parts, catalog, ic, sys_pin, out_caps, rail_net, gnd_net, *,
                    cap_pitch=7.62):
    """Place a buck's OUTPUT decaps (e.g. C7/C8 on +VSYS) CLOSE to the SYS/output pin and WIRE
    them to it — these caps decouple the SYS pin, so they belong AT the pin, not in a remote
    by-name band. A horizontal bypass pair sits in the gap just below the pin, between the
    SYS-edge fan column and the IC body; their tops are bussed on ``rail_net`` (one rail marker on
    the bus) and the bus runs UP to the pin. Vertical caps, GND down."""
    # Caps march RIGHT from just inside the body's left edge — UNDER the body, inboard of the SYS
    # pin (which sits outboard at body[0] - lead). SYS is a BOTTOM-HALF pin, so its down-fan legs +
    # the divider/pull/decap below it own the OUTBOARD strip left of the pin; left-aligning the caps
    # there put C7 in that leg channel and the down legs crossed it. Under the body the caps share
    # no X with the fan, and the +VSYS feed drops below the body before running in (never through
    # the body interior, never into the fan strip).
    T = _snap_pt(pin_world_position(ic, str(sys_pin), catalog))
    body = body_world_bbox(ic, _lib_id(ic), catalog)
    cx0 = _snap(body[0] + 1.27)
    row_y = _snap(body[3] + 7.62)                    # one gap below the body bottom
    tops = []
    for i, cref in enumerate(out_caps):
        cx = _snap(cx0 + i * cap_pitch)
        c1, c2 = _vert_2pin(geom, parts, catalog, cref, cx, _snap(row_y + 3.81), pin1_top=True)
        tops.append(c1)
        geom.power_symbols.append(PowerSym(at=c2, net=gnd_net, outward=(0.0, 1.0)))   # GND down
    tops.sort(key=lambda p: p[0])
    for a, b in zip(tops, tops[1:]):
        geom.wires.append(WireSeg(a=a, b=b, net=rail_net))            # +VSYS bus across the tops
    # SYS pin -> DROP below the body bottom (clear of the body interior) -> across -> in to the
    # nearest cap top, so the feed never crosses the body and never enters the down-fan's strip.
    near = min(tops, key=lambda p: abs(p[0] - T[0]))
    drop_y = _snap(body[3] + 2.54)
    geom.wires.append(WireSeg(a=T, b=(T[0], drop_y), net=rail_net))
    geom.wires.append(WireSeg(a=(T[0], drop_y), b=(near[0], drop_y), net=rail_net))
    if (near[0], drop_y) != near:
        geom.wires.append(WireSeg(a=(near[0], drop_y), b=near, net=rail_net))
    rail_marker(geom, near, rail_net, (0.0, -1.0))                   # one +VSYS marker on the bus


_LEFT_CAP_ANN_DX = 2.54   # mm — how far LEFT of a band cap to pin its Reference/Value captions


def _crowded_vout_cap_band(geom: Geometry, parts: dict, catalog, ic, out_caps, T, o,
                           rail_net: str, gnd_net: str, canvas, *, cap_gap=10.16,
                           cap_pitch=7.62):
    """Fan a buck's OUTPUT decaps in a CLEAR band BELOW the IC body and WIRE them back to the
    VOUT pin ``T`` with a clean dogleg.

    The crowded-VOUT case: the VOUT pin shares its (right) edge with the EN/RSEL appendages and
    a resistor stack, so neither a straight outward fan (the bus collides with R12/R13) nor a
    straight drop from VOUT (it crosses the RSEL pin directly below) is clean. Instead the caps
    stand vertical (GND down) in the open band under the body — found via ``canvas.free_band`` so
    they stack disjoint from anything already placed — and the VOUT pin reaches them by a dogleg
    that first steps OUTBOARD of the pin leads (``o``), then drops to the cap bus and runs in. The
    dogleg is body- and wire-aware (``canvas.is_free`` for legs, ``_segs_cross_existing`` for
    foreign-net wires); if no clean route exists the bus is named by ONE rail glyph (the prior
    by-name tie), never crammed onto the pins."""
    lid = _lib_id(ic)
    body = body_world_bbox(ic, lid, catalog)
    n = len(out_caps)
    width = max(0, n - 1) * cap_pitch
    # Start the cap column just OUTBOARD of the VOUT pin in ``o`` so the tie-back is short, but
    # never left of the body (keeps the fan under/right-of the IC, away from the input side).
    col0 = _snap(max(T[0] + o[0] * cap_gap, body[0]))
    # Local lowest body bottom WITHIN the cap column's x-span (R12 hangs below the body there) —
    # free_band's GLOBAL drop would sink the fan below the test-point lane far from the IC, the
    # critical_attach_far defect. Scan only the obstacles the column would actually hit.
    x_lo, x_hi = col0 - 3.81, col0 + width + 3.81
    skip = set(out_caps)                                      # the caps' own STALE spread poses
    # Obstacles in the cap column BELOW the body, as (top, bottom) intervals. Fit the cap row in
    # the FIRST gap below the body big enough to hold it — don't just sink below the lowest body
    # (a test-point already relocated into the lane would push the fan far from the IC = the
    # critical_attach_far defect). cap_need: the cap body + clearance the row occupies.
    cap_need = 9.0
    obstacles = []
    for r, (pos, _rot) in geom.part_poses.items():
        if r in skip:
            continue
        try:
            bb = body_world_bbox(parts[r], _lib_id(parts[r]), catalog)
        except Exception:
            bb = (pos[0], pos[1], pos[0], pos[1])
        if bb[0] < x_hi and bb[2] > x_lo and bb[3] > body[3] - 1.0:  # in-column, at/below body
            obstacles.append((bb[1], bb[3]))
    obstacles.sort()
    cursor = body[3] + cap_gap                                # first candidate row top
    for top, bot in obstacles:
        if top >= cursor + cap_need:                          # gap before this obstacle fits
            break
        if bot + 1.0 > cursor:                                # obstacle blocks → drop below it
            cursor = bot + cap_gap
    row_y = _snap(cursor)
    tops = []
    for i, cref in enumerate(out_caps):
        tap = (_snap(col0 + i * cap_pitch), row_y)
        c1, c2 = _vert_2pin(geom, parts, catalog, cref, tap[0], _snap(tap[1] + 3.81),
                            pin1_top=True)
        tops.append(c1)
        geom.power_symbols.append(PowerSym(at=c2, net=gnd_net, outward=(0.0, 1.0)))  # GND down
        # Each band cap stands between a rail marker (above, on the last cap) and its own GND
        # glyph (below); with neighbours on both sides the generic autoplacer strands the inner
        # cap's Reference/Value vertically ONTO those glyphs (label_over_annotation). Pin both
        # captions into the clear gap to the cap's LEFT (justify right), at mid-body height where
        # neither the top marker nor the bottom GND glyph reaches.
        geom.annotation_hints[cref] = ((-_LEFT_CAP_ANN_DX, -1.27, "right"),
                                       (-_LEFT_CAP_ANN_DX, 1.27, "right"))
    if not tops:
        return
    tops.sort(key=lambda p: p[0])
    for a, b in zip(tops, tops[1:]):                          # bus joining the cap top pins
        geom.wires.append(WireSeg(a=a, b=b, net=rail_net))
    bus_y = tops[0][1]
    # Dogleg back to VOUT: out from the pin in ``o`` to an elbow clear of the pin column, DOWN to
    # the bus row, then in to the nearest cap top. Try progressively longer outboard leads so the
    # vertical leg clears the stacked pins / their appendages; accept the first body+wire-clean one.
    near = min(tops, key=lambda p: abs(p[0] - T[0]))
    routed = False
    if canvas is not None:
        canvas.sync_from_geom(geom, parts, catalog)
    # Candidate vertical-leg x's, PREFERRING the one aligned with the nearest cap (zero-length
    # bottom leg, drop runs down the cap column away from the neighbours), then stepping outboard.
    elbow_xs = [near[0]] + [_snap(T[0] + o[0] * step * cap_pitch / 2.0)
                            for step in range(1, 7)]
    for elbow_x in elbow_xs:
        if (elbow_x - T[0]) * o[0] <= 0:                      # must step OUTBOARD of the pin
            continue
        e1 = (elbow_x, T[1])
        e2 = (elbow_x, bus_y)
        legs = [(T, e1), (e1, e2), (e2, near)]
        if _segs_cross_existing(geom, legs, rail_net):
            continue
        if canvas is not None and not all(
                canvas.is_free((min(a[0], b[0]) - 0.2, min(a[1], b[1]) - 0.2,
                                max(a[0], b[0]) + 0.2, max(a[1], b[1]) + 0.2),
                               kinds={"body"}) for a, b in legs):
            continue
        _emit_segs(geom, legs, rail_net)
        routed = True
        break
    # Name the node so it unifies with the rest of the rail (L3 output / the +3V0 test point)
    # BY NAME — a wire alone ties caps↔VOUT but not to the remote rail endpoints. One glyph on
    # the bus end is the single named anchor; when the dogleg DIDN'T route, this is also the only
    # tie back (the prior by-name behaviour), so emit it either way.
    rail_marker(geom, tops[-1], rail_net, (0.0, -1.0))


def buck_output_stage(geom: Geometry, parts: dict, catalog, ic_ref: str, plan: dict, *,
                      gap=7.62, cap_gap=10.16, cap_pitch=7.62, fan_gap=7.62,
                      bridge_rise=10.16, canvas=None):
    """Switching-regulator stage — turns a floating ``Device:L`` into a coherent
    buck/boost node, drawn the way the datasheet does.

    FULL stage (``plan['bridge']``) — the inductor stands HORIZONTAL ABOVE the IC, a clean
    TOP BRIDGE between the switch node and its adjacent power pin:

        BUCK :  SW(LX) --L(top bridge)-- VOUT ,  Cout fan GND-down off VOUT
        BOOST:  VIN     --L(top bridge)-- SW   ,  Cout + FB on a SEPARATE VOUT pin

    Each bridged pin routes straight UP to the inductor row; the output caps fan GND-down
    off the VOUT pin (``ovout`` outward); a FB pin sharing the VOUT net ties to it by name.
    The boost's VIN bypass caps stay on the VIN pin (decap classifier) — not claimed here.

    CUT-SW case (``not plan['bridge']`` — BQ, SW external, no IC SW pin) keeps the inline
    draw: inductor one ``gap`` outboard of the rail pin, the SW side a labelled stub, the
    output caps on the rail pin via the decap classifier.

    Keeps SW→L→rail and the whole VOUT node connected. Query-actual-pins so the inductor/
    cap pin order is correct regardless of placement rotation."""
    ic = parts[ic_ref]
    l_ref = plan["l"]
    sw_net, vout_net = plan["sw_net"], plan.get("vout_net")
    out_caps = plan["out_caps"]
    gnd_net = plan.get("gnd", "GND")
    l_sw_pin = str(plan["l_sw_pin"])
    l_other_pin = "2" if l_sw_pin == "1" else "1"

    if plan.get("draw") == "sw_stub":
        # ---- SWITCH-SIDE INDUCTOR STUB (BQ buck): L1 off the SW pin (the switch node, where the
        # bootstrap cap already binds); its OUTPUT pad bound to the rail (+VSYS) by name; the output
        # caps a SEPARATE rail stage at the SYS pin. The correct DC-DC topology — the inductor sits
        # on the switch node, not the output — and it leaves the (saturated) SYS edge free for the
        # appendage fan. ----
        sw_pin, rail_pin = plan["sw_pin"], plan["rail_pin"]
        rail_net = plan["rail_net"]
        T = _snap_pt(pin_world_position(ic, sw_pin, catalog))
        o = pin_outward_unit(ic, sw_pin, catalog)
        lc = _snap_pt((T[0] + o[0] * (gap + 3.81), T[1] + o[1] * (gap + 3.81)))
        if canvas is not None:
            try:
                from canvas import PHASE1
                bb = body_world_bbox(replace(parts[l_ref], at_mm=lc, rotation_deg=90.0),
                                     _lib_id(parts[l_ref]), catalog)
                sx, sy = canvas.clear_shift(bb, o, f"{PHASE1}buck", pad=2.54)
                if (sx, sy) != (0.0, 0.0):
                    lc = _snap_pt((lc[0] + sx, lc[1] + sy))
            except Exception:
                pass
        parts[l_ref] = replace(parts[l_ref], at_mm=lc, rotation_deg=90.0)
        lpin = lambda n: _snap_pt(pin_world_position(parts[l_ref], n, catalog))
        if _d2(lpin(l_sw_pin), T) > _d2(lpin(l_other_pin), T):
            parts[l_ref] = replace(parts[l_ref], rotation_deg=270.0)
        geom.part_poses[l_ref] = (lc, parts[l_ref].rotation_deg)
        inner, outer = lpin(l_sw_pin), lpin(l_other_pin)
        geom.wires.append(WireSeg(a=T, b=inner, net=sw_net))      # SW pin -> L (switch node)
        head = _snap_pt((outer[0] + o[0] * cap_gap, outer[1] + o[1] * cap_gap))
        geom.wires.append(WireSeg(a=outer, b=head, net=rail_net))   # L -> rail (+VSYS) stub
        _place_net_label_clear(geom, parts, catalog, canvas, head, o, rail_net)
        # Name the switch node on the SW->L wire so the bootstrap cap's SW pad (labelled with the
        # same short net name) binds by name — without this the wire auto-names to Net-(U3-Pad16)
        # and C4 islands off the node. Place the (short, reconcile-renamed "SW") label one step
        # OUTBOARD along the SW->L wire — at the pin it coincides with the IC's SW pin text; midway
        # in the SW-pin → inductor gap it clears both that text (inboard) and the inductor (outboard).
        sw_lbl = _snap_pt((T[0] + o[0] * 2.54, T[1] + o[1] * 2.54))
        rail_marker(geom, sw_lbl, sw_net, o)
        # SYS output stage: the output decaps belong AT the SYS pin (they decouple it), so place
        # them CLOSE to the pin and WIRE them to it — not a remote by-name band. The bus carries the
        # +VSYS marker, so the SYS pin is named via the caps (no separate outboard marker needed).
        if out_caps:
            _sys_pin_decaps(geom, parts, catalog, ic, rail_pin, out_caps, rail_net, gnd_net,
                            cap_pitch=cap_pitch)
        else:
            Trail = _snap_pt(pin_world_position(ic, rail_pin, catalog))
            orail = pin_outward_unit(ic, rail_pin, catalog)
            _rail_marker_outboard(geom, Trail, orail, rail_net)
        return head

    if not plan.get("bridge"):
        # ---- CUT-SW draw (BQ): inductor one gap outboard of the (rail) anchor pin; the SW side
        # a labelled stub; the rail's OUTPUT decaps fan in a clear band BELOW the IC. NB the
        # plan's net fields are INVERTED here: ``sw_net`` is the RAIL/output net (e.g. +VSYS),
        # ``vout_net`` is the external SW node. ----
        sw_pin, out_pin = plan["sw_pin"], plan.get("out_pin")
        rail_net = sw_net                                    # name the inverted field for clarity
        T = _snap_pt(pin_world_position(ic, sw_pin, catalog))
        o = pin_outward_unit(ic, sw_pin, catalog)
        lc = _snap_pt((T[0] + o[0] * (gap + 3.81), T[1] + o[1] * (gap + 3.81)))
        # SLICE 3b — reservation-awareness: keep the cut-SW inductor OUT of another motif's
        # Phase-1 reservation (a side edge's fan column). Step it FARTHER outboard along `o` until
        # its body clears every foreign reservation. NO-OP on the current corpus (the buck rail pin
        # is on its own edge, clear of the side fans), so byte-identical; only a future fan reaching
        # the rail pin shifts it. The rail-pin wire (T->inner) stays attached as `lc` moves out.
        if canvas is not None:
            try:
                from canvas import PHASE1
                bb = body_world_bbox(replace(parts[l_ref], at_mm=lc, rotation_deg=90.0),
                                     _lib_id(parts[l_ref]), catalog)
                sx, sy = canvas.clear_shift(bb, o, f"{PHASE1}buck", pad=2.54)
                if (sx, sy) != (0.0, 0.0):
                    lc = _snap_pt((lc[0] + sx, lc[1] + sy))
            except Exception:
                pass
        parts[l_ref] = replace(parts[l_ref], at_mm=lc, rotation_deg=90.0)
        lpin = lambda n: _snap_pt(pin_world_position(parts[l_ref], n, catalog))
        if _d2(lpin(l_sw_pin), T) > _d2(lpin(l_other_pin), T):
            parts[l_ref] = replace(parts[l_ref], rotation_deg=270.0)
        geom.part_poses[l_ref] = (lc, parts[l_ref].rotation_deg)
        inner, outer = lpin(l_sw_pin), lpin(l_other_pin)
        geom.wires.append(WireSeg(a=T, b=inner, net=rail_net))   # rail pin (SYS) -> L (+VSYS)
        head = _snap_pt((outer[0] + o[0] * cap_gap, outer[1] + o[1] * cap_gap))
        geom.wires.append(WireSeg(a=outer, b=head, net=vout_net))  # L -> external SW stub
        # SW-node label slid clear of the inductor body (Slice 2 is_free guard) — at the bare
        # head it sat inside Device:L (the u3 label_inside_body).
        _place_net_label_clear(geom, parts, catalog, canvas, head, o, vout_net)
        # Name the rail at the SYS pin so the remote-band output caps (placed below the IC, with
        # no continuous wire reaching them) bind to it BY NAME — the same outboard-marker + cap-
        # bus pattern the full-bridge stage uses for its VOUT fan.
        if out_caps:
            _rail_marker_outboard(geom, T, o, rail_net)
            _buck_cut_sw_cap_band(geom, parts, catalog, ic, out_caps, rail_net, gnd_net, canvas,
                                  cap_gap=cap_gap, cap_pitch=cap_pitch)
        if out_pin is not None:
            To = _snap_pt(pin_world_position(ic, out_pin, catalog))
            oo = pin_outward_unit(ic, out_pin, catalog)
            rail_marker(geom, To, rail_net, oo)
        return head

    # ---- FULL stage: datasheet TOP BRIDGE ----
    lid = _lib_id(ic)
    sw_pin, rail_pin, vout_pin = plan["sw_pin"], plan["rail_pin"], plan["vout_pin"]
    rail_net, fb_pin = plan["rail_net"], plan.get("fb_pin")
    Tsw = _snap_pt(pin_world_position(ic, sw_pin, catalog))
    osw = pin_outward_unit(ic, sw_pin, catalog)
    Trail = _snap_pt(pin_world_position(ic, rail_pin, catalog))
    orail = pin_outward_unit(ic, rail_pin, catalog)
    body = body_world_bbox(ic, lid, catalog)
    bridge_y = _snap(body[1] - bridge_rise)              # a clear row above the body top edge
    cx = _snap((Tsw[0] + Trail[0]) / 2.0)
    lc = (cx, bridge_y)
    parts[l_ref] = replace(parts[l_ref], at_mm=lc, rotation_deg=90.0)
    lpin = lambda n: _snap_pt(pin_world_position(parts[l_ref], n, catalog))
    # Orient so the SW-net inductor pin (by NET, not geometry) sits on the SW side in x.
    if abs(lpin(l_sw_pin)[0] - Tsw[0]) > abs(lpin(l_other_pin)[0] - Tsw[0]):
        parts[l_ref] = replace(parts[l_ref], rotation_deg=270.0)
    geom.part_poses[l_ref] = (lc, parts[l_ref].rotation_deg)
    l_sw_end, l_rail_end = lpin(l_sw_pin), lpin(l_other_pin)
    _emit_bridge_leg(geom, Tsw, osw, l_sw_end, sw_net, bridge_y)           # SW pin → L (wire)
    rail_wired = _emit_bridge_leg(geom, Trail, orail, l_rail_end, rail_net, # rail pin → L
                                  bridge_y, allow_label=True)
    # When the rail leg WIRED, the bridged output node ({rail/VOUT pin, L rail end}) carries no
    # rail glyph — _emit_bridge_leg only labels on the fall-through. The design assumed the VOUT
    # pin would pick up the rail name "via its own glyph", but on a crowded-VOUT BUCK (VOUT pin ==
    # rail pin) the output caps tie back BY NAME (a glyph on a remote band, no wire to the pin), so
    # that glyph never lands on the node and the wired {VOUT, L} node ISLANDS off the +3V0 cap band
    # (the U4 L3.2/U4.5 unbonded gap). Anchor the rail name on the inductor's rail end so the bridge
    # node unifies with the by-name caps. Gated on the crowded buck: a BOOST names its VIN rail leg
    # via the bypass caps and its VOUT on a separate pin, so it needs no extra marker (byte-id).
    if rail_wired and vout_pin == rail_pin:
        _rail_marker_outboard(geom, l_rail_end, (0.0, -1.0), rail_net)
    # Output caps fan GND-down off the VOUT pin (outward), the conventional output stack.
    # The wired bus is the clean datasheet draw (boost: VOUT is an open edge). On a buck the
    # VOUT pin shares its edge with the EN/RSEL appendages the spread already placed, so a
    # wired bus would cross them — fall back to standalone rail-labelled caps in a clear lane,
    # tying VOUT by a glyph (the rail name unifies the node without an inter-net crossing).
    Tvout = _snap_pt(pin_world_position(ic, vout_pin, catalog))
    ovout = pin_outward_unit(ic, vout_pin, catalog)
    head = _snap_pt((Tvout[0] + ovout[0] * fan_gap, Tvout[1] + ovout[1] * fan_gap))
    bus = [(Tvout, head)] + [
        (_snap_pt((head[0] + ovout[0] * (i - 1) * cap_pitch, head[1] + ovout[1] * (i - 1) * cap_pitch)),
         _snap_pt((head[0] + ovout[0] * i * cap_pitch, head[1] + ovout[1] * i * cap_pitch)))
        for i in range(1, len(out_caps))]
    # A buck's VOUT pin IS the inductor's rail pin — its edge is shared with the EN/RSEL
    # appendages, so the wired fan would overlap them; force the clear-lane path there.
    crowded_vout = (vout_pin == rail_pin)
    if out_caps and not crowded_vout and not _segs_cross_existing(geom, bus, vout_net):
        geom.wires.append(WireSeg(a=Tvout, b=head, net=vout_net))
        rail_marker(geom, head, vout_net, ovout)
        for i, cref in enumerate(out_caps):
            tap = _snap_pt((head[0] + ovout[0] * i * cap_pitch, head[1] + ovout[1] * i * cap_pitch))
            if i:
                geom.wires.append(WireSeg(a=bus[i][0], b=tap, net=vout_net))
            cap_pin_to_gnd(geom, parts, catalog, cref, tap, vout_net, gnd_net, gap=5.08)
    elif out_caps:
        # Crowded VOUT (VOUT pin == inductor rail pin, edge shared with EN/RSEL + resistors):
        # fan the output decaps in the clear band BELOW the IC and dogleg a clean wire back to
        # the VOUT pin, instead of spraying them far-right with a by-name-only tie.
        _crowded_vout_cap_band(geom, parts, catalog, ic, out_caps, Tvout, ovout,
                               vout_net, gnd_net, canvas, cap_gap=cap_gap, cap_pitch=cap_pitch)
    # FB pin sharing the VOUT net → tie by name (direct feedback, no divider).
    if fb_pin is not None:
        Tfb = _snap_pt(pin_world_position(ic, fb_pin, catalog))
        ofb = pin_outward_unit(ic, fb_pin, catalog)
        _rail_marker_outboard(geom, Tfb, ofb, vout_net)          # FB tie outboard of the pin
    return head


def lm317_adj_divider(geom: Geometry, parts: dict, catalog, r1_ref: str, r2_ref: str,
                      ic_ref: str, adj_pin: str, vo_pin: str, vout_net: str, adj_net: str,
                      gnd_net: str, *, gap=7.62):
    """LM317-style ADJ feedback divider — the real adjustable-regulator equivalent of an
    'LDO with a feedback resistor'. Vout = Vref·(1 + R2/R1): R1 from VOUT to the ADJ node,
    R2 from ADJ to GND, the ADJ pin tapping the R1/R2 junction.

    Built around the real LM317 geometry (VO → right, ADJ ↓ down): R1 and R2 stack VERTICALLY
    in a column one ``gap`` right of VO; R1's top pin reaches left to VO, the ADJ pin reaches
    right (horizontally, at its own row) to the R1/R2 junction, R2 drops to GND. R1.1=VOUT/
    R1.2=ADJ, R2.1=ADJ/R2.2=GND (query-actual-pins)."""
    VO = _snap_pt(pin_world_position(parts[ic_ref], vo_pin, catalog))    # right
    ADJ = _snap_pt(pin_world_position(parts[ic_ref], adj_pin, catalog))  # down
    cx = _snap(max(VO[0], ADJ[0]) + gap)
    Jn = (cx, ADJ[1])                                                    # R1/R2 junction = ADJ row
    geom.wires.append(WireSeg(a=ADJ, b=Jn, net=adj_net))                # ADJ → junction
    r1a, r1b = _vert_2pin(geom, parts, catalog, r1_ref, cx, _snap((VO[1] + Jn[1]) / 2),
                          pin1_top=True)                                 # R1.1=VOUT top / R1.2=ADJ bot
    geom.wires.append(WireSeg(a=VO, b=(cx, VO[1]), net=vout_net))       # VO → R1 top
    if (cx, VO[1]) != r1a:
        geom.wires.append(WireSeg(a=(cx, VO[1]), b=r1a, net=vout_net))
    if r1b != Jn:
        geom.wires.append(WireSeg(a=r1b, b=Jn, net=adj_net))
    r2a, r2b = _vert_2pin(geom, parts, catalog, r2_ref, cx, _snap(Jn[1] + 3.81),
                          pin1_top=True)                                 # R2.1=ADJ top / R2.2=GND bot
    if r2a != Jn:
        geom.wires.append(WireSeg(a=Jn, b=r2a, net=adj_net))
    geom.power_symbols.append(PowerSym(at=r2b, net=gnd_net, outward=(0.0, 1.0)))   # GND down
    return (cx, VO[1])   # the VOUT-rail corner (R1 top) — attach the rail here, no doubled wire


def rail_marker(geom: Geometry, at, net: str, outward):
    """A rail terminator at `at`: a power SYMBOL for recognised rails (GND/VCC/
    +3V3/...), else a NET LABEL for named rails (REGN/SYS/VBUS/PMID...). Avoids
    serialize's GND-symbol fallback that made every named rail look grounded."""
    from kicad_mcp.authoring.sch.power_symbols import power_symbol_for
    if power_symbol_for(net):
        geom.power_symbols.append(PowerSym(at=at, net=net, outward=outward))
    else:
        geom.labels.append(LabelGlyph(at=at, net=net))


_RAIL_EXTENT = {0: (0.0, -1.0), 90: (-1.0, 0.0), 180: (0.0, 1.0), 270: (1.0, 0.0)}
_GND_EXTENT = {0: (0.0, 1.0), 90: (1.0, 0.0), 180: (0.0, -1.0), 270: (-1.0, 0.0)}


def _glyph_rotation_along(net, d):
    """Emit rotation whose power-glyph BODY extends along direction ``d`` — UNGATED
    (unlike ``occupancy.rotation_for_outward``, which keeps lateral glyphs at rot 0).
    Used for the bridge decap's deliberately-horizontal (90°/270°) glyphs."""
    from kicad_mcp.authoring.sch_gd.occupancy import is_rail_net
    table = _RAIL_EXTENT if is_rail_net(net) else _GND_EXTENT
    return max(table, key=lambda r: d[0] * table[r][0] + d[1] * table[r][1])


def _ccw(a, b, c):
    return (c[1] - a[1]) * (b[0] - a[0]) > (b[1] - a[1]) * (c[0] - a[0])


def _segs_cross(p1, p2, p3, p4):
    """Proper segment intersection (shared endpoints don't count as a cross)."""
    if p1 in (p3, p4) or p2 in (p3, p4):
        return False
    return (_ccw(p1, p3, p4) != _ccw(p2, p3, p4)
            and _ccw(p1, p2, p3) != _ccw(p1, p2, p4))


def _pt_seg_dist2(p, a, b):
    """Squared distance from point p to segment a-b."""
    ax, ay, bx, by, px, py = *a, *b, *p
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    cx, cy = ax + t * dx, ay + t * dy
    return (cx - px) ** 2 + (cy - py) ** 2


def _pt_on_seg(p, a, b, tol=0.30):
    """True if point p lies ON the interior of segment a-b (within tol), endpoints out."""
    if p == a or p == b:
        return False
    ax, ay, bx, by, px, py = *a, *b, *p
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return False
    t = ((px - ax) * dx + (py - ay) * dy) / L2
    if t <= 0 or t >= 1:
        return False
    cx, cy = ax + t * dx, ay + t * dy
    return (cx - px) ** 2 + (cy - py) ** 2 <= tol * tol


def split_wires_at_pins(geom: Geometry, pin_points, *, tol=0.05):
    """Split any wire at a same-net part PIN sitting STRICTLY on its interior, so the pin
    becomes a wire vertex (= coincident with a wire ENDPOINT, which KiCad bonds to a pin).

    KiCad draws no junction where a wire passes straight OVER a pin midspan — its implicit
    junction only fires at a wire-END on a wire-interior, not a PIN on a wire-interior. So a
    motif that routes a bus straight through a pin islands it (the buck_out output bus running
    SYS->Cout through the inductor pin; a decap/inductor tap sitting on a rail wire). This is
    the pin analogue of the dedupe split-at-load-bearing-point fix, applied generally.

    pin_points: iterable of (xy, net). Connectivity-only — a pin already AT a wire endpoint is
    not interior, so a clean layout (every synthetic) is left byte-identical."""
    from collections import defaultdict
    by_net = defaultdict(set)
    for pt, net in pin_points:
        by_net[net].add((round(pt[0], 3), round(pt[1], 3)))
    new_wires = []
    for w in geom.wires:
        pts = by_net.get(getattr(w, "net", None))
        if not pts:
            new_wires.append(w)
            continue
        interior = sorted((p for p in pts if _on_segment_interior(p, w.a, w.b, tol)),
                          key=lambda p: (p[0] - w.a[0]) ** 2 + (p[1] - w.a[1]) ** 2)
        if not interior:
            new_wires.append(w)
            continue
        cur = w.a
        for p in interior:
            new_wires.append(WireSeg(a=cur, b=p, net=w.net))
            cur = p
        new_wires.append(WireSeg(a=cur, b=w.b, net=w.net))
    geom.wires[:] = new_wires


def _on_segment_interior(p, a, b, tol=0.05):
    """True if axis-aligned point ``p`` lies STRICTLY between ``a`` and ``b`` (collinear,
    not coincident with either endpoint)."""
    if abs(a[1] - b[1]) <= tol and abs(p[1] - a[1]) <= tol:       # horizontal
        lo, hi = sorted((a[0], b[0]))
        return lo + tol < p[0] < hi - tol
    if abs(a[0] - b[0]) <= tol and abs(p[0] - a[0]) <= tol:       # vertical
        lo, hi = sorted((a[1], b[1]))
        return lo + tol < p[1] < hi - tol
    return False


def _contains_seg(A, B, a, b, tol=0.05):
    """True if axis-aligned segment a-b is COLLINEAR with A-B and its span lies fully
    within A-B (so a-b is redundant — every point of it is already on A-B)."""
    # horizontal: same y, a/b x within [A.x, B.x]
    if (abs(A[1] - B[1]) <= tol and abs(a[1] - b[1]) <= tol and abs(a[1] - A[1]) <= tol):
        lo, hi = sorted((A[0], B[0]))
        return lo - tol <= min(a[0], b[0]) and max(a[0], b[0]) <= hi + tol
    # vertical: same x, a/b y within [A.y, B.y]
    if (abs(A[0] - B[0]) <= tol and abs(a[0] - b[0]) <= tol and abs(a[0] - A[0]) <= tol):
        lo, hi = sorted((A[1], B[1]))
        return lo - tol <= min(a[1], b[1]) and max(a[1], b[1]) <= hi + tol
    return False


def dedupe_collinear_wires(geom: Geometry, *, tol=0.05):
    """Remove same-net wire segments fully CONTAINED within another collinear segment of
    the same net — a redundant doubled wire. Two decaps on ONE power pin each wire back
    to it (the nearer cap's wire is a sub-span of the farther's); place_decoupling
    suppresses the 2nd rail glyph but not the 2nd wire.

    Connectivity-SAFE: a contained segment is dropped only when BOTH its endpoints are
    'held' — each coincides with an endpoint of the container OR of some OTHER wire-end.
    An endpoint that lies STRICTLY INTERIOR to the container and is carried by this
    segment ALONE is load-bearing: it is the only wire-end at a point where a part PIN
    connects (a suppressed same-pin decap's rail pin sits midspan on the survivor).
    Dropping it would leave that pin midspan with NO wire-end → KiCad draws no junction
    → the pin islands (the u2 C10 / bq25622 C2 netlist break, invisible to the byte-match
    golden harness, which never runs ERC). Keep such a segment so serialize's T-junction
    pass bonds its endpoint. (A MERGE of partial overlaps was tried and reverted: it
    broke connectivity on T-junction nets.)"""
    from collections import defaultdict

    def _key(pt):
        return (round(pt[0], 3), round(pt[1], 3))

    # Wire-ends per coord: a point held by >=2 wire-ends is a real node KiCad bonds; one
    # held by exactly one wire-end is that segment's alone.
    end_count: dict = defaultdict(int)
    for w in geom.wires:
        end_count[_key(w.a)] += 1
        end_count[_key(w.b)] += 1

    bynet = defaultdict(list)
    for i, w in enumerate(geom.wires):
        bynet[getattr(w, "net", None)].append(i)
    drop = set()
    splits: dict = defaultdict(set)   # jj -> {load-bearing interior points to split wj at}
    for idxs in bynet.values():
        for ii in idxs:
            if ii in drop:
                continue
            wi = geom.wires[ii]
            for jj in idxs:
                if jj == ii or jj in drop:
                    continue
                wj = geom.wires[jj]
                if _contains_seg(wj.a, wj.b, wi.a, wi.b, tol):
                    li = (wi.a[0] - wi.b[0]) ** 2 + (wi.a[1] - wi.b[1]) ** 2
                    lj = (wj.a[0] - wj.b[0]) ** 2 + (wj.a[1] - wj.b[1]) ** 2
                    if not (li < lj or (li == lj and ii < jj)):
                        continue
                    # wi is the redundant duplicate to remove. But an endpoint of wi that
                    # lies STRICTLY INTERIOR to wj and is held by wi ALONE is load-bearing:
                    # it is the sole wire-end at a midspan PIN connection (a suppressed
                    # same-pin decap's rail pin). Simply dropping wi would orphan that pin
                    # (no wire-end → no junction → island). So drop wi AND split wj there,
                    # making the point a shared vertex of two collinear wj pieces — the pin
                    # connects, with NO doubled wire.
                    wj_ends = {_key(wj.a), _key(wj.b)}
                    for e in (wi.a, wi.b):
                        if _key(e) not in wj_ends and end_count[_key(e)] < 2:
                            splits[jj].add(_key(e))
                    drop.add(ii)
                    break
    if drop or splits:
        new_wires = []
        for k, w in enumerate(geom.wires):
            if k in drop:
                continue
            pts = splits.get(k)
            if not pts:
                new_wires.append(w)
                continue
            # Split w at each interior split point, in order along the segment.
            a, b = w.a, w.b
            interior = [p for p in pts if _on_segment_interior(p, a, b, tol)]
            interior.sort(key=lambda p: (p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2)
            cur = a
            for p in interior:
                new_wires.append(WireSeg(a=cur, b=p, net=w.net))
                cur = p
            new_wires.append(WireSeg(a=cur, b=b, net=w.net))
        geom.wires[:] = new_wires


def destack_pwr_flags(geom: Geometry, parts: dict, catalog, *, glyph_mm=1.4):
    """De-stack each power net's PWR_FLAG off its first power symbol.

    The serializer emits ONE PWR_FLAG per power net, on the FIRST `PowerSym` of that
    net, COINCIDENT with the glyph unless that ps carries a `flag_at`/`flag_stub` — and
    a coincident flag is a full-glyph `same_net_power_symbol_overlap`. The production
    pipeline sets `flag_at` via `glue._place_flags` against its live occupancy; the
    greenfield path doesn't run that, so do it here with a standalone mini-occupancy.

    CONSERVATIVE by design: offset the flag laterally (perpendicular to the glyph's
    outward) only to a position whose GLYPH and whose STUB clear EVERYTHING — part
    bodies, every part pin tip (a flag glyph/stub on a foreign pin is a lethal
    wire_through_foreign_pin), other power glyphs, routed wires (cross OR a label/pin
    sitting on the new stub = lethal label_anchor_on_foreign_wire), and label anchors.
    When nothing clears, leave `flag_at` None so the serializer falls back to the
    coincident emit — never worse than today. Mirrors the serializer's first-per-net
    selection exactly."""
    body_boxes = []
    pin_tips = []
    for p in parts.values():
        lid = _lib_id(p)
        try:
            body_boxes.append(body_world_bbox(p, lid, catalog))
        except Exception:
            pass
        try:
            for pad in catalog.pin_numbers(lid):
                pin_tips.append(_snap_pt(pin_world_position(p, pad, catalog)))
        except Exception:
            pass
    # Faithful power-glyph bboxes (the model the SCORER uses) — point proximity
    # under-models the glyph BODIES, which is why a 2.5 mm "clear" spot still overlapped
    # in i2c. One box per existing power symbol, keyed by its index.
    from kicad_mcp.authoring.sch_gd.occupancy import (
        power_symbol_bbox, rotation_for_outward)
    glyph_boxes = []
    for ps in geom.power_symbols:
        a = _snap_pt(ps.sym_at if ps.sym_at is not None else ps.at)
        rot = int(getattr(ps, "rotation", 0) or rotation_for_outward(ps.net, ps.outward))
        glyph_boxes.append(power_symbol_bbox(ps.net, a, rotation=rot))
    wires = [(_snap_pt(w.a), _snap_pt(w.b)) for w in geom.wires]
    label_pts = [_snap_pt(lb.at) for lb in geom.labels]
    placed_flag_boxes = []   # bboxes of flags already de-stacked, so flag #2 avoids #1
    FLAG_HALF = 1.6          # PWR_FLAG diamond half-extent for the clearance test
    soft_mm = 2.54           # margin from labels (point) + a grid pad on the bbox tests
    wire_clr2 = 1.0 ** 2     # flag glyph must stand ≥1 mm off any wire (else a graze)

    def _boxes_overlap(box, fa):
        x0, y0, x1, y1 = box
        return (x0 - FLAG_HALF <= fa[0] <= x1 + FLAG_HALF
                and y0 - FLAG_HALF <= fa[1] <= y1 + FLAG_HALF)

    def glyph_clear(pt, own):
        for x0, y0, x1, y1 in body_boxes:
            if x0 - glyph_mm <= pt[0] <= x1 + glyph_mm and y0 - glyph_mm <= pt[1] <= y1 + glyph_mm:
                return False
        for q in pin_tips:                    # a flag glyph on a foreign pin = lethal
            if abs(q[0] - pt[0]) < glyph_mm and abs(q[1] - pt[1]) < glyph_mm:
                return False
        for j, box in enumerate(glyph_boxes):  # other power glyphs: FAITHFUL bbox test
            if j != own and _boxes_overlap(box, pt):
                return False
        for box in placed_flag_boxes:
            if _boxes_overlap(box, pt):
                return False
        for q in label_pts:
            if abs(q[0] - pt[0]) < soft_mm and abs(q[1] - pt[1]) < soft_mm:
                return False
        for a, b in wires:                    # flag glyph grazing a wire body
            if _pt_seg_dist2(pt, a, b) < wire_clr2:
                return False
        return True

    def _seg_hits_box(a, b, box):             # axis-aligned stub vs AABB (swept-box test)
        x0, y0, x1, y1 = box
        sx0, sx1 = sorted((a[0], b[0]))
        sy0, sy1 = sorted((a[1], b[1]))
        return not (sx1 < x0 or sx0 > x1 or sy1 < y0 or sy0 > y1)

    def stub_clear(sym, fa, own):
        for a, b in wires:
            if _segs_cross(sym, fa, a, b):
                return False
        for j, box in enumerate(glyph_boxes):  # stub through a power glyph body
            if j != own and _seg_hits_box(sym, fa, box):
                return False
        for q in pin_tips:                    # a foreign pin ON the new stub = lethal
            if _pt_on_seg(q, sym, fa):
                return False
        for q in label_pts:                   # a label ON the new stub = lethal-ish
            if _pt_on_seg(q, sym, fa, tol=1.0):
                return False
        return True

    seen = set()
    for i, ps in enumerate(geom.power_symbols):
        if ps.net in seen:
            continue
        seen.add(ps.net)
        # A HORIZONTAL glyph (rot 90/270, e.g. the bridge decap) anchors at the MIDDLE
        # of its body, so the perpendicular de-stack stub runs back THROUGH the glyph
        # (a wire_through_own_power_body HARD). A vertical glyph anchors at its END, so
        # the stub leaves cleanly. Only de-stack vertical glyphs; leave a horizontal
        # one's flag coincident (a cosmetic same_net overlap — cheaper than the pierce).
        if int(getattr(ps, "rotation", 0) or 0) in (90, 270):
            continue
        sym = _snap_pt(ps.sym_at if ps.sym_at is not None else ps.at)
        ox, oy = ps.outward
        tx, ty = -oy, ox                       # axis-aligned perpendicular to outward
        done = False
        for mag in (5.08, 7.62, 10.16):
            for sgn in (1.0, -1.0):
                fa = _snap_pt((sym[0] + tx * mag * sgn, sym[1] + ty * mag * sgn))
                if glyph_clear(fa, i) and stub_clear(sym, fa, i):
                    ps.flag_at = fa
                    ps.flag_stub = [sym, fa]
                    placed_flag_boxes.append((fa[0] - FLAG_HALF, fa[1] - FLAG_HALF,
                                              fa[0] + FLAG_HALF, fa[1] + FLAG_HALF))
                    done = True
                    break
            if done:
                break


def decap_vertical(geom: Geometry, parts: dict, catalog, cap_ref: str, ic_ref: str,
                   ic_pin: str, rail_net: str, gnd_net: str, *, gap=2.54, tan_shift=0.0,
                   rail_marker_on=True):
    """Conventional decoupling cap drawn VERTICALLY (rail up / GND down) beside a
    SIDE pin, connected to the IC pin by an L-wire. Grid-native, query-actual-pins.
    Rail terminator is a power symbol (recognised) or a net label (named rail)."""
    ic = parts[ic_ref]
    T = _snap_pt(pin_world_position(ic, ic_pin, catalog))
    o = pin_outward_unit(ic, ic_pin, catalog)
    t = _perp(o)  # spread axis along the edge — consistent with the allocator
    p1_target = _snap_pt((T[0] + o[0] * gap + t[0] * tan_shift,
                          T[1] + o[1] * gap + t[1] * tan_shift))
    center = _snap_pt((p1_target[0], p1_target[1] + 3.81))  # rot0: pin1 = top
    parts[cap_ref] = replace(parts[cap_ref], at_mm=center, rotation_deg=0.0)
    p1 = _snap_pt(pin_world_position(parts[cap_ref], "1", catalog))
    p2 = _snap_pt(pin_world_position(parts[cap_ref], "2", catalog))
    if p1[1] > p2[1]:  # ensure pin1 (rail) is the TOP one
        parts[cap_ref] = replace(parts[cap_ref], rotation_deg=180.0)
        p1 = _snap_pt(pin_world_position(parts[cap_ref], "1", catalog))
        p2 = _snap_pt(pin_world_position(parts[cap_ref], "2", catalog))
    geom.part_poses[cap_ref] = (center, parts[cap_ref].rotation_deg)
    # L-wire IC pin -> cap rail pin (p1): out along o to the cap column, then to p1
    knee = _snap_pt((p1[0], T[1]))
    geom.wires.append(WireSeg(a=T, b=knee, net=rail_net))
    if (knee[0], knee[1]) != (p1[0], p1[1]):
        geom.wires.append(WireSeg(a=knee, b=p1, net=rail_net))
    if rail_marker_on:
        rail_marker(geom, p1, rail_net, (0.0, -1.0))       # rail up
    geom.power_symbols.append(PowerSym(at=p2, net=gnd_net, outward=(0.0, 1.0)))  # GND down


def bootstrap_cap(geom: Geometry, parts: dict, catalog, cap_ref: str, ic_ref: str,
                  ic_pin: str, btst_net: str, sw_net: str, btst_pad: str, sw_pad: str,
                  *, gap=2.54, tan_shift=0.0, sw_ic_pin=None, canvas=None):
    """Bootstrap (BTST/BOOT) cap: a Device:C from the IC's BTST pin to the switch node. Drawn
    VERTICALLY off the BTST pin — the BTST-side pad is L-wired to the pin (realising the private
    BTST net), the SW-side pad is terminated with a NET LABEL of the switch net (binds by name
    to the inductor/SW stub the buck draw already labels, so no coordination with L1's placement).

    Pad-aware: a cap is symmetric but the emitted netlist is (ref,pin)-keyed, so the SPEC's pad
    assignment (which cap pad sits on BTST vs SW) is honoured — ``btst_pad``/``sw_pad`` — not
    assumed pin1=BTST."""
    ic = parts[ic_ref]
    T = _snap_pt(pin_world_position(ic, ic_pin, catalog))
    o = pin_outward_unit(ic, ic_pin, catalog)
    t = _perp(o)
    # The BTST pad sits one gap OUT from the pin (on its row, so the L-wire knee coincides with
    # it = one clean segment). The cap's body + SW pad fan ALONG the edge AWAY from the bulk of
    # the same-edge pins, so they clear the adjacent pin stack (a BTST pin at the top of a side
    # run: fanning DOWN crashes into REGN/PG/ILIM; UP is open). The SW pad gets a net label of
    # the switch net (binds by name to the inductor SW stub the buck draw labels).
    btst_target = _snap_pt((T[0] + o[0] * gap + t[0] * tan_shift,
                            T[1] + o[1] * gap + t[1] * tan_shift))
    side = [pp for pp in catalog.pin_numbers(_lib_id(ic))
            if pin_outward_unit(ic, pp, catalog) == o and pp != ic_pin]
    proj = lambda P: P[0] * t[0] + P[1] * t[1]
    me = proj(T)
    others = [proj(_snap_pt(pin_world_position(ic, pp, catalog))) for pp in side]
    away = t if (not others or me >= sum(others) / len(others)) else (-t[0], -t[1])
    rot = CARD_TO_ROT[away]
    center = _snap_pt((btst_target[0] + away[0] * 3.81, btst_target[1] + away[1] * 3.81))
    # SLICE 3b — reservation-awareness: if the cap's default body box overlaps ANOTHER motif's
    # Phase-1 reservation (the saturated-edge fan column, the buck band), fan it FARTHER along
    # `away` (its own open axis) until clear. NO-OP on the current corpus (the bootstrap zone is
    # reserved where the cap already goes), so the build stays byte-identical; a future packed
    # edge whose fan reaches the BTST pin gets a clean shift instead of an overlap.
    if canvas is not None:
        try:
            from canvas import PHASE1
            bb = body_world_bbox(replace(parts[cap_ref], at_mm=center, rotation_deg=rot),
                                 _lib_id(parts[cap_ref]), catalog)
            sx, sy = canvas.clear_shift(bb, away, f"{PHASE1}bootstrap:{cap_ref}", pad=2.54)
            if (sx, sy) != (0.0, 0.0):
                btst_target = _snap_pt((btst_target[0] + sx, btst_target[1] + sy))
                center = _snap_pt((center[0] + sx, center[1] + sy))
        except Exception:
            pass
    parts[cap_ref] = replace(parts[cap_ref], at_mm=center, rotation_deg=rot)
    p_btst = _snap_pt(pin_world_position(parts[cap_ref], btst_pad, catalog))
    p_sw = _snap_pt(pin_world_position(parts[cap_ref], sw_pad, catalog))
    if _d2(p_btst, btst_target) > _d2(p_sw, btst_target):   # BTST pad must be NEAREST the pin row
        rot = (rot + 180) % 360
        parts[cap_ref] = replace(parts[cap_ref], at_mm=center, rotation_deg=rot)
        p_btst = _snap_pt(pin_world_position(parts[cap_ref], btst_pad, catalog))
        p_sw = _snap_pt(pin_world_position(parts[cap_ref], sw_pad, catalog))
    geom.part_poses[cap_ref] = (center, rot)
    # L-wire: IC BTST pin -> cap BTST pad (out along o to the cap column, then to the pad)
    knee = _snap_pt((p_btst[0], T[1]) if abs(o[0]) >= abs(o[1]) else (T[0], p_btst[1]))
    geom.wires.append(WireSeg(a=T, b=knee, net=btst_net))
    if (knee[0], knee[1]) != (p_btst[0], p_btst[1]):
        geom.wires.append(WireSeg(a=knee, b=p_btst, net=btst_net))
    if sw_ic_pin is not None:
        # LOOP-BACK TRACE: the switch node is drawn at the IC's SW pin (the sw_stub buck), so close
        # the bootstrap loop with a REAL wire from the cap's SW pad to that pin instead of a by-name
        # label — the buck's BTST cap low side IS the switch node. Route orthogonally over the top of
        # the IC (up from the cap's SW pad to a bus row above the body, across, then down to the SW
        # pin) so the loop reads as the explicit converter topology (user: "the SW trace loops back
        # to the BTST cap"). The pin already carries the inductor + SW label, so this T-joins it.
        Tsw = _snap_pt(pin_world_position(ic, str(sw_ic_pin), catalog))
        osw = pin_outward_unit(ic, str(sw_ic_pin), catalog)
        body = body_world_bbox(ic, _lib_id(ic), catalog)
        bus_y = _snap(min(body[1], p_sw[1], center[1]) - 5.08)     # a clear row above the IC + cap
        # Descend just OUTBOARD of the SW pin endpoint (along its outward axis) so the drop clears
        # the pins stacked above it (PMID/VBUS) — landing AT the pin pierces them — then T-join the
        # existing SW stub wire there. It still crosses those pins' exit wires (a harmless crossover,
        # no junction), which is the accepted cost of the explicit loop.
        join = _snap_pt((Tsw[0] + osw[0] * 2.54, Tsw[1] + osw[1] * 2.54))
        up = _snap_pt((p_sw[0], bus_y))
        over = _snap_pt((join[0], bus_y))
        geom.wires.append(WireSeg(a=p_sw, b=up, net=sw_net))       # cap SW pad -> bus row
        geom.wires.append(WireSeg(a=up, b=over, net=sw_net))       # across the top
        geom.wires.append(WireSeg(a=over, b=join, net=sw_net))     # down, outboard of the pin column
        geom.wires.append(WireSeg(a=join, b=Tsw, net=sw_net))      # in to the SW pin (T-join the stub)
    else:
        # SW-side pad: a short stub farther along `away` + a net label of the switch net.
        sw_end = _snap_pt((p_sw[0] + away[0] * 2.54, p_sw[1] + away[1] * 2.54))
        geom.wires.append(WireSeg(a=p_sw, b=sw_end, net=sw_net))
        rot_l, just_l = _io_label_orient(away)
        geom.labels.append(LabelGlyph(at=sw_end, net=sw_net, rotation=rot_l, justify=just_l))


def pullup_vertical(geom: Geometry, parts: dict, catalog, r_ref: str, ic_ref: str,
                    io_pin: str, rail_net: str, io_net: str, *, gap=2.54, tan_shift=0.0,
                    rail_down=False, rail_r_pin="1"):
    """Conventional pull-up: R drawn VERTICALLY (rail up / signal down) beside a
    side pin. R signal pin -> IC pin (L-wire); R rail pin -> rail marker; the IC
    signal pin also gets an IO net label.

    rail_down: place the R BELOW the signal point (rail DOWN, signal up) instead of
    above. For a pull-up on a pin near the BOTTOM package END, the default rail-up
    orientation rises the R body back UP into the pin field; rail_down fans it into
    the open space past the last pin (mirrors how a near-top pull clears above).

    rail_r_pin: WHICH of the R's two pads the spec puts on the rail/GND ("1" by
    convention). A resistor is symmetric, but the emitted netlist is keyed by
    (ref,pin) — so when the spec wires pin2 to the rail and pin1 to the IO (u4 R12:
    RSEL on pad1, GND on pad2), wiring pad1->rail by convention SWAPS the netlist
    pins (physically correct, but != spec). Honour the spec assignment instead.
    Default "1" reproduces the convention byte-for-byte."""
    ic = parts[ic_ref]
    T = _snap_pt(pin_world_position(ic, io_pin, catalog))
    o = pin_outward_unit(ic, io_pin, catalog)
    t = _perp(o)
    rail_num = str(rail_r_pin)
    sig_num = "2" if rail_num == "1" else "1"
    sig_target = _snap_pt((T[0] + o[0] * gap + t[0] * tan_shift,
                           T[1] + o[1] * gap + t[1] * tan_shift))
    if rail_down:
        center = _snap_pt((sig_target[0], sig_target[1] + 3.81))   # R BELOW the signal point
        parts[r_ref] = replace(parts[r_ref], at_mm=center, rotation_deg=0.0)
        p_rail = _snap_pt(pin_world_position(parts[r_ref], rail_num, catalog))
        p_sig = _snap_pt(pin_world_position(parts[r_ref], sig_num, catalog))
        if p_sig[1] > p_rail[1]:                        # ensure the SIGNAL pin is the TOP one
            parts[r_ref] = replace(parts[r_ref], rotation_deg=180.0)
            p_rail = _snap_pt(pin_world_position(parts[r_ref], rail_num, catalog))
            p_sig = _snap_pt(pin_world_position(parts[r_ref], sig_num, catalog))
        sig_pin, rail_pin = p_sig, p_rail
        geom.part_poses[r_ref] = (center, parts[r_ref].rotation_deg)
        knee = _snap_pt((sig_pin[0], T[1]))            # out to the R column, then down to sig
        geom.wires.append(WireSeg(a=T, b=knee, net=io_net))
        if (knee[0], knee[1]) != (sig_pin[0], sig_pin[1]):
            geom.wires.append(WireSeg(a=knee, b=sig_pin, net=io_net))
        # GND glyph on a short stub one grid BELOW the R's rail pin: the R's horizontal value
        # field ("50K") sits at the body centre and, with the glyph at the pin, the two graze
        # (a HARD power_symbol-over-value). The stub drops the glyph clear of the value text.
        gnd_at = _snap_pt((rail_pin[0], rail_pin[1] + 2.54))
        geom.wires.append(WireSeg(a=rail_pin, b=gnd_at, net=rail_net))
        rail_marker(geom, gnd_at, rail_net, (0.0, 1.0))            # rail DOWN
        _io_label_far_end(geom, parts, catalog, r_ref, ic_ref, io_pin, io_net, sig_pin)
        return
    center = _snap_pt((sig_target[0], sig_target[1] - 3.81))  # signal pin = bottom
    parts[r_ref] = replace(parts[r_ref], at_mm=center, rotation_deg=0.0)
    p1 = _snap_pt(pin_world_position(parts[r_ref], rail_num, catalog))  # rail (top)
    p2 = _snap_pt(pin_world_position(parts[r_ref], sig_num, catalog))   # signal (bottom)
    if p2[1] < p1[1]:  # ensure signal pin (p2) is the BOTTOM one
        parts[r_ref] = replace(parts[r_ref], rotation_deg=180.0)
        p1 = _snap_pt(pin_world_position(parts[r_ref], rail_num, catalog))
        p2 = _snap_pt(pin_world_position(parts[r_ref], sig_num, catalog))
    geom.part_poses[r_ref] = (center, parts[r_ref].rotation_deg)
    # IC pin → signal pin (p2 = the BOTTOM pin). When the R is shifted so p2 sits BELOW
    # the IC pin (the auto-shift's down case, e.g. BOOT0), a centreline vertical leg from
    # the IC-pin height down to p2 PIERCES the R body (the body is above p2). Route the
    # vertical leg in a column INBOARD of the R (between the IC pin tip and the R column)
    # and approach p2's tip from the side — the tip sits below the body, so this clears
    # it. When p2 is at/above the IC pin (no/up shift) the plain L-jog already runs below
    # the body, so keep it (byte-stable for the up-shift + the i2c bank).
    leg_end = vdrop = None
    if p2[1] > T[1] + 1e-6:                       # signal pin below the IC pin → go around
        drop_x = _snap(T[0] + o[0] * 1.27)        # one grid inboard of the IC pin tip
        geom.wires.append(WireSeg(a=T, b=(drop_x, T[1]), net=io_net))
        geom.wires.append(WireSeg(a=(drop_x, T[1]), b=(drop_x, p2[1]), net=io_net))
        geom.wires.append(WireSeg(a=(drop_x, p2[1]), b=p2, net=io_net))
        vdrop = (drop_x, T[1], p2[1])             # label rides the vertical drop leg (1-grid leg)
    else:
        knee = _snap_pt((p2[0], T[1]))
        geom.wires.append(WireSeg(a=T, b=knee, net=io_net))
        if (knee[0], knee[1]) != (p2[0], p2[1]):
            geom.wires.append(WireSeg(a=knee, b=p2, net=io_net))
        leg_end = knee
    rail_marker(geom, p1, rail_net, (0.0, -1.0))   # rail up
    # IO label at the FAR END of the R column (E-A2): an at-pin label sits on the chip's
    # own pin-name band (label_over_pin_text). Drop it onto the IC-pin signal leg, clamped to
    # that leg so it always rides on-net copper (horizontal leg for the L-jog; the vertical drop
    # leg for the around-body case, whose horizontal run is too short to clear the pin name).
    _io_label_far_end(geom, parts, catalog, r_ref, ic_ref, io_pin, io_net,
                      leg_end or p2, vdrop=vdrop)


def _unit(dx, dy):
    import math
    n = math.hypot(dx, dy) or 1.0
    ux, uy = dx / n, dy / n
    if abs(ux) >= abs(uy):
        return (1.0 if ux > 0 else -1.0, 0.0)
    return (0.0, 1.0 if uy > 0 else -1.0)


def decouple_bridge(geom: Geometry, parts: dict, catalog, cap_ref: str,
                    ic_ref: str, vcc_pin: str, gnd_pin: str,
                    vcc_net: str, gnd_net: str, *, depth=6.35,
                    cap_pos_pin="1", cap_gnd_pin="2"):
    """Canonical decoupling motif (matches the hand-ref): cap oriented
    TANGENTIALLY to bridge the IC's adjacent VCC/GND pin pair.

    cap.pos pin -> short wire -> IC vcc pin; cap.gnd pin -> short wire -> IC gnd
    pin; VCC/GND glyphs radial-outboard off the cap pins (in the clear). The cap
    axis runs ALONG the chip edge, so neither pin is sandwiched and no tie has to
    cross a neighbour.
    """
    ic = parts[ic_ref]
    Tv = pin_world_position(ic, vcc_pin, catalog)
    Tg = pin_world_position(ic, gnd_pin, catalog)
    o = pin_outward_unit(ic, vcc_pin, catalog)
    tdir = _unit(Tg[0] - Tv[0], Tg[1] - Tv[1])  # cap axis: vcc->gnd along edge
    rot = CARD_TO_ROT[tdir]
    mid = ((Tv[0] + Tg[0]) / 2, (Tv[1] + Tg[1]) / 2)
    center = (mid[0] + o[0] * depth, mid[1] + o[1] * depth)
    parts[cap_ref] = replace(parts[cap_ref], at_mm=center, rotation_deg=rot)
    cap = parts[cap_ref]
    geom.part_poses[cap_ref] = (center, rot)
    pv = pin_world_position(cap, cap_pos_pin, catalog)
    pg = pin_world_position(cap, cap_gnd_pin, catalog)
    # L-jog wires cap pin -> chip pin (radial in, then tangential to the pin)
    for cap_pt, chip_pt, net in ((pv, Tv, vcc_net), (pg, Tg, gnd_net)):
        knee = (chip_pt[0] + o[0] * depth, chip_pt[1] + o[1] * depth)
        geom.wires.append(WireSeg(a=chip_pt, b=knee, net=net))
        if (knee[0], knee[1]) != (cap_pt[0], cap_pt[1]):
            geom.wires.append(WireSeg(a=knee, b=cap_pt, net=net))
    # power glyphs radial-outboard off the cap pins
    for cap_pt, net in ((pv, vcc_net), (pg, gnd_net)):
        sym = (cap_pt[0] + o[0] * GLYPH_STUB, cap_pt[1] + o[1] * GLYPH_STUB)
        geom.power_symbols.append(PowerSym(
            at=cap_pt, net=net, outward=o, sym_at=sym, stub=[cap_pt, sym]))


def ic_power_glyphs(geom: Geometry, parts: dict, catalog, ic_ref: str,
                    pin_nets: dict) -> None:
    """Stub a power symbol off each named IC power pin, outboard.

    The glyph is DRAWN along its pin's outward axis (``rotation`` set to match),
    not at the default rot 0 — exactly as ``gnd_pin_glyph`` does. On a SIDE pin
    (outward horizontal) the rot-0 GND triangle points DOWN and its body hangs into
    the pin row, so a horizontal block leg running past it pierces the triangle
    (``wire_through_own_power_body``). Orienting the body outward lifts it clear of
    the leg lane; a bottom-edge pin (outward +Y) still maps to rot 0, unchanged."""
    ic = parts[ic_ref]
    for pin, net in pin_nets.items():
        T = pin_world_position(ic, pin, catalog)
        o = pin_outward_unit(ic, pin, catalog)
        sym = (T[0] + o[0] * GLYPH_STUB, T[1] + o[1] * GLYPH_STUB)
        geom.power_symbols.append(PowerSym(
            at=T, net=net, outward=o, sym_at=sym, stub=[T, sym],
            rotation=_glyph_rotation_along(net, o)))


def pullup(geom: Geometry, parts: dict, catalog, r_ref: str, ic_ref: str,
           ic_pin: str, vcc_net: str, io_net: str,
           *, r_io_pin="2", r_vcc_pin="1") -> None:
    """R pulling IC signal pin up to VCC: R outboard of the pin, VCC glyph
    beyond it, IO label exits off the IC pin sideways."""
    ic = parts[ic_ref]
    T = pin_world_position(ic, ic_pin, catalog)
    o = pin_outward_unit(ic, ic_pin, catalog)
    rot = CARD_TO_ROT[o]
    r = parts[r_ref]
    rl = _lib_id(r)
    io_world = (T[0] + o[0] * STUB, T[1] + o[1] * STUB)
    lx, ly = catalog.pin_local(rl, r_io_pin)
    off = _rot(lx, -ly, rot)
    center = (io_world[0] - off[0], io_world[1] - off[1])
    parts[r_ref] = replace(r, at_mm=center, rotation_deg=rot)
    r = parts[r_ref]
    geom.part_poses[r_ref] = (center, rot)
    vcc_world = pin_world_position(r, r_vcc_pin, catalog)
    geom.wires.append(WireSeg(a=T, b=io_world, net=io_net))
    vcc_sym = (vcc_world[0] + o[0] * GLYPH_STUB, vcc_world[1] + o[1] * GLYPH_STUB)
    geom.power_symbols.append(PowerSym(
        at=vcc_world, net=vcc_net, outward=o, sym_at=vcc_sym,
        stub=[vcc_world, vcc_sym]))
    # IO label sideways off the IC pin
    t = _perp(o)
    geom.labels.append(LabelGlyph(at=T, net=io_net))


def build_four_sided(spec):
    """Constructive build of the four_sided_chip fixture from its spec."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}
    geom = Geometry(sheet="/")
    # IC pose stays at its spec center.
    geom.part_poses["U1"] = (tuple(parts["U1"].at_mm), parts["U1"].rotation_deg)

    # 4 decouplers, one per side (intent from spec `decouples`).
    caps = {"C1": "3", "C2": "6", "C3": "10", "C4": "15"}
    for cref, icpin in caps.items():
        decouple_pin(geom, parts, catalog, cref, "U1", icpin, "VCC", "GND")

    # IC's own GND pins get GND glyphs (VCC pins already tied via cap sites).
    ic_power_glyphs(geom, parts, catalog, "U1",
                    {"2": "GND", "7": "GND", "11": "GND", "14": "GND"})

    # 2 GPIO pullups on the bottom IO pins.
    pullup(geom, parts, catalog, "R1", "U1", "1", "VCC", "IO1")
    pullup(geom, parts, catalog, "R2", "U1", "4", "VCC", "IO2")

    return geom, parts, catalog
