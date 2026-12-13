"""Perimeter placement layer — arranges motif instances around an IC so crowded
sides don't collide, automatically (no manual per-fixture shifts).

The primitive motifs (motifs.py) place ONE appendage given a tangential shift.
This layer groups appendages by IC side, runs a 1D non-overlap allocation along
each side's tangent axis (centred on the pins they serve), and calls the motif
with the computed shift. Grid-native throughout; the electrical/geometric gates
(harness.py) still judge the result.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

from kicad_mcp.authoring.sch.geometry import (
    pin_world_position, pin_outward_unit, body_world_bbox)
from kicad_mcp.authoring.sch_gd._util import _lib_id

from motifs import (decouple_grid, decouple_bridge_grid, pull_resistor_grid,
                    decap_vertical, pullup_vertical, gnd_pin_glyph, fb_divider,
                    rail_marker, twin_pullup, CARD_TO_ROT,
                    _perp, _snap, _snap_pt, _d2)

# GND-net names (mirrors auto._GND_NAMES; duplicated to avoid a circular import —
# auto.py imports this module). A pull whose rail net is one of these is a pull-DOWN
# and must be drawn rail-DOWN (R hangs toward its GND glyph below the pin), not
# rail-up like a VCC pull-up.
_GND_NAMES = {"GND", "GNDA", "AGND", "DGND", "VSS", "VSSA", "PGND"}


def _is_gnd_net(net):
    return net is not None and net.upper() in _GND_NAMES


# Tangential shift for a vertical pull-up on a single-row connector: just enough
# to clear the nearest decap's rail glyph (a vertical R rises ~7.6 mm and lands its
# rail glyph alongside an adjacent decap's). Swept 3.81-6.35 mm all clean on
# mcu_quad_decoupling; 7.62 overshoots a near-package-end pin past the body edge
# (its signal leg then merges with the rail). 5.08 = mid-window default.
_VPULL_SHIFT_MM = 5.08


# --- DERIVED tangential footprint --------------------------------------------
# Replaces the old hand-eyeballed _WIDTH_{RADIAL,VERTICAL} tables. The glyph
# extent is MEASURED from (body + pin) per-rotation — proven faithful at all four
# rotations for R/C/LED/Crystal/Conn/IC by the 2026-06-19 bbox audit (open
# renders/bbox-audit-2026-06-18/mont_*.png). Only the text uses the product's
# calibrated CHAR_WIDTH_RATIO model; nothing here is tuned against a detector.
FONT_MM = 1.27          # KiCad default field-text size
CLEAR_MM = 1.27         # one-grid neighbour clearance (centre-to-centre extra)
GND_GLYPH_MM = 2.54     # a bare power-symbol glyph (no part to measure)
# Char-width ratio for the value-text allowance. Production CHAR_WIDTH_RATIO=0.85
# is the stroke-font *mean*, but the text-bbox audit (2026-06-19) showed it
# UNDER-covers wide value strings (e.g. "BQ25622"'s last glyph pokes out;
# sandbox-measured true ratios run 0.85-0.97). We over-allocate spacing here at
# 1.0 — a conservative keepout can only widen pitch, never miss a collision.
TEXT_RATIO = 1.0


def motif_footprint(part, lib_id, catalog, rot, tangent, *, value=""):
    """Tangential FOOTPRINT (mm, no clearance) one motif instance occupies along
    an IC edge whose tangent is the cardinal unit `tangent`.

    A decoupling/pull-up motif draws the PART plus attached power glyphs + rail
    markers that roughly fill the part's bounding square (e.g. the cap one way,
    its GND glyph + rail marker the other), so the footprint in EITHER axis is
    ~the part's longest glyph dimension. We therefore take the larger of the
    (body+pin) extents on the two axes, then fold in the value-text extent that
    projects onto the tangent (horizontal fields → text width lands on a
    horizontal tangent; on a vertical tangent only the line height does).

    Glyph extents are measured (no constants); see the bbox audit. Callers add
    their own clearance (``_pack`` via its ``gap``; ``place_decoupling`` via
    ``CLEAR_MM`` into ``min_spacing``)."""
    pp = replace(part, at_mm=(0.0, 0.0), rotation_deg=rot)
    x0, y0, x1, y1 = body_world_bbox(pp, lib_id, catalog)
    xs, ys = [x0, x1], [y0, y1]
    for pad in catalog.pin_numbers(lib_id):
        px, py = pin_world_position(pp, pad, catalog)
        xs.append(px); ys.append(py)
    glyph = max(max(xs) - min(xs), max(ys) - min(ys))  # part + attached glyphs
    txt = 0.0
    if value:
        long = len(value) * FONT_MM * TEXT_RATIO
        # horizontal fields: text width runs along world-x, so it only widens a
        # (near-)horizontal tangent; a vertical tangent sees just the line height.
        txt = long if abs(tangent[0]) > abs(tangent[1]) else FONT_MM
    return max(glyph, txt)


def _appendage_footprint(a, ic, catalog, *, vertical):
    """Footprint for one place_perimeter appendage dict (handles the part-less
    gnd glyph)."""
    if a["kind"] == "gnd":
        return GND_GLYPH_MM
    part = a["_part"]
    lid = _lib_id(part)
    o = pin_outward_unit(ic, a["pin"], catalog)
    rot = 0.0 if vertical else CARD_TO_ROT[o]
    return motif_footprint(part, lid, catalog, rot, _perp(o), value=part.value)


def _pack(ideals, widths, gap=1.27):
    """1D interval packing: place each [center±width/2] non-overlapping (>= gap
    apart), in tangential order, then re-centre on the ideal centre."""
    order = sorted(range(len(ideals)), key=lambda i: ideals[i])
    pos = {}
    prev_right = None
    for i in order:
        left = ideals[i] - widths[i] / 2
        if prev_right is not None and left < prev_right + gap:
            left = prev_right + gap
        pos[i] = left + widths[i] / 2
        prev_right = left + widths[i]
    offset = (sum(ideals) / len(ideals)) - (sum(pos.values()) / len(pos))
    return [pos[i] + offset for i in range(len(ideals))]


def place_bridge_decoupling(geom, parts, catalog, ic_ref, cap_specs, gnd_pins, *,
                            gnd_net="GND", depth=7.62, depth_step=None):
    """Connector / single-row decoupling — each cap BRIDGES its power pin and the
    nearest IC GND pin (``decouple_bridge_grid``) instead of standing radially off
    one pin.

    Why this and not ``place_decoupling`` for a 1xN connector/header: on a single-row
    part the power and GND pins interleave 2.54 mm apart, and the radial motif jams a
    VDD up-glyph at every cap plus a GND glyph at every IC GND pin — the glyphs pile
    onto the pin-number column and each GND glyph pierces the adjacent power decap's
    wire. Bridging instead lays the rail power-symbols COLLINEAR with the cap, out past
    the dense column, and ties each IC GND pin THROUGH a cap's GND node — so no per-pin
    glyph clutters the column. This is the layout the hand-wired connector golds use
    (mcu_quad_decoupling). bq's 4-sided QFN keeps ``place_decoupling`` (it has corner
    room and its power pins aren't interleaved with GND).

    cap_specs: list of (cap_ref, power_pin, power_net); power_pin=None for a bulk cap
    with no IC pin (parked on the first listed power pin). gnd_pins: the IC's GND pin
    numbers; each cap claims the nearest still-unclaimed one. Caps sharing a power pin
    are depth-staggered so they sit side by side, not stacked."""
    ic = parts[ic_ref]
    lid = _lib_id(ic)
    default_vp = next((vp for _, vp, _ in cap_specs if vp is not None), None)
    # geometry anchor — a pin that defines the edge's outward axis even when every cap
    # is a pinless bulk (then default_vp is None and the bulk parks above the column).
    anchor = default_vp or (list(gnd_pins)[0] if gnd_pins
                            else catalog.pin_numbers(lid)[0])
    if depth_step is None:
        # horizontal separation for two caps sharing a pin: the bridge cap stands
        # along the pin-pair axis, so its outward extent is body+value text.
        o0 = pin_outward_unit(ic, anchor, catalog)
        depth_step = CLEAR_MM + max(
            motif_footprint(parts[c], _lib_id(parts[c]), catalog,
                            CARD_TO_ROT[_perp(o0)], o0, value=parts[c].value)
            for c, _, _ in cap_specs)
    o0 = pin_outward_unit(ic, anchor, catalog)
    side_pins = [p for p in catalog.pin_numbers(lid)
                 if pin_outward_unit(ic, p, catalog) == o0]
    top_y = min(_snap_pt(pin_world_position(ic, p, catalog))[1] for p in side_pins)
    avail = list(gnd_pins)
    on_pin = defaultdict(int)
    last_bridge = {}                 # power pin -> (placed cap center, depth used)
    bulk = []
    # Pass 1: bridge every cap that owns an IC power pin.
    for cap_ref, vcc_pin, vcc_net in cap_specs:
        if vcc_pin is None:
            bulk.append((cap_ref, vcc_net))     # deferred — placed beside its sibling
            continue
        Tv = _snap_pt(pin_world_position(ic, vcc_pin, catalog))
        pool = avail or list(gnd_pins)
        gp = min(pool, key=lambda g: _d2(_snap_pt(pin_world_position(ic, g, catalog)), Tv))
        if gp in avail:
            avail.remove(gp)
        d = depth + on_pin[vcc_pin] * depth_step
        on_pin[vcc_pin] += 1
        decouple_bridge_grid(geom, parts, catalog, cap_ref, ic_ref, vcc_pin, gp,
                             vcc_net, gnd_net, depth=d)
        last_bridge[vcc_pin] = (geom.part_poses[cap_ref][0], d)
    # Pass 2: a pinless BULK cap stands alone (its own VDD/GND symbols tie by net name —
    # bridging it would force it across the signal pins between its power pin and a far
    # GND pin, shorting the signal). Park it BESIDE the bridge cap on the first power pin
    # — same height, staggered one slot further out — to read like the hand-wired pair,
    # not floating above the column.
    for cap_ref, vcc_net in bulk:
        if default_vp in last_bridge:
            # one slot out, plus a grid to clear the sibling bridge's collinear rail
            # glyph (it sticks out past the cap, into the naive one-slot position).
            (sx, sy), d = last_bridge[default_vp]
            off = depth_step + 5.08
            center = (_snap(sx + o0[0] * off), _snap(sy + o0[1] * off))
            last_bridge[default_vp] = ((center[0], center[1]), d + off)
        else:                        # no sibling — park above the pin block, clear of the
            # column (a lone supply/bulk decap; far enough out to clear a pin-1 rail glyph
            # + a pull-up bank that may fan up toward it — see build_i2c)
            center = (_snap(_snap_pt(pin_world_position(ic, anchor, catalog))[0]
                            + o0[0] * (depth + 2 * depth_step)), _snap(top_y - 5.08))
        _bulk_cap(geom, parts, catalog, cap_ref, center, vcc_net, gnd_net)
    # GND pins not consumed by a bridge still need to reach GND — glyph them directly,
    # pointing OUTWARD. EXCEPT an END pin of the block (topmost/bottommost on the edge):
    # its outward lane is where an adjacent end signal-pin's pull-up sits (mcu pin 1's GND
    # vs the nRESET pull-up rising past it), so point it ALONG the edge into the open
    # package end instead.
    t0 = _perp(o0)
    side_s = sorted((_snap_pt(pin_world_position(ic, p, catalog))[0] * t0[0]
                     + _snap_pt(pin_world_position(ic, p, catalog))[1] * t0[1])
                    for p in side_pins)
    for g in avail:
        Tg = _snap_pt(pin_world_position(ic, g, catalog))
        sg = Tg[0] * t0[0] + Tg[1] * t0[1]
        if sg <= side_s[0] + 1e-6:            # most-negative-tangent end → point further −t
            gnd_pin_glyph(geom, parts, catalog, ic_ref, g, gnd_net,
                          direction=(-t0[0], -t0[1]))
        elif sg >= side_s[-1] - 1e-6:         # most-positive-tangent end → point +t
            gnd_pin_glyph(geom, parts, catalog, ic_ref, g, gnd_net, direction=t0)
        else:
            gnd_pin_glyph(geom, parts, catalog, ic_ref, g, gnd_net)


def _bulk_cap(geom, parts, catalog, cap_ref, center, vcc_net, gnd_net):
    """A pinless bulk/bypass cap standing alone: vertical, rail power-symbol up off
    pin1, GND down off pin2 — tied to the rails purely by net name."""
    from dataclasses import replace
    from motifs import rail_marker
    from kicad_mcp.authoring.sch_gd.ir import PowerSym
    center = _snap_pt(center)
    parts[cap_ref] = replace(parts[cap_ref], at_mm=center, rotation_deg=0.0)
    p1 = _snap_pt(pin_world_position(parts[cap_ref], "1", catalog))
    p2 = _snap_pt(pin_world_position(parts[cap_ref], "2", catalog))
    if p1[1] > p2[1]:                       # pin1 (rail) must be the TOP one
        parts[cap_ref] = replace(parts[cap_ref], rotation_deg=180.0)
        p1 = _snap_pt(pin_world_position(parts[cap_ref], "1", catalog))
        p2 = _snap_pt(pin_world_position(parts[cap_ref], "2", catalog))
    geom.part_poses[cap_ref] = (center, parts[cap_ref].rotation_deg)
    rail_marker(geom, p1, vcc_net, (0.0, -1.0))                       # rail up
    geom.power_symbols.append(PowerSym(at=p2, net=gnd_net, outward=(0.0, 1.0)))  # GND down


def place_pull_resistors(geom, parts, catalog, ic_ref, specs, obstacles=(), *,
                         shift_mag=7.62, depth=2.54, orientation="radial", gap=2.54):
    """Place individual pull resistors, each shifted tangentially AWAY from its nearest
    neighbouring appendage so it clears an adjacent decap.

    A PULL-UP and a PULL-DOWN are the SAME motif, inverted: only ``rail_net`` differs
    (a VCC rail vs ``GND``). The radial geometry — R out off the signal pin, rail
    terminator at the far end, IO label at the pin — and the shift logic are identical,
    so one call handles either; ``rail_marker`` draws the right glyph for the net.

    orientation: ``"radial"`` (R lies along the pin's outward axis, rail glyph at the
    far end) or ``"vertical"`` (R stands vertically, rail UP — the conventional pull-up
    drawing, matching the hand-wired golds and the i2c pull-up bank). On a single-row
    connector ``"vertical"`` reads cleaner; the auto-shift below moves a near-package-end
    pull-up into the open end so its rail glyph clears the adjacent decap. ``shift_mag``
    defaults to ``_VPULL_SHIFT_MM`` for vertical (a vertical R rises further, so its
    glyph needs less tangential clearance than the radial 7.62).

    specs: list of (r_ref, io_pin, rail_net, io_net). obstacles: refs of already-placed
    appendages (decaps) to steer clear of. The shift DIRECTION is derived per resistor —
    away from the nearest obstacle on the same IC edge, into open space (a reset/boot pin
    near a package end thus moves toward that open end, off its neighbour decap). The
    edge is found via the pin's outward direction, so this is correct on any side of a
    multi-side IC; magnitude ``shift_mag``, 0 when the edge is already clear."""
    vertical = orientation == "vertical"
    if vertical and shift_mag == 7.62:           # radial default → vertical default
        shift_mag = _VPULL_SHIFT_MM
    ic = parts[ic_ref]
    icx, icy = ic.at_mm
    obs_pos = [geom.part_poses[r][0] for r in obstacles if r in geom.part_poses]
    for r_ref, io_pin, rail_net, io_net in specs:
        T = _snap_pt(pin_world_position(ic, io_pin, catalog))
        o = pin_outward_unit(ic, io_pin, catalog)
        t = _perp(o)
        s_pin = T[0] * t[0] + T[1] * t[1]
        # obstacles outboard on THIS pin's edge (same outward half-plane)
        same_edge = [p for p in obs_pos
                     if (p[0] - icx) * o[0] + (p[1] - icy) * o[1] > 0]
        ts = 0.0
        if same_edge:
            s_near = min((p[0] * t[0] + p[1] * t[1] for p in same_edge),
                         key=lambda s: abs(s - s_pin))
            if abs(s_near - s_pin) > 1e-6:                 # away from the neighbour
                ts = shift_mag * (1.0 if s_pin > s_near else -1.0)
        if vertical and _is_gnd_net(rail_net):
            # PULL-DOWN (rail = GND): the resistor hangs DOWN from the pin to its GND glyph
            # below — the conventional GND-down drawing. The rail-UP bottom-half workaround
            # below is for pull-UPS (whose VDD glyph must stay up); a pull-down already points
            # away from the pin field toward GND, so it needs neither the workaround nor the
            # rail-up default. This is what U4 R12 (RSEL/NC→GND) wants: R below the pin frees
            # the space above for the OUT output decaps.
            pullup_vertical(geom, parts, catalog, r_ref, ic_ref, io_pin, rail_net,
                            io_net, gap=gap, tan_shift=ts, rail_down=True)
        elif vertical:
            # A pull-up on a pin in the BOTTOM half of the edge would, with the default
            # placement, rise its R back UP into the pin field. Instead drop the WHOLE R
            # (kept rail-UP — VDD points up, the conventional pull-up) into the open space
            # BELOW the last pin, and route the signal down to it (the around-body path).
            # Mirrors how a near-top pull (nRESET) clears above pin 1, but VDD stays up.
            side_ys = [_snap_pt(pin_world_position(ic, p, catalog))[1]
                       for p in catalog.pin_numbers(_lib_id(ic))
                       if pin_outward_unit(ic, p, catalog) == o]
            ymax, ymid = max(side_ys), (min(side_ys) + max(side_ys)) / 2
            if T[1] > ymid and abs(t[1]) > 1e-6:            # bottom-half side pin
                # signal pin sits below the last pin by a full R height so the body + VDD
                # glyph land clear, below the package end. A wider gap (5.08) pushes the R
                # column away from the signal's vertical drop leg so that leg doesn't graze
                # the VDD glyph at the R's top.
                ts = ((ymax + 10.16) - T[1]) / t[1]
                pullup_vertical(geom, parts, catalog, r_ref, ic_ref, io_pin, rail_net,
                                io_net, gap=5.08, tan_shift=ts)
            else:
                pullup_vertical(geom, parts, catalog, r_ref, ic_ref, io_pin, rail_net,
                                io_net, gap=gap, tan_shift=ts)
        else:
            pull_resistor_grid(geom, parts, catalog, r_ref, ic_ref, io_pin, rail_net,
                               io_net, depth=depth, tan_shift=ts)


def place_pullup_bank(geom, parts, catalog, ic_ref, specs, rail_net, *,
                      base_gap=7.62, step=12.7):
    """N pull-ups on CONSECUTIVE signal pins, fanned into an outward lane instead of
    stacked radially on the adjacent pins.

    Each resistor is vertical with its signal pin AT the IC pin's height but stepped
    progressively further out (``base_gap + i*step``), rail glyph up (away from the pin
    block), and the signal routed straight out to it. The resistors + their rail glyphs
    thus spread along the outward axis rather than cramming on pins 2.54 mm apart — the
    layout the hand-wired connector gold uses. Generalises ``twin_pullup`` (which shares
    one rail above the topmost pin, so the lower signals' wires cross the pins once the
    bank spans more than two). ``specs`` in pin order; a pull-DOWN bank (rail = GND) would
    mirror this with the rail extending the other way — not needed by the current fixtures."""
    for i, (r_ref, sig_pin, sig_net) in enumerate(specs):
        pullup_vertical(geom, parts, catalog, r_ref, ic_ref, sig_pin, rail_net, sig_net,
                        gap=base_gap + i * step)


# Minimum centre-to-centre pitch for a fanned pull-up bank: an R body + a one-grid gap so
# adjacent R bodies / value text don't touch. The kickoff oracle widens to span/(n−1) when
# the pins are spread, clamping to this floor when they crowd (U5's 5.08-pitch right edge).
_FAN_MIN_PITCH_MM = 7.62


def place_pullup_fan(geom, parts, catalog, ic_ref, specs, rail_net, *, base_gap=7.62,
                     label_io_nets=frozenset()):
    """N pull-ups sharing one rail on a SATURATED IC edge, drawn as ONE clean bank with a
    SINGLE shared rail — the solar_charger drawing, NOT the per-R stepped staircase.

    ``place_single_edge_spread`` steps each R progressively further OUT (distinct outward
    gaps → a diagonal whose per-R rail glyphs + value text pile, and whose long signal legs
    pierce neighbouring R bodies, once the pins are <1 R-height apart — the U5 right edge,
    4 pulls at 5.08 pitch). Instead delegate to the proven ``twin_pullup`` layout: every R
    vertical at a COMMON height beyond the outermost pin, pitched along the edge, rail pins
    joined by ONE horizontal rail wire + ONE raised glyph, each signal dropping straight back
    to its pin (so no leg crosses a neighbour R). ``twin_pullup`` is the 2-pin case; here the
    pitch is the kickoff oracle ``max(floor, span/(n−1))`` so the bank spreads to match a wide
    pin span or clamps to the R-width floor on a tight one. The IO labels land at the pin tips
    (E-A2 relocates them past the column).

    specs: list of (r_ref, sig_pin, sig_net), pin order. rail_net: the shared rail (+3V0).
    Pull-DOWNs (rail=GND) are out of scope — the saturated fixture banks are all pull-UPs."""
    ic = parts[ic_ref]
    o = pin_outward_unit(ic, specs[0][1], catalog)
    t = _perp(o)
    s = [(_snap_pt(pin_world_position(ic, sig_pin, catalog))[0] * t[0]
          + _snap_pt(pin_world_position(ic, sig_pin, catalog))[1] * t[1])
         for _, sig_pin, _ in specs]
    span = max(s) - min(s)
    n = len(specs)
    pitch = max(_FAN_MIN_PITCH_MM, span / max(1, n - 1))
    twin_pullup(geom, parts, catalog, ic_ref, list(specs), rail_net,
                gap=base_gap, pitch=pitch, label_io_nets=label_io_nets)


def place_perimeter(geom, parts, catalog, ic_ref, appendages, *, gnd_net="GND",
                    gap=2.54, orientation="radial"):
    """orientation: "radial" (compact, clean on dense sides) or "vertical"
    (conventional cap/resistor orientation; clean on well-separated pins but
    over-crams dense multi-appendage sides — see CONCLUSIONS 2026-06-18)."""
    """Unified perimeter placer for MIXED appendages around one IC.

    appendages: list of dicts, e.g.
      {"kind":"decap",  "ref":"C1", "pin":"18", "net":"VBUS"}
      {"kind":"pullup", "ref":"R1", "pin":"13", "rail":"+3V3", "io":"SCL"}
      {"kind":"gnd",    "pin":"15", "net":"GND"}
    Groups by IC side, width-aware slot-packs each side, and emits each via its
    motif with the computed tangential shift. ONE rail symbol per power/rail net
    globally (first appendage on it); the rest tie through the shared wire.
    """
    ic = parts[ic_ref]
    sides = defaultdict(list)
    for a in appendages:
        sides[pin_outward_unit(ic, a["pin"], catalog)].append(a)
    # Suppress a redundant rail glyph ONLY when another appendage already carries it
    # on the SAME IC pin (= same wired node, e.g. two decaps on one power pin).
    # Appendages that merely share a rail NAME on different pins (e.g. two pullups on
    # +3V3) each need their own glyph — they tie by name, not by a shared wire.
    vertical = orientation == "vertical"
    seen_pin_rail = set()
    for o, group in sides.items():
        t = _perp(o)
        ideals, widths = [], []
        for a in group:
            T = _snap_pt(pin_world_position(ic, a["pin"], catalog))
            ideals.append(T[0] * t[0] + T[1] * t[1])
            a["_part"] = parts.get(a.get("ref"))
            widths.append(_appendage_footprint(a, ic, catalog, vertical=vertical))
        slots = _pack(ideals, widths)
        for a, ideal, slot in zip(group, ideals, slots):
            shift = _snap(slot - ideal)
            if a["kind"] == "decap":
                key = (a["net"], a["pin"])
                first = key not in seen_pin_rail
                seen_pin_rail.add(key)
                if vertical:
                    decap_vertical(geom, parts, catalog, a["ref"], ic_ref, a["pin"],
                                   a["net"], gnd_net, gap=gap, tan_shift=shift,
                                   rail_marker_on=first)
                else:
                    decouple_grid(geom, parts, catalog, a["ref"], ic_ref, a["pin"],
                                  a["net"], gnd_net, tan_shift=shift, vcc_glyph=first)
            elif a["kind"] == "pullup":
                if vertical:
                    pullup_vertical(geom, parts, catalog, a["ref"], ic_ref, a["pin"],
                                    a["rail"], a["io"], gap=gap, tan_shift=shift)
                else:
                    pull_resistor_grid(geom, parts, catalog, a["ref"], ic_ref, a["pin"],
                                       a["rail"], a["io"], tan_shift=shift, rail_glyph=True)
            elif a["kind"] == "gnd":
                gnd_pin_glyph(geom, parts, catalog, ic_ref, a["pin"], a["net"])


def _allocate_1d(ideals, min_spacing):
    """Given ideal tangential coords, return non-overlapping positions spaced
    >= min_spacing, centred on the ideal centre (so the group stays over its
    pins). Stable for ties (two caps on one pin spread apart)."""
    order = sorted(range(len(ideals)), key=lambda i: ideals[i])
    pos = {}
    prev = None
    for i in order:
        p = ideals[i] if prev is None else max(ideals[i], prev + min_spacing)
        pos[i] = p
        prev = p
    # re-centre on the ideal centre
    offset = (sum(ideals) / len(ideals)) - (sum(pos.values()) / len(pos))
    return [pos[i] + offset for i in range(len(ideals))]


def _allocate_1d_away(ideals, min_spacing, center):
    """Like `_allocate_1d` but, instead of re-centring on the group, fans the
    overlap-resolution AWAY from `center` (the IC pin-block centre along this
    edge). The decap nearest the centre stays anchored at its pin; the rest are
    pushed monotonically toward the open package corner.

    This keeps a multi-cap decap fan hugging the power-pin corner instead of
    spilling into the signal-pin band in the middle of the edge — the structural
    cause of the bq dense-edge GND-glyph pierce (a fan that re-centres pushes its
    far cap's GND glyph down onto the I2C signal-wire row)."""
    n = len(ideals)
    order = sorted(range(n), key=lambda i: ideals[i])
    pos = {}
    if sum(ideals) / n >= center:          # group sits on the +tangent side → grow +
        prev = None
        for i in order:                    # anchor smallest (nearest centre)
            p = ideals[i] if prev is None else max(ideals[i], prev + min_spacing)
            pos[i] = p
            prev = p
    else:                                  # group sits on the -tangent side → grow -
        prev = None
        for i in reversed(order):          # anchor largest (nearest centre)
            p = ideals[i] if prev is None else min(ideals[i], prev - min_spacing)
            pos[i] = p
            prev = p
    return [pos[i] for i in range(n)]


def place_decoupling(geom, parts, catalog, ic_ref, cap_specs, *, gnd_net="GND",
                     min_spacing=None, gap=2.54, side_vertical=False,
                     skip_draw=frozenset()):
    """cap_specs: list of (cap_ref, power_pin, power_net). Groups by IC side and
    spreads caps so neighbours (incl. multiple caps on one pin) don't overlap.

    min_spacing: centre-to-centre spacing along the edge. When None (default) it
    is DERIVED per side from each cap's measured radial footprint + CLEAR_MM —
    replacing the old hand-swept 8.89 magic constant. Pass a float to override.

    side_vertical: draw decaps on a HORIZONTAL-outward (left/right) edge as upright
    caps (GND pin DOWN), force-wired to the pin by an L-wire (``decap_vertical``),
    instead of rotating them flat along the pin (``decouple_grid``). The conventional
    GND-down orientation; top/bottom-edge caps are already upright so they keep the
    radial motif. Off by default so existing hand builds are byte-stable."""
    ic = parts[ic_ref]
    sides = defaultdict(list)
    for cap_ref, pin, net in cap_specs:
        sides[pin_outward_unit(ic, pin, catalog)].append((cap_ref, pin, net))
    for o, group in sides.items():
        t = _perp(o)
        rot = CARD_TO_ROT[o]
        upright = side_vertical and abs(o[0]) > abs(o[1])    # left/right edge → GND-down cap
        ideals = []
        for cap_ref, pin, net in group:
            T = _snap_pt(pin_world_position(ic, pin, catalog))
            ideals.append(T[0] * t[0] + T[1] * t[1])
        if min_spacing is None:
            spacing = CLEAR_MM + max(
                motif_footprint(parts[cap_ref], _lib_id(parts[cap_ref]), catalog,
                                rot, t, value=parts[cap_ref].value)
                for cap_ref, _, _ in group)
        else:
            spacing = min_spacing
        # centre of THIS edge's pin block along the tangent — the decap fan grows
        # away from it (toward the open corner), so its GND glyphs never reach the
        # signal pins crowded in the middle of the edge.
        side_pins = [p for p in catalog.pin_numbers(_lib_id(ic))
                     if pin_outward_unit(ic, p, catalog) == o]
        ctr = [_snap_pt(pin_world_position(ic, p, catalog)) for p in side_pins]
        center = sum(c[0] * t[0] + c[1] * t[1] for c in ctr) / len(ctr)
        slots = _allocate_1d_away(ideals, spacing, center)
        seen_pin_nets = set()
        for (cap_ref, pin, net), ideal, slot in zip(group, ideals, slots):
            # Carry the rail symbol on the first cap of each (net, PIN) — not each
            # net. Two caps on ONE power pin share that pin's wire, so the 2nd is
            # redundant (bq VBUS pin18 ×2). But caps on DIFFERENT pins of the same
            # rail (an MCU's VDD spread over pins 4/12/20/28) do NOT share a wire —
            # each MUST carry its own rail symbol or the net fragments into per-pin
            # islands (netlist break, invisible to the geometry gate). Mirrors
            # place_perimeter's per-(net,pin) suppression. (The suppressed sibling
            # binds via the shared pin-feed wire + a dedupe-preserved T-junction —
            # see dedupe_collinear_wires.)
            if cap_ref in skip_draw:
                continue                  # slot consumed for spacing stability; drawn elsewhere
            key = (net, pin)
            first = key not in seen_pin_nets
            seen_pin_nets.add(key)
            if upright:
                decap_vertical(geom, parts, catalog, cap_ref, ic_ref, pin, net, gnd_net,
                               gap=gap, tan_shift=_snap(slot - ideal), rail_marker_on=first)
            else:
                decouple_grid(geom, parts, catalog, cap_ref, ic_ref, pin, net, gnd_net,
                              gap=gap, tan_shift=_snap(slot - ideal), vcc_glyph=first)


# --- single-busy-edge IC spread ----------------------------------------------
# A 2-edge IC (SOIC/DFN-style: a left pin column and a right pin column, no open
# top/bottom corners) whose appendage-bearing pins are ALL crammed on ONE of the
# two edges has no room for the radial/per-edge fan place_decoupling assumes — the
# decaps, pull-ups and a feedback divider all want the same narrow strip beside
# that one pin column, and their bodies+rail glyphs+value text pile (the bq U3
# defect). Instead of fanning everything tangentially along the (full) pin span,
# STEP each appendage progressively further OUT along the edge's outward axis, so
# each gets its own clear vertical column / lane at its pin's height — a staircase
# fan into the open area away from the IC. Conventional orientations preserved:
# decaps GND-down (decap_vertical), pull-ups VDD-up (pullup_vertical), the divider
# its own VOUT-up / GND-down stack (fb_divider).

def _lane_assign(ys, *, min_dy=10.16):
    """Greedy lane assignment for items at tangent heights ``ys`` (already sorted):
    each reuses the innermost lane whose last occupant is >= ``min_dy`` away (their
    columns clear by height), else opens the next lane out. Returns ``(lane_per_item,
    lane_count)``. lane_count == 1 means everything fits in the first outward lane —
    the generic radial fan would NOT pile."""
    lane_last, lanes = [], []
    for y in ys:
        chosen = next((li for li, ly in enumerate(lane_last) if abs(y - ly) >= min_dy),
                      None)
        if chosen is None:
            chosen = len(lane_last)
            lane_last.append(y)
        lane_last[chosen] = y
        lanes.append(chosen)
    return lanes, len(lane_last)


def oversubscribed_edges(parts, catalog, ic_ref, appendages, *, min_dy=10.16):
    """The set of pin-edges of ``ic_ref`` whose appendages can't all sit in the first
    outward lane without their bodies overlapping along the edge — i.e. the generic
    radial fan would PILE there.

    GEOMETRIC + self-calibrating: an edge is over-subscribed iff its appendages need
    >1 lane (the same lane test the spread uses), NOT a count threshold. This is the
    non-brittle trigger — appendage COUNT does not separate clean from piling (a
    connector packs 11 decaps cleanly via the bridge placer; a 3-pin-spacing column
    piles at 4), but body-overlap does. Specialized placers (bridge / bank) consume
    their appendages BEFORE this is consulted, so a cleanly-packed dense edge is empty
    here and never triggers."""
    ic = parts[ic_ref]
    by_edge = defaultdict(list)
    for a in appendages:
        if a.get("pin") is None or a.get("kind") == "decap_band":
            continue                       # decap_band draws BELOW the IC, not on the pin's edge
        o = pin_outward_unit(ic, a["pin"], catalog)
        T = _snap_pt(pin_world_position(ic, a["pin"], catalog))
        t = _perp(o)
        by_edge[o].append(T[0] * t[0] + T[1] * t[1])
    out = set()
    for o, ys in by_edge.items():
        _, nlanes = _lane_assign(sorted(ys), min_dy=min_dy)
        if nlanes > 1:
            out.add(o)
    return out


def single_edge_dominant(parts, catalog, ic_ref, appendages):
    """Structural predicate: is `ic_ref` a 2-edge IC whose appendage-bearing pins
    are essentially all on ONE densely-packed edge?

    True when:
      * the IC has EXACTLY 2 pin-edges (a left column + a right column — no open
        top/bottom corner to fan into; rules out every 1-edge connector fixture
        and the 3-edge powertree regulators), AND
      * the busiest edge holds >= 6 pins (a real crowded column), AND
      * the appendage-bearing pins are ALL on a single edge.

    The 7 synthetic fixtures are 1-edge (i2c/mcu/crystal/regulator/opamp) or
    3-edge / 3-pin (powertree), so none qualify — this path is bq-U3-only."""
    edges = {pin_outward_unit(parts[ic_ref], p, catalog)
             for p in catalog.pin_numbers(_lib_id(parts[ic_ref]))}
    if len(edges) != 2:
        return False
    by_edge = defaultdict(int)
    for p in catalog.pin_numbers(_lib_id(parts[ic_ref])):
        by_edge[pin_outward_unit(parts[ic_ref], p, catalog)] += 1
    if max(by_edge.values()) < 6:
        return False
    app_edges = {pin_outward_unit(parts[ic_ref], a["pin"], catalog)
                 for a in appendages if a.get("pin") is not None}
    return len(app_edges) == 1


def place_single_edge_spread(geom, parts, catalog, ic_ref, decaps, pullups,
                             fbdivs, gnds, *, gnd_net="GND", base=7.62, step=10.16,
                             label_io_nets=frozenset(), skip_draw=frozenset()):
    """Spread every appendage on a single-busy-edge IC into stepped outward columns.

    The radial fan piles because 8 appendages map to a 9-pin column spanning only
    ~18 mm — their bodies/glyphs/value text overlap in that strip. Here each
    appendage keeps its OWN pin height (a short, near-horizontal L-leg) but takes a
    distinct outward gap so the columns march out as a staircase — no two share an X,
    so bodies / rail glyphs / value text never pile, and the leg stays at the pin's
    own Y (it does not cross the neighbouring pins, which are at other Ys).

    To keep legs SHORT (a long outward leg crosses the vertical legs of nearer
    columns), the staircase is assigned in PIN ORDER and the depth wraps in a small
    number of lanes: appendages whose pins are far apart vertically can SHARE a lane
    (their columns are already separated by height), so only near-neighbours step out.

    Conventional orientations preserved: decaps GND-down, pull-ups VDD-up, the divider
    its own VOUT-up/GND-down stack."""
    ic = parts[ic_ref]
    items = ([("decap", a) for a in decaps]
             + [("pullup", a) for a in pullups]
             + [("fbdiv", a) for a in fbdivs])
    # Group appendages BY EDGE so a 2-edge (U5) or 4-edge (a QFN MCU) IC lane-allocates
    # each busy edge independently — the spread is no longer single-edge-only. Each
    # edge's lanes are assigned in pin order with the same MIN_DY=step body clearance,
    # so a one-busy-edge IC (U3) is byte-identical to the original single-edge path.
    by_edge = defaultdict(list)
    for ka in items:
        if ka[1].get("pin") is not None:
            by_edge[pin_outward_unit(ic, ka[1]["pin"], catalog)].append(ka)

    seen_pin_net = set()
    for o, edge_items in by_edge.items():
        t = _perp(o)
        def pin_y(a, _t=t):                        # height along this edge (tangent coord)
            T = _snap_pt(pin_world_position(ic, a["pin"], catalog))
            return T[0] * _t[0] + T[1] * _t[1]
        # A SATURATED same-rail pull-up BANK on this edge (>=2 pull-UPS sharing a VCC
        # rail) is the U5 right-edge case: the stepped staircase below piles its per-R
        # rail glyphs + value text (and pierces R bodies with long signal legs) once the
        # pins are <1 R-height apart. Lift the bank out of the lane loop and draw it as ONE
        # clean shared-rail bank (place_pullup_fan): R row at a common height, oracle-pitched,
        # a single rail glyph. Pull-DOWNS (rail=GND) and lone pulls stay on the staircase
        # (their orientation/spread is already good).
        bank_by_rail = defaultdict(list)
        for ka in edge_items:
            if ka[0] == "pullup" and not _is_gnd_net(ka[1].get("rail")):
                bank_by_rail[ka[1]["rail"]].append(ka)
        fanned = set()
        for rail, grp in bank_by_rail.items():
            grp.sort(key=lambda ka: pin_y(ka[1]))
            # Only fan a bank the STAIRCASE would actually pile: the pulls alone need
            # >1 lane (their pins are <1 R-height apart, so the stepped placement diverges
            # into a diagonal whose rail glyphs + value text overlap — the U5 right edge,
            # 4 pulls at 5.08 pitch). Two same-rail pulls a full R-height apart (U3's R9/R11
            # at 10.16) fit ONE lane → no pile → keep them on the staircase (a 2-element
            # forced column collides with the interleaved decaps/indicator on that edge).
            if len(grp) < 2:
                continue
            _, nlanes = _lane_assign(sorted(pin_y(a) for _, a in grp), min_dy=step)
            if nlanes < 2:
                continue
            place_pullup_fan(geom, parts, catalog, ic_ref,
                             [(a["ref"], a["pin"], a["io"]) for _, a in grp], rail,
                             label_io_nets=label_io_nets)
            fanned.update(id(ka) for ka in grp)
        edge_items = [ka for ka in edge_items if id(ka) not in fanned]
        edge_items.sort(key=lambda ka: pin_y(ka[1]))
        lanes, _n = _lane_assign([pin_y(a) for _, a in edge_items], min_dy=step)

        def _skipped(a):
            # an appendage is skipped if ANY of the parts it OWNS is in skip_draw. For a decap/pull
            # that is its ``ref``; for an fb_divider it is ``rtop``/``rbot`` (it has NO ``ref`` key,
            # so the old ``a.get("ref") in skip_draw`` never matched a fanned divider → the staircase
            # double-drew it, and its straight tap crossed the fan channels). Cover every owned ref.
            return any(a.get(k) in skip_draw for k in ("ref", "rtop", "rbot"))

        for (kind, a), lane in zip(edge_items, lanes):
            if _skipped(a):
                continue                  # lane consumed for staircase stability; drawn elsewhere
            gap = _snap(base + lane * step)
            if kind == "decap":
                key = (a["net"], a["pin"])
                first = key not in seen_pin_net
                seen_pin_net.add(key)
                decap_vertical(geom, parts, catalog, a["ref"], ic_ref, a["pin"], a["net"],
                               gnd_net, gap=gap, rail_marker_on=first)
            elif kind == "pullup":
                # A pull-DOWN (rail = GND) hangs rail-DOWN so its GND glyph sits below the
                # pin (conventional GND-down); a pull-UP keeps VDD-up. Same motif, polarity
                # from the rail net — e.g. U4 R12 (RSEL/NC→GND) drops below, clearing the
                # space above the pin for the OUT output decaps.
                pullup_vertical(geom, parts, catalog, a["ref"], ic_ref, a["pin"],
                                a["rail"], a["io"], gap=gap,
                                rail_down=_is_gnd_net(a["rail"]),
                                rail_r_pin=a.get("rail_r_pin", "1"))
            else:  # fbdiv
                fb_divider(geom, parts, catalog, a["rtop"], a["rbot"], ic_ref, a["pin"],
                           a["top_net"], a["gnd"], a["mid"], gap=gap)
    for a in gnds:
        gnd_pin_glyph(geom, parts, catalog, ic_ref, a["pin"], a["net"])
