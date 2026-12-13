"""E2 decap-to-GND bridge + lateral tuck, and the loop-orient primitives.

Split out of :mod:`board_placer` (SR-604); re-exported there.
"""
from __future__ import annotations

import math
from dataclasses import replace

from . import footprint_geom as geom
from .placer_anchor_geom import _between_pins_pose
from .placer_constraints import _part_center_half, _part_reach

_BRIDGE_MAX_SPAN_MM = 6.0      # don't bridge a decap to a GND pin farther than this
# SR-1223: a bridged pin pair must lie along a package axis (deg off 0/90) for the
# cap to sit orthogonal; 0.5 mm-pitch pads on one edge are exactly collinear.
_BRIDGE_AXIS_TOL_DEG = 5.0
_TUCK_LATERAL_MAX_MM = 4.0     # lateral tuck search half-range along the pin-pair axis
_TUCK_LATERAL_STEP_MM = 0.1    # discrete offset grid (deterministic candidate order)


def _overlaps_envelope(comp, c, comp_rot, env) -> bool:
    """True when comp at c puts its envelope into env (strict, so
    abutting envelopes pass). env=None bounds nothing."""
    if env is None:
        return False
    e = geom.courtyard_rect_world(comp, at=c, rot_deg=comp_rot)
    return (min(e[2], env[2]) - max(e[0], env[0]) > 1e-6
            and min(e[3], env[3]) - max(e[1], env[1]) > 1e-6)


def _lateral_tuck_bridge(a, comp, comp_rot, ic, ic_rot, ic_pads, net_of,
                         base_pos, axis, pad_pos, pad2_pos, gap,
                         positions, by_ref, rotations, placed,
                         *, max_mm: float = _TUCK_LATERAL_MAX_MM,
                         step: float = _TUCK_LATERAL_STEP_MM,
                         depth_step: float = 0.05):
    """Lateral perpendicular tuck (SR-84): search an auto-bridged decap's pose —
    LATERAL offsets along the pin-pair axis (perpendicular to its escape) ×
    same-net tuck DEPTHS along the escape normal — for the candidate that
    MINIMISES the decoupling loop, scored exactly the way M7 measures it:
    active-pad EDGE gap to the bypassed power pin + cap-GND-pad centre to the
    device GND pin.

    The between-pins bridge anchors at the pin midpoint pushed clear of the
    whole IC courtyard; when two caps bridge to the same GND pin the second
    used to slide to the FIRST clear offset (``_separate_along_axis``) and then
    drift under legalize + grid snap — nobody scored the loop, so the cap
    routinely overshot (ams1117 C1: loop 7.0 mm vs the hand's 6.4). And the
    full-courtyard push stands the cap off the pins the way the pre-tight
    single-pin tuck did — ``_pin_local_target``'s tight mode already earns the
    right to clear only the bypassed pin's OWN pad (same net ⇒ it may tuck
    against that pad's edge); this search extends the same allowance to the
    bridge, replacing first-clear with loop-minimal over a discrete grid:

    * **same-net tuck allowance** — the depth floor clears only the two
      BRIDGED pins' own pads (+ ``gap``), not the whole courtyard, and
      same-net pads are excluded from the clearance test, so the cap can tuck
      against its own net's copper;
    * **different-net pad clearance** — every cap pad must clear every
      DIFFERENT-net pad (IC pins and already-placed companions) by the same
      conservative pair-wise-by-net AABB margin ``_resolve_pad_shorts``
      enforces (AABB is conservative vs DRC — that is the intended margin);
    * **courtyard** — no courtyard overlap with already-placed companions or
      with the anchor IC's own envelope (SR-2120: pads ∪ drawn body, the
      courtyard KiCad checks), and the depth floor keeps the cap body wholly
      outside the pin pads.

    Candidates run in fixed order (depth from the tuck floor outward; per
    depth: lateral 0, then ±step outward) with a strict ``<`` on the rounded
    score, so ties resolve deterministically — no float-hash iteration.
    Returns the tucked centre, or ``None`` when no candidate clears (the
    caller falls back to the legacy first-clear slide, un-frozen)."""
    cap_pad_net = {str(pd): nm for (r, pd), nm in net_of.items() if r == a.ref}
    ic_pad_net = {str(pd): nm for (r, pd), nm in net_of.items() if r == a.ic_ref}
    # SR-1901: real boxes (centre = origin + offset), not origin-centred ones.
    (cox, coy), (chw, chh) = _part_center_half(comp, comp_rot)
    ic_rects = []                       # (net, rect) — pose-independent
    for ipd, iw in ic_pads.items():
        r = geom.pad_rect_world(ic, ipd, iw, ic_rot)
        if r is not None:
            ic_rects.append((ic_pad_net.get(str(ipd)), r))
    others = []                         # (centre, (hw, hh), [(net, rect)])
    for o in sorted(placed):            # sorted ⇒ deterministic
        if o == a.ref or o == a.ic_ref or o not in positions or o not in by_ref:
            continue
        opart = by_ref[o]
        orot = rotations.get(o, opart.rotation_deg)
        opads = [(net_of.get((o, str(pd))), r)
                 for pd, pc in geom.pad_world_positions(
                     opart, at=positions[o], rot_deg=orot).items()
                 for r in (geom.pad_rect_world(opart, pd, pc, orot),)
                 if r is not None]
        (oox, ooy), ohalf = _part_center_half(opart, orot)
        others.append(((positions[o][0] + oox, positions[o][1] + ooy), ohalf, opads))
    clearance = geom.COURTYARD_CLEARANCE_MM
    # SR-2120: the IC's own envelope (pads ∪ drawn body + margin = the courtyard
    # KiCad checks) bounds the tuck too — a SOT-223 body is solid plastic, and a
    # cap seated 0.65 mm inside it collides. Same-net pads may still abut.
    ic_env = (geom.courtyard_rect_world(ic, at=positions[a.ic_ref], rot_deg=ic_rot)
              if a.ic_ref in positions else None)

    def evaluate(c):
        """Loop score at centre ``c``, or None when a bound fails."""
        for opos, (ohw, ohh), _ in others:            # courtyard vs companions
            if (abs((c[0] + cox) - opos[0]) < chw + ohw - 1e-6
                    and abs((c[1] + coy) - opos[1]) < chh + ohh - 1e-6):
                return None
        if _overlaps_envelope(comp, c, comp_rot, ic_env):   # vs the IC (SR-2120)
            return None
        pads_w = geom.pad_world_positions(comp, at=c, rot_deg=comp_rot)
        for cpd, cw in pads_w.items():
            cnet = cap_pad_net.get(str(cpd))
            cr = geom.pad_rect_world(comp, cpd, cw, comp_rot)
            if cr is None:
                continue
            for onet, orct in ic_rects:               # different-net IC pads
                if onet != cnet and geom.rect_gap(cr, orct) < clearance - 1e-9:
                    return None
            for _, _, opads in others:                # different-net companion pads
                for onet, orct in opads:
                    if onet != cnet and geom.rect_gap(cr, orct) < clearance - 1e-9:
                        return None
        fw = pads_w.get(str(a.face_pad))
        gw = pads_w.get(str(a.face_pad2))
        if fw is None or gw is None:
            return None
        power = geom.pad_edge_gap(comp, a.face_pad, fw, comp_rot,
                                  ic, a.pin, pad_pos, ic_rot)
        return power + math.dist(gw, pad2_pos)

    # Depth range along the escape normal ``u`` (from the pin midpoint): the
    # base pose's full-courtyard push down to the same-net tuck floor — the far
    # edge of the two bridged pins' OWN pads + ``gap`` + the cap's reach on
    # ``u`` (the exact analogue of ``_pin_local_target``'s tight ``a_clear``).
    mid = ((pad_pos[0] + pad2_pos[0]) / 2.0, (pad_pos[1] + pad2_pos[1]) / 2.0)
    push = math.dist(base_pos, mid)
    un = push or 1.0
    u = ((base_pos[0] - mid[0]) / un, (base_pos[1] - mid[1]) / un)
    comp_reach = _part_reach(comp, comp_rot, -u[0], -u[1])   # back toward the pins
    pin_far = None
    for pn, pc in ((a.pin, pad_pos), (a.pin2, pad2_pos)):
        r = geom.pad_rect_world(ic, pn, pc, ic_rot)
        if r is None:
            pin_far = None
            break
        far = max((cx - mid[0]) * u[0] + (cy - mid[1]) * u[1]
                  for cx in (r[0], r[2]) for cy in (r[1], r[3]))
        pin_far = far if pin_far is None else max(pin_far, far)
    floor = (push if pin_far is None
             else min(max(pin_far, 0.0) + gap + comp_reach, push))
    depths = [floor + i * depth_step
              for i in range(int(math.ceil((push - floor) / depth_step)) + 1)]

    best = None
    for depth in depths:
        anchor = (mid[0] + u[0] * min(depth, push),
                  mid[1] + u[1] * min(depth, push))
        for k in range(int(round(max_mm / step)) + 1):
            for sgn in ((1,) if k == 0 else (1, -1)):
                d = sgn * k * step
                c = (anchor[0] + axis[0] * d, anchor[1] + axis[1] * d)
                s = evaluate(c)
                if s is None:
                    continue
                s = round(s, 6)
                if best is None or s < best[0]:
                    best = (s, c)
    return None if best is None else best[1]


def _maybe_bridge_to_gnd(a, comp, comp_rot, ic, ic_pos, ic_rot, ic_pads,
                         net_of, is_gnd, gap, positions, by_ref, rotations,
                         placed):
    """Device-pin tightening: turn a single-pin tight decap into a between-pins
    BRIDGE across its power pin and the nearest **peripheral** device GND pin, so
    the decoupling loop is short on BOTH legs. Three guards keep it safe — returns
    the anchor unchanged (single-pin tuck) if any fails:

    * **EP exclusion** — a central exposed/thermal GND pad (an EP) is NOT a bridge
      target; bridging to the IC centre pulls the cap inward. Only peripheral GND
      pins qualify. (For an EP package the plane via *is* the legitimate return —
      leave the cap on its power pin and let it stitch down.)
    * **span limit** — don't bridge to a GND pin farther than ``_BRIDGE_MAX_SPAN_MM``
      (the cap can't reach both; the loop is inherently the device's).
    * **short safety** — only bridge if the resulting pose clears every
      different-net IC pad (a power/GND pin between the pair would short)."""
    cap_gnd = sorted(pd for (r, pd), nm in net_of.items()
                     if r == a.ref and is_gnd(nm))
    if not cap_gnd:
        return a
    pwr = ic_pads[a.pin]
    cx = sum(p[0] for p in ic_pads.values()) / len(ic_pads)
    cy = sum(p[1] for p in ic_pads.values()) / len(ic_pads)
    _ic_off, (ic_hw, ic_hh) = _part_center_half(ic, ic_rot)   # SR-1901: true size
    central_r = 0.45 * min(ic_hw, ic_hh)
    dev_gnd = [pd for (r, pd), nm in net_of.items()
               if r == a.ic_ref and is_gnd(nm) and pd in ic_pads
               and math.hypot(ic_pads[pd][0] - cx, ic_pads[pd][1] - cy) > central_r]
    if not dev_gnd:
        return a
    # SR-1223: a chip cap bridging two pins lies ALONG the pin-pair axis, so a
    # GND pin on another package edge (a corner pair) puts the cap at the
    # diagonal — TPS62130 C1/C7 at −120.44°, C5 at −135°. Only axis-aligned
    # pairs (same edge, or straight across) qualify; otherwise the single-pin
    # tuck below keeps the cap at 0/90 like every hand gold and datasheet figure.
    def _axis_aligned(pd) -> bool:
        dx, dy = ic_pads[pd][0] - pwr[0], ic_pads[pd][1] - pwr[1]
        ang = math.degrees(math.atan2(dy, dx)) % 90.0
        return min(ang, 90.0 - ang) <= _BRIDGE_AXIS_TOL_DEG
    aligned = [pd for pd in dev_gnd if _axis_aligned(pd)]
    if not aligned:
        return a
    gpin = min(aligned, key=lambda pd: math.dist(ic_pads[pd], pwr))
    if math.dist(ic_pads[gpin], pwr) > _BRIDGE_MAX_SPAN_MM:
        return a
    pos, rot = _between_pins_pose(comp, ic, ic_pos, ic_rot, pwr, ic_pads[gpin],
                                  a.face_pad, str(cap_gnd[0]), gap)
    # Short safety, PER cap pad: each cap pad must clear every IC pad on a DIFFERENT
    # net than THAT pad. (A single union avoid-set is wrong — the cap's power pad
    # over the GND EP is a power↔GND short even though GND is "the cap's net".)
    cap_pad_net = {str(pd): nm for (r, pd), nm in net_of.items() if r == a.ref}
    ic_pad_net = {str(pd): nm for (r, pd), nm in net_of.items() if r == a.ic_ref}
    cap_pad_world = geom.pad_world_positions(comp, at=pos, rot_deg=rot)
    for cpd, cw in cap_pad_world.items():
        cnet = cap_pad_net.get(str(cpd))
        cr = geom.pad_rect_world(comp, cpd, cw, rot)
        if cr is None:
            continue
        for ipd, iw in ic_pads.items():
            if ic_pad_net.get(str(ipd)) == cnet:
                continue                         # same net — abutting is fine
            ar = geom.pad_rect_world(ic, ipd, iw, ic_rot)
            if ar is not None and geom.rect_gap(cr, ar) < geom.COURTYARD_CLEARANCE_MM - 1e-9:
                return a            # bridge would short an IC pin → single-pin tuck
    # Two caps bridging to the SAME GND pin (a single-GND-pin part: the SOT-223 LDO's
    # VIN and VOUT decouplers both returning to pin 1) converge at the midpoint and
    # overlap. The OLD behaviour rejected the second bridge outright → it fell back to
    # a single-pin tuck with its GND pad flung at the plane (ams1117 C1: 8.5 mm GND
    # leg). Instead keep BOTH bridges and let the placement pass separate them along
    # the pin-pair axis (``_separate_along_axis``) — both keep balanced, short loop
    # legs (C1 → ~4.5 mm, matching the hand), DRC-clean.
    return replace(a, pin2=gpin, face_pad2=str(cap_gnd[0]))



# Roles whose ground-RETURN leg is a real electrical objective, so their
# orientation is worth trialling on the enclosed commutation loop rather than
# left to the power pad alone (SR-1404). The energy-storage companions only: a
# high-Z TAP (FB/COMP/EN/CC divider — ``resistor``/``pullup``) carries ~no
# current, so re-orienting it buys nothing and risks the SR-65 FB routability the
# selective-tightness knob protects. Same line :data:`_BRIDGE_BALANCE_ROLES` and
# :data:`_TUCK_BARE_ROLES` already draw.
_LOOP_ORIENT_ROLES = frozenset({"decouple", "boot", "bulk"})

# A trial must not buy enclosed area with the 1-D pin→cap run the other tiers
# grade — that is the Goodhart trade SR-1319 warns about, and on tps56a37 the
# area-optimal rotation pays 18.8 % of the placement inductance for it. Allow
# only measurement-grade slack (tps56a37's genuine win costs 0.43 %).
_LOOP_ORIENT_PLC_TOL_PCT = 1.0


def _quad_abs_area(pts) -> float:
    """The grader's T2b enclosed-loop area (``recipes.grader._loop_area_mm2``),
    inlined so the placer needs no grader import: fan-triangulated from ``pts[0]``
    with **absolute** triangle areas.

    Deliberately not a shoelace. Shoelace lets a self-intersecting ("bowtie")
    loop cancel to a small area, so a REVERSED cap — power pad near the IC ground
    pin and vice-versa — would score *better*; that is the Goodhart hole the
    metric exists to close. A placer optimising the shoelace here would walk
    straight into it: on tps56a37 the shoelace makes the reversed arm look 4.3 %
    BETTER than the correctly-oriented one."""
    return sum(abs((pts[i][0] - pts[0][0]) * (pts[i + 1][1] - pts[0][1])
                   - (pts[i + 1][0] - pts[0][0]) * (pts[i][1] - pts[0][1])) / 2.0
               for i in range(1, len(pts) - 1))


def _quad_perimeter(pts) -> float:
    return sum(math.dist(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts)))

