"""Phase 17 escapes: the ground-via ring, a clear escape route, SW-node and wide-net escapes.

Split out of :mod:`hot_loop` (SR-1685); re-exported there.
"""
from __future__ import annotations

import itertools
from pathlib import Path

from silkrein.analysis.analysis.pdn import _parse_at, _parse_pads
from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import pad_rect_of
from silkrein.parts.authoring.pcb.pad_offsets import copper_pads
from silkrein.route.autorouter.dsn_si import FixedWire

from .escape_clearance import EscapeGuard, ordinate_offsets

# --- Phase 17 return vias --------------------------------------------------
#
# The datasheet wants each cap's ground terminal "via'd straight down to the
# all-GND inner layer" — a low-inductance return right at the pad, not a lateral
# detour to a stitch-via grid. This drops one GND via on each ``gnd_stitch``
# companion's ground pad. Pad positions come from the (now pcbnew-correct) pad
# parser; the via shares the pad's net, so it just bridges the F.Cu GND pad to
# the GND pour. DRC-validated when a ``cli`` is given (a via that introduces a
# clearance/short — e.g. on a part too cramped — is dropped).


def _ground_via_ring(center, n: int, pitch_mm: float) -> "list[tuple[float, float]]":
    """Candidate via positions packed at a cap's ground pad: the pad centre first,
    then an axis + diagonal ring at ``pitch_mm`` (>= the via hole-to-hole pitch, so
    the kept set never self-conflicts) and the axis points of a second ring. The
    pool is over-generated (well past ``n``) so the DRC filter — which drops the
    offsets that clip the cap's other pad / its neighbours — still has enough clean
    options to reach ``n`` in a cramped spot; the caller caps each cap at ``n``
    survivors, centre-first. Centre-first ⇒ the n==1 path is byte-identical."""
    cx, cy = center
    out = [(cx, cy)]
    diag = [(1, 1), (1, -1), (-1, 1), (-1, -1)]
    axis = [(1, 0), (0, 1), (-1, 0), (0, -1)]
    r = pitch_mm
    # ring 1: all 8 directions at the safe pitch (axis dist r, diagonal dist ~1.41r)
    for dx, dy in axis + diag:
        out.append((cx + dx * r, cy + dy * r))
    # ring 2: axis points only at 2r (diagonals at 2r fall outside the 1.5 mm
    # per-cap count radius, so they would not help the gate)
    for dx, dy in axis:
        out.append((cx + dx * 2.0 * r, cy + dy * 2.0 * r))
    return out


def _clear_escape_route(cat, pad_net, ic_ref, sw_pin, sw_net, frot, origin,
                        sw_c, sw_half, ind_xy, ic_world, *,
                        width_mm, inset_mm, edge_clear_mm, board_obst=()):
    """SR-1463 — the escape dogleg, verified against every foreign pad it can hit.

    Returns the 3-point run, or ``None`` when no candidate clears. Obstacles are
    every pad NOT on the SW net, thermal / no-net pads included: unnetted copper
    is still copper, and running over it is a clearance error even where it is
    not a net short.

    ``board_obst`` carries the pads of every OTHER footprint, as world-frame
    ``(cx, cy, half_x, half_y)``. Checking only the IC's own pads was the first
    version of this guard and it is not enough — the run TERMINATES on the
    inductor, so the inductor's other pad is the one obstacle it is most likely
    to cross, and it is not an IC pad. On tps546c23 that is exactly what
    happened: with the corner-pad overlap fixed (the same issue's other half) a
    candidate cleared all 40 IC pads, got stamped, and ran the length of L1
    straight through its VOUT pad — two shorts and two mask bridges, in the
    function whose stated job is to refuse precisely that.

    The predecessor had no clearance rule at all — it biased away from the single
    nearest pad by ``|dy|`` and stamped whatever that produced, which on the
    checked-in ``good_placement_wip`` board lays SW at y = 94.790 straight
    through VIN pad 25 (y = 94.790) and clips the 3.3 x 5.3 thermal pad. The
    first candidate here is that historical pose, so a board whose old run
    already cleared keeps it byte-identical; later candidates step off the pad
    edge in half-margin increments, both sides."""
    from ..pcb import footprint_geom as geom

    fx, fy = origin
    cxw, cyw = sw_c
    hw, hh = sw_half
    obst = []
    # SR-3561: an obstacle is the pad's COPPER — a drill ``(offset …)`` moves it
    # off the pad's position, as ``board_obst`` already reads the other parts'
    for (num, (px, py), (pw, ph)) in copper_pads(cat):
        if str(num) == sw_pin or pad_net.get((ic_ref, str(num))) == sw_net:
            continue
        rx, ry = geom._rotate2(px, py, frot)
        hx = hy = 0.0
        for sx in (-pw / 2, pw / 2):
            for sy in (-ph / 2, ph / 2):
                qx, qy = geom._rotate2(sx, sy, frot)
                hx, hy = max(hx, abs(qx)), max(hy, abs(qy))
        obst.append((fx + rx, fy + ry, hx, hy))
    obst.extend(board_obst)

    dx, dy = ind_xy[0] - cxw, ind_xy[1] - cyw
    horiz = abs(dx) >= abs(dy)
    axis = 1 if horiz else 0
    ref = cyw if horiz else cxw
    near = min((xy for (n, xy) in ic_world.items() if n != sw_pin),
               key=lambda q: abs(q[axis] - ref), default=None)
    first = -1.0 if (near and near[axis] > ref) else 1.0
    margin = width_mm / 2.0 + edge_clear_mm
    base = max(hh if horiz else hw, 0.0) - edge_clear_mm

    for k in range(9):
        for sd in (first, -first):
            off = max(base + k * margin, 0.0)
            if horiz:
                sx = cxw + (1.0 if dx > 0 else -1.0) * (hw - inset_mm)
                cand = [(sx, cyw + sd * off), (ind_xy[0], cyw + sd * off), ind_xy]
            else:
                sy = cyw + (1.0 if dy > 0 else -1.0) * (hh - inset_mm)
                cand = [(cxw + sd * off, sy), (cxw + sd * off, ind_xy[1]), ind_xy]
            clear = True
            for a, b in itertools.pairwise(cand):
                lo_x, hi_x = min(a[0], b[0]), max(a[0], b[0])
                lo_y, hi_y = min(a[1], b[1]), max(a[1], b[1])
                if any(lo_x - margin <= cx + hx and cx - hx <= hi_x + margin
                       and lo_y - margin <= cy + hy and cy - hy <= hi_y + margin
                       for (cx, cy, hx, hy) in obst):
                    clear = False
                    break
            if clear:
                return cand
    return None


def generate_sw_escape(
    bound,
    circuit,
    pcb_path: "str | Path",
    *,
    width_mm: float = 0.4,
    layer: str = "F.Cu",
    inset_mm: float = 0.12,
    edge_clear_mm: float = 0.18,
    wire_type: str = "fix",
) -> "list[FixedWire]":
    """Phase 19 D4 — a fixed switch-node escape from the IC's **wide SW pad** to
    the inductor, so SW routes to floor 0 (DRC-clean).

    On a fine-pitch boost the SW pin is the datasheet's wide switch pad; a plain
    autoroute leaves a fragment (floor 1) because a full-width SW trace can't
    escape between the SW pad's neighbours — a 0.4 mm trace sandwiched between the
    GND + VOUT pins is 0-clearance. This leaves the SW pad on the **edge facing
    the inductor** (off the congested pin row) and doglegs to the inductor's SW
    pad, running on the pad's far side from the nearest other-net IC pad (here VIN,
    just south) so it clears it. Stamp it BEFORE routing so FR routes the rest
    around the fixed copper (and it lands on the final board) — the same FixedWire
    contract as the hot-loop wiring.

    Scope: the wide-SW-pad escape with the inductor roughly off one pad edge
    (the boost/Fig-39 topology). Returns a one-element list, or ``[]`` (graceful —
    the FR floor-1 result holds) when the SW pad / inductor pad can't be resolved.
    """
    from ..pcb import footprint_geom as geom

    ind = next((bc for bc in bound.companions
                if bc.net_role == "SW" and bc.role == "inductor"), None)
    if ind is None or ind.ic_pin is None:
        return []
    ic_ref, sw_pin, sw_net, ind_ref = (bound.ic_ref, str(ind.ic_pin),
                                       ind.net, ind.ref)
    ind_pin = next((str(p) for n in circuit.nets if n.name == sw_net
                    for (r, p) in n.nodes if r == ind_ref), None)
    if ind_pin is None:
        return []

    _doc = sexpr.load(pcb_path)
    pads = _parse_pads(_doc)
    ic_world = {n: p.world_at for (r, n), p in pads.items() if r == ic_ref}
    ind_pad = pads.get((ind_ref, ind_pin))
    ic_part = next((p for p in circuit.parts if p.ref == ic_ref), None)
    if not ic_world or ind_pad is None or ic_part is None:
        return []
    ind_xy = ind_pad.world_at
    cat = geom.catalog_entry(ic_part)   # the stored frame on either side (SR-3506)
    # the pad the run leaves, on its copper (SR-3561); the IC origin below is
    # found from pad POSITIONS, which is what ``ic_world`` holds
    sw_rects = [(lx, ly, lw, lh) for (num, (lx, ly), (lw, lh)) in copper_pads(cat)
                if str(num) == sw_pin]
    if not sw_rects:
        return []
    lx, ly, lw, lh = max(sw_rects, key=lambda r: r[2] * r[3])   # the wide pad
    frot = ic_part.rotation_deg

    # IC origin from any resolvable non-SW pad: world = origin + R(frot)·local
    fx = fy = None
    for (num, (px, py), _s) in cat["pads"]:
        if str(num) != sw_pin and str(num) in ic_world:
            rwx, rwy = geom._rotate2(px, py, frot)
            fx, fy = ic_world[str(num)][0] - rwx, ic_world[str(num)][1] - rwy
            break
    if fx is None:
        return []
    cxw, cyw = geom._rotate2(lx, ly, frot)
    cxw, cyw = fx + cxw, fy + cyw
    # rotated rect half-extents (corner walk — robust at any frot)
    hw = hh = 0.0
    for sx in (-lw / 2, lw / 2):
        for sy in (-lh / 2, lh / 2):
            rx, ry = geom._rotate2(sx, sy, frot)
            hw, hh = max(hw, abs(rx)), max(hh, abs(ry))

    _pad_net = {(r, str(pd)): n.name for n in circuit.nets for (r, pd) in n.nodes}
    # Every OTHER footprint's foreign-net copper, in the world frame. These
    # pads are read off the BOARD FILE, where a pad's angle is absolute — the
    # footprint's rotation is already in it (SR-3442: adding it again exchanged
    # the width and height of every pad on a quarter-turned footprint). The IC
    # pads above come from the catalog instead, where the size is footprint-
    # local and ``frot`` is what turns it.
    board_obst = []
    for (ref, num), pad in pads.items():
        if ref == ic_ref:
            continue                       # covered from the catalog above
        if _pad_net.get((ref, str(num))) == sw_net:
            continue                       # same net — the run may land on it
        pw, ph = getattr(pad, "size_mm", None) or (0.0, 0.0)
        if not (pw and ph):
            continue
        # SR-3503: centred on the pad's SHAPE — a drill offset moves the copper
        # off ``world_at``
        rect = pad_rect_of(pad)
        hx, hy = rect.aabb_half()
        board_obst.append((rect.cx, rect.cy, hx, hy))

    _clear_pts = _clear_escape_route(
        cat, _pad_net, ic_ref, sw_pin, sw_net, frot, (fx, fy), (cxw, cyw),
        (hw, hh), ind_xy, ic_world, width_mm=width_mm, inset_mm=inset_mm,
        edge_clear_mm=edge_clear_mm, board_obst=board_obst)

    # SR-1463 — REFUSE rather than stamp a stub that shorts. Verified against
    # every pad on the board, not just the IC's: the run ends ON the inductor,
    # so the inductor's other pad is the likeliest thing it crosses.
    #
    # This function's scope is stated above: "the inductor roughly off one pad
    # edge (the boost/Fig-39 topology)". tps546c23 is not that board — its
    # inductor sits across the package, so the 3-point dogleg has to cross the
    # 3.3 x 5.3 thermal pad AND the far pin column, and no run ordinate clears
    # both (18 candidates tried: both sides x nine offsets, every one blocked).
    # The old code had no clearance test at all — it biased away from the single
    # nearest pad by |dy| and stamped whatever that gave. On the checked-in
    # good_placement_wip board that lays SW at y = 94.790 straight through VIN
    # pad 25 (y = 94.790) and clips the thermal pad.
    #
    # Returning [] is this function's own documented graceful path ("or [] …
    # when the SW pad / inductor pad can't be resolved"), and it is strictly
    # better than a wrong stub: Freerouting then routes SW itself, as it does on
    # every board that gets no escape. A stub that shorts is worse than no stub —
    # it ships a shorted board AND it silently poisons every residual measured
    # on top of it.
    return ([] if _clear_pts is None else
            [FixedWire(net=sw_net, layer=layer, width_mm=width_mm,
                       points=_clear_pts, wire_type=wire_type)])


def generate_wide_net_escapes(
    bound,
    circuit,
    pcb_path: "str | Path",
    *,
    layer: str = "F.Cu",
    inset_mm: float = 0.12,
    edge_clear_mm: float = 0.18,
    wire_type: str = "fix",
    cli=None,
    refused: list[dict] | None = None,
) -> "list[FixedWire]":
    """Mode-B routing remediation — a fixed escape from each recipe **wide net's**
    IC pad to its nearest companion, so Freerouting can finish the wide power
    nets it otherwise leaves at 0 segments on a fine-pitch package.

    Generalizes :func:`generate_sw_escape` (SW→inductor) to every ``wide_nets``
    role: a full-width VOUT/SW/… trace can't escape between the wide pad's
    neighbours (0-clearance), so FR refuses it. This leaves the wide pad on the
    **edge facing the target companion** (off the congested pin row) and doglegs
    to the nearest companion pad on that net, biasing the run to the pad side away
    from the closest other-net IC pad. Stamped PRE-route — pre-stamped copper
    survives the SES round trip and FR routes the rest around it. Each stub is
    stamped at the wide net's ``width_mm`` (so the route lands at the recipe width).

    #617: a run is checked against every other net's pad, the escapes already
    placed here and the rule areas that bar tracks. It moves across its own pad
    until it is clear; a net with no clear run gets no escape, and ``refused``
    (when given) gains ``{"net", "blocked_by"}``. The router then routes that net
    itself, or a pour carries it.

    Returns one :class:`FixedWire` per escape placed; nets whose pad/target
    can't be resolved are skipped (graceful — the FR residual for them holds).
    ``cli`` is accepted for call-site symmetry with the other recipe stampers and
    is unused: the check reads the board file.
    """
    from ..pcb import footprint_geom as geom

    ic_ref = bound.ic_ref
    _doc = sexpr.load(pcb_path)
    pads = _parse_pads(_doc)
    _fp_rot = {}
    for _fp in sexpr.find_all(_doc, "footprint"):
        _r = next((str(pr[2]) for pr in sexpr.find_all(_fp, "property")
                   if len(pr) >= 3 and str(pr[1]) == "Reference"), None)
        if _r is not None:
            _fp_rot[_r] = _parse_at(_fp)[2]
    ic_world = {n: p.world_at for (r, n), p in pads.items() if r == ic_ref}
    ic_part = next((p for p in circuit.parts if p.ref == ic_ref), None)
    if not ic_world or ic_part is None:
        return []
    cat = geom.catalog_entry(ic_part)   # the stored frame on either side (SR-3506)
    frot = ic_part.rotation_deg

    guard = EscapeGuard(_doc, circuit, layer=layer, clearance_mm=edge_clear_mm)
    out: list[FixedWire] = []
    for wide, net in bound.wide_nets:
        # F.Cu escape only fires for nets carrying an explicit ``width_mm`` — the
        # top-side power rails (tps25810 IN1/OUT, tps61235 SW/VOUT) that FR must
        # thread out across F.Cu. Wide nets with ``width_mm=None`` are the
        # inner-link / current-derived rails (bq25622, adp5052) that route DOWN to
        # inner copper via ``generate_inner_links`` / ``generate_wide_net_vias``,
        # NOT out across F.Cu. An F.Cu dogleg for them lays unwanted top-side
        # copper and would stamp at no width (``float(None)`` crashes the stamp).
        # Skip them so the escape generalizes cleanly (no-op) across the corpus;
        # their FR residual is carried by the inner-link path.
        if wide.width_mm is None:
            continue
        comps = [c for c in bound.companions
                 if c.net_role == wide.net_role and c.ic_pin is not None]
        if not comps:
            continue
        ic_pin = str(comps[0].ic_pin)
        if ic_pin not in ic_world:
            continue
        rects = [(lx, ly, lw, lh) for (num, (lx, ly), (lw, lh)) in copper_pads(cat)
                 if str(num) == ic_pin]     # on its copper (SR-3561)
        if not rects:
            continue
        lx, ly, lw, lh = max(rects, key=lambda r: r[2] * r[3])   # the wide pad
        # IC origin from any resolvable non-target pad: world = origin + R(frot)·local
        fx = fy = None
        for (num, (px, py), _s) in cat["pads"]:
            if str(num) != ic_pin and str(num) in ic_world:
                rwx, rwy = geom._rotate2(px, py, frot)
                fx, fy = ic_world[str(num)][0] - rwx, ic_world[str(num)][1] - rwy
                break
        if fx is None:
            continue
        cxw, cyw = geom._rotate2(lx, ly, frot)
        cxw, cyw = fx + cxw, fy + cyw
        hw = hh = 0.0
        for sx in (-lw / 2, lw / 2):
            for sy in (-lh / 2, lh / 2):
                rx, ry = geom._rotate2(sx, sy, frot)
                hw, hh = max(hw, abs(rx)), max(hh, abs(ry))
        # nearest companion pad on this net (across all companions of the role)
        targets = []
        for c in comps:
            tp_pin = next((str(p) for n in circuit.nets if n.name == net
                           for (r, p) in n.nodes if r == c.ref), None)
            tp = pads.get((c.ref, tp_pin)) if tp_pin else None
            if tp:
                targets.append(tp.world_at)
        if not targets:
            continue
        tgt = min(targets, key=lambda t: (t[0] - cxw) ** 2 + (t[1] - cyw) ** 2)
        others = [xy for (n, xy) in ic_world.items() if n != ic_pin]
        dx, dy = tgt[0] - cxw, tgt[1] - cyw
        horiz = abs(dx) >= abs(dy)                   # leave by the E/W or N/S edge
        axis, across = (1, hh) if horiz else (0, hw)
        at = cyw if horiz else cxw
        near = min(others, key=lambda p: abs(p[axis] - at), default=None)
        first = -1.0 if (near and near[axis] > at) else 1.0
        start = (cxw + (1.0 if dx > 0 else -1.0) * (hw - inset_mm) if horiz
                 else cyw + (1.0 if dy > 0 else -1.0) * (hh - inset_mm))
        runs = [[(start, at + off), (tgt[0], at + off), tgt] if horiz
                else [(at + off, start), (at + off, tgt[1]), tgt]
                for off in ordinate_offsets(across, edge_clear_mm, first)]
        blocked = [guard.blocker(run, net, wide.width_mm) for run in runs]
        if None not in blocked:
            if refused is not None:
                refused.append({"net": net, "blocked_by": blocked[0]})
            continue
        pts = runs[blocked.index(None)]
        guard.add(pts, net, wide.width_mm)
        out.append(FixedWire(net=net, layer=layer, width_mm=wide.width_mm,
                             points=pts, wire_type=wire_type))
    return out
