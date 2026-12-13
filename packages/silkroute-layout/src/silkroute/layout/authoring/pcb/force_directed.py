"""Phase 15 idea C: force-directed global placement with density spreading.

The deterministic cascade (``board_placer``) is a *constructive* heuristic —
cluster by ``subsystem``, shelf-pack, order left→right by signal flow. It packs
locally well but its *global* arrangement is fixed by the heuristic, and the
Pass-G refine that follows only makes *local* 0.5 mm moves, so it cannot globally
rearrange a board (the solar_charger limitation: a crowded 115-part board is
beyond the local hill-climb's reach).

This module is the global alternative: relax the placement under physical forces
to equilibrium, exactly as analytic VLSI placers do.

- **Attractive (springs).** Each net pulls its parts toward the net's pad
  centroid — the gradient of a star-model quadratic wirelength. Weighted
  ``1/(degree-1)`` so a 50-pad power net doesn't drag the whole board to its
  centroid. This is the wirelength force (the validated *length* term).
- **Repulsive (density spreading).** Each pair of parts whose
  routing-channel-inflated courtyards overlap pushes apart along the
  smaller-overlap axis — the spreading force that stops the springs collapsing
  the board to a point (the 14c "compression erodes routability" failure made an
  explicit force). The channel inflation *is* the routability clearance, so
  equilibrium leaves a routable gap between every neighbour.

Slice-1 refuted RUDY as a routability predictor, so the spreading force is the
**pad/courtyard clearance** gradient (the validated signal), not a RUDY field.
Connected parts cluster for free (idea D emerges), so this needs no
``subsystem`` hint.

Output is an *initial* placement that feeds the cascade's legalize + Pass-G
refine. Deterministic (grid init, no RNG). Connectors stay pinned to the left
edge. Units are millimetres.
"""
from __future__ import annotations

import math

from . import footprint_geom as geom


def _grid_init(interior, half, gap_mm, flow_rank=None):
    """Deterministic grid layout of interior parts, packed roughly square.
    Parts sorted by ``(subsystem, ref)`` so a cluster starts contiguous (helps
    the springs converge). Returns ``{ref: (x, y)}`` part centres.

    ``flow_rank`` (SR-1015) is the derived power-flow rank per ref
    (:mod:`kicad_mcp.authoring.pcb.power_flow`, 0 = input rail, 1 = output
    rail). When given, it becomes the PRIMARY sort key, so the grid seed runs
    upstream→downstream in reading order and the relaxation starts in the
    flow-aligned basin instead of an alphabetical one. The relaxation is a
    non-convex energy minimisation — the seed picks the basin, which is exactly
    the "anchor points extracted from the power circuit flow" role in
    Tsou et al. stage 2. ``None`` / empty ⇒ the historical ``(subsystem, ref)``
    order, byte-identical."""
    if flow_rank:
        order = sorted(interior, key=lambda p: (flow_rank.get(p.ref, 0.5),
                                                p.subsystem or p.role or "~",
                                                p.ref))
    else:
        order = sorted(interior, key=lambda p: (p.subsystem or p.role or "~", p.ref))
    if not order:
        return {}
    cell_w = max(2 * half[p.ref][0] for p in order) + gap_mm
    cell_h = max(2 * half[p.ref][1] for p in order) + gap_mm
    n = len(order)
    cols = max(1, round(math.sqrt(n)))
    pos = {}
    for k, p in enumerate(order):
        col, row = k % cols, k // cols
        pos[p.ref] = (col * cell_w + cell_w / 2.0, row * cell_h + cell_h / 2.0)
    return pos


def force_directed_layout(circuit, cfg, half, rotations, *, fixed_positions=None,
                          offsets=None, seed_centre=None):
    """Force-directed global placement → ``(positions, report)``.

    ``half[ref]`` are the routing-channel-inflated courtyard half-extents (the
    same ones the cascade packs against, so equilibrium spacing matches).
    ``rotations`` are fixed during the relaxation (rotation is idea B).
    Connectors are pinned to a left-edge column and act as fixed repellers /
    spring anchors. Pure and deterministic — the repulsion band is
    ``cfg.fd_clearance_mm`` (the slice-4 P2 adaptive escalation lives in
    ``board_placer.place_board``, which re-relaxes at growing clearances and
    judges each against the authoritative *post-legalize* courtyard overlaps).

    ``fixed_positions`` (Phase 16 A1) maps user-locked refs → ``(x, y)`` board
    coords. Those refs are seeded at their locked pose and pinned exactly like
    connectors (fixed repellers / spring anchors that never move); a locked
    connector keeps its lock instead of the auto left-edge column. ``None`` ⇒
    only connectors are pinned (byte-identical to the pre-16 relaxation).

    ``offsets`` (SR-1804) maps a ref whose courtyard is NOT centred on its
    footprint origin (pin-1-origin headers, DIPs, axial THT) to the courtyard
    centre's offset from that origin; ``half[ref]`` is then the box's true
    half-size. ``positions`` stay footprint origins throughout (the springs
    read pad positions from them); the grid seed, the connector column and the
    repulsion work on the courtyard centre ``position + offset``.

    ``seed_centre`` (SR-1914) centres the interior's grid seed on that board point
    instead of leaving it at the origin — for a caller that pinned the
    connectors around a region (``fixed_positions``) and needs the relaxation to
    start INSIDE it, not on top of the strip along its top-left. ``None`` ⇒ the
    historical origin-anchored seed, byte-identical."""
    fixed_positions = dict(fixed_positions or {})
    offsets = offsets or {}

    def _off(ref):
        return offsets.get(ref, (0.0, 0.0))

    parts = list(circuit.parts)
    by_ref = {p.ref: p for p in parts}
    # A user-locked connector is anchored by its lock, not the left-edge column.
    connectors = [p for p in parts
                  if p.role == "connector" and p.ref not in fixed_positions]
    interior = [p for p in parts
                if p.role != "connector" and p.ref not in fixed_positions]
    movable = [p.ref for p in interior]
    nets = circuit.nets or []

    gap = cfg.cluster_gap_mm
    # SR-1015: the same opt-in knob that selects the cascade's power-flow shelf
    # order also orders the FD grid seed, so ``pack_order="power_flow"`` means
    # one thing on both placement strategies. Off by default (``"height"``).
    flow_rank: dict = {}
    if getattr(cfg, "pack_order", "height") == "power_flow":
        from .power_flow import power_flow_rank
        flow_rank = power_flow_rank(circuit)
    positions = _grid_init(interior, half, gap, flow_rank)
    if seed_centre is not None and positions:
        gx0 = min(positions[r][0] - half[r][0] for r in positions)
        gx1 = max(positions[r][0] + half[r][0] for r in positions)
        gy0 = min(positions[r][1] - half[r][1] for r in positions)
        gy1 = max(positions[r][1] + half[r][1] for r in positions)
        sx, sy = seed_centre[0] - (gx0 + gx1) / 2.0, seed_centre[1] - (gy0 + gy1) / 2.0
        positions = {r: (x + sx, y + sy) for r, (x, y) in positions.items()}
    for ref in offsets:            # the grid seeds courtyard centres
        if ref in positions:
            positions[ref] = (positions[ref][0] - offsets[ref][0],
                              positions[ref][1] - offsets[ref][1])

    # Seed user-locked parts at their pinned board coords (fixed anchors).
    for ref, pos in fixed_positions.items():
        positions[ref] = pos

    # Connectors pinned to a left-edge column (mirrors cascade step A), to the
    # left of the interior block so they anchor the layout.
    cy = 0.0
    min_x = min((positions[r][0] + _off(r)[0] - half[r][0] for r in movable),
                default=0.0)
    for c in connectors:
        chw, chh = half[c.ref]
        cox, coy = _off(c.ref)
        positions[c.ref] = (min_x - cfg.inter_cluster_gap_mm - chw - cox,
                            cy + chh - coy)
        cy += 2 * chh + cfg.cluster_gap_mm
    pinned = frozenset(c.ref for c in connectors) | frozenset(fixed_positions)

    if not movable:
        return positions, {"enabled": True, "iters": 0, "note": "no movable parts"}

    def pad_world(ref):
        return geom.pad_world_positions(
            by_ref[ref], at=positions[ref], rot_deg=rotations.get(ref, by_ref[ref].rotation_deg))

    temp = cfg.fd_init_temp_mm
    moved_last = 0.0
    it = 0
    for it in range(cfg.fd_iters):
        force: dict[str, list[float]] = {r: [0.0, 0.0] for r in movable}

        # --- attractive: per-net spring toward the net's pad centroid ---
        pad_cache: dict[str, dict] = {}
        for net in nets:
            nodes = net.nodes
            deg = len(nodes)
            if deg < 2:
                continue
            xs = ys = 0.0
            cnt = 0
            coords: list[tuple[str, float, float]] = []
            for (ref, pad) in nodes:
                if ref not in positions:
                    continue
                pw = pad_cache.get(ref)
                if pw is None:
                    pw = pad_world(ref) if ref in by_ref else {}
                    pad_cache[ref] = pw
                p = pw.get(str(pad))
                if p is None:
                    continue
                xs += p[0]; ys += p[1]; cnt += 1
                coords.append((ref, p[0], p[1]))
            if cnt < 2:
                continue
            cx, cy2 = xs / cnt, ys / cnt
            w = cfg.fd_attract / (deg - 1)
            for (ref, px, py) in coords:
                if ref in force:
                    force[ref][0] += w * (cx - px)
                    force[ref][1] += w * (cy2 - py)

        # --- repulsive: courtyard proximity (incl. channel + clearance band)
        # pushes apart. The ``fd_clearance_mm`` band makes the repulsion act
        # *before* courtyards touch, so the springs can't pack parts to
        # courtyard-contact under heavy connectivity (the scale failure: on a
        # 47-part board the accumulated spring pull overwhelmed contact-only
        # repulsion and collapsed gap_min to 0.27 mm). ---
        m = cfg.fd_clearance_mm
        # Connectors and user-locked parts are fixed repellers: they appear in
        # the pair sweep so movable parts spread off them, but they are not in
        # ``force`` so they never move (the ``if a in force`` guards skip them).
        allrefs = movable + [c.ref for c in connectors] + list(fixed_positions)
        for i in range(len(allrefs)):
            a = allrefs[i]
            ax, ay = positions[a]; ahw, ahh = half[a]
            if a in offsets:
                ax, ay = ax + offsets[a][0], ay + offsets[a][1]
            for j in range(i + 1, len(allrefs)):
                b = allrefs[j]
                bx, by = positions[b]; bhw, bhh = half[b]
                if b in offsets:
                    bx, by = bx + offsets[b][0], by + offsets[b][1]
                dx, dy = ax - bx, ay - by
                ox = (ahw + bhw + m) - abs(dx)
                oy = (ahh + bhh + m) - abs(dy)
                if ox <= 0.0 or oy <= 0.0:
                    continue  # courtyards clear
                # push along the smaller-overlap axis (cheaper escape)
                if ox <= oy:
                    s = cfg.fd_repel * ox * (1.0 if dx >= 0 else -1.0)
                    if a in force: force[a][0] += s
                    if b in force: force[b][0] -= s
                else:
                    s = cfg.fd_repel * oy * (1.0 if dy >= 0 else -1.0)
                    if a in force: force[a][1] += s
                    if b in force: force[b][1] -= s

        # --- integrate with cooling + per-step clamp ---
        moved_last = 0.0
        for r in movable:
            fx, fy = force[r]
            mag = math.hypot(fx, fy)
            if mag < 1e-9:
                continue
            step = min(mag, temp)
            nx = positions[r][0] + fx / mag * step
            ny = positions[r][1] + fy / mag * step
            moved_last = max(moved_last, step)
            positions[r] = (nx, ny)
        temp *= cfg.fd_cooling
        if moved_last < cfg.fd_tol_mm:
            break

    report = {"enabled": True, "iters": it + 1, "final_step_mm": round(moved_last, 4),
              "init": "grid+power_flow" if flow_rank else "grid",
              "pinned": sorted(pinned)}
    return positions, report
