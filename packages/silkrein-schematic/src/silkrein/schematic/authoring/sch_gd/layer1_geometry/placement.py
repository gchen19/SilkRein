"""Constrained placement (migration Step 6) — pure-Python IPSep-CoLa.

Engine decision (Open Q 4): a pure-Python re-implementation of IPSep-CoLa's
separation-constraint layout — no new runtime dependency, OSS-license-clean.
(cola.js / ELK / OGDF were the alternatives; OGDF is GPL.)

The core, ``solve_layout``, is the IPSep-CoLa essence: alternate a force/stress
step (springs pull net-connected parts toward an ideal separation) with a
PROJECTION onto hard separation constraints. Two projection passes:

  - flow / grouping — ``SepConstraint``s from the ``LayoutPlan`` (e.g. "VCC.y is
    above its consumer", signal L→R). Enforced as ``b[axis] - a[axis] >= gap``.
    This is what encodes supply-up / ground-down WITHOUT an HPWL-style objective
    pulling everything tight.
  - non-overlap — keep body boxes from overlapping (push apart on the axis of
    least penetration). This is the anti-compaction mechanism: parts repel to a
    readable separation instead of packing to a clearance halo.

``solve_layout`` is pure and unit-testable; ``place_residual`` is the thin
adapter that assembles solver inputs from the graph + plan + already-placed
template geometry (the catalog-driven body-size extraction is pipeline glue,
flagged TODO(step8)).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Optional

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position

# Phase 2: band-seed + the pin_anchor / stat_fanout placement levers moved here
# from glue.py. Their leaf helpers come from sch_gd/_util.py; the indicator-motif
# trigger lives in layer3_judgment.detectors and the 2-pin orient helper in orient.
from .._util import _GRID_MM, _lib_id, _pad_on_net, _snap_grid
from ..diagnostics import Diagnostics
from ..ir import AlignConstraint, Axis, Geometry, LayoutPlan, NetGraph, SepConstraint
from ..layer3_judgment.detectors import _detect_indicator_motif
from .orient import _orient_two_pin

_XY = tuple[float, float]


@dataclass
class PlaceNode:
    """A node for the placement solver. ``half`` is the body half-extent
    (half-width, half-height) used for non-overlap; ``fixed`` pins the node
    (e.g. a template-placed part or an edit-preserved position)."""

    pos: _XY
    half: tuple[float, float] = (2.5, 2.5)
    fixed: bool = False


def solve_layout(
    nodes: dict[str, PlaceNode],
    edges: list[tuple[str, str, float]],
    sep_constraints: list[SepConstraint],
    *,
    iters: int = 300,
    ideal_mm: float = 25.4,
    k_spring: float = 0.10,
    overlap_pad_mm: float = 2.54,
    settle_iters: int = 80,
    align_constraints: list[AlignConstraint] | None = None,
    rigid: list[tuple] | None = None,
    diag: Optional[Diagnostics] = None,
) -> dict[str, _XY]:
    """Place ``nodes`` honoring separation constraints; return ``{ref: (x, y)}``.

    ``edges`` are ``(a, b, weight)`` — or ``(a, b, weight, ideal)`` to override
    the global ``ideal_mm`` for that spring (e.g. a SHORT ideal that pulls a
    decoupling cap flush against its consumer IC; non-overlap then keeps it just
    outside the body). ``sep_constraints`` are hard flow/grouping constraints
    (only ref↔ref ones are enforced here; net-anchored ones are skipped until the
    net representative is modeled). ``overlap_pad_mm`` is the readable gap kept
    between body boxes — the anti-compaction target.

    ``rigid`` (SR-1556, the spec ``draw`` ``place`` entry) is a list of
    ``(follower, leader, rule)`` projected after every other constraint, so a
    placed part is an obstacle the solve fills AROUND rather than a post-solve
    correction. ``leader`` a ref: the follower rides at ``leader + rule``
    (``rule`` = ``(dx, dy)``); the chain of references forms one RIGID body
    that the forces on all of its members move together (see
    ``_project_rigid``), and pairs inside a body are exempt from non-overlap
    (their gap is the author's, and pushing one member off another that then
    re-seats would chase forever). ``leader`` ``None``: ``rule`` =
    ``(side, gap_mm)`` holds the follower beyond the extreme of every other
    node on that side of the sheet, free along the other axis. ``None``/empty
    ⇒ byte-identical.
    """
    pos: dict[str, list[float]] = {r: [n.pos[0], n.pos[1]] for r, n in nodes.items()}
    refs = list(nodes)
    seed: dict[str, _XY] = {r: (n.pos[0], n.pos[1]) for r, n in nodes.items()}
    rigid = [t for t in (rigid or ()) if t[0] in pos and (t[1] is None or t[1] in pos)]
    # SR-1579: the bodies, plus sheet-edge lines FROZEN at the seeds — a target
    # recomputed from the live population is one the constrained body can move,
    # and it diverges.
    groups, sheet_targets = _rigid_plan(rigid, pos, nodes, overlap_pad_mm)
    exempt = frozenset(frozenset((a, b))
                       for root, members in groups.items()
                       for a in [root] + [m for m, _o in members]
                       for b in [m for m, _o in members] if a != b)

    for _ in range(iters):
        # 1. Attractive spring step toward the ideal separation.
        disp: dict[str, list[float]] = {r: [0.0, 0.0] for r in refs}
        for edge in edges:
            a, b, w = edge[0], edge[1], edge[2]
            e_ideal = edge[3] if len(edge) > 3 else ideal_mm
            if a not in pos or b not in pos:
                continue
            dx = pos[b][0] - pos[a][0]
            dy = pos[b][1] - pos[a][1]
            d = math.hypot(dx, dy) or 1e-6
            f = k_spring * w * (d - e_ideal) / d
            disp[a][0] += f * dx
            disp[a][1] += f * dy
            disp[b][0] -= f * dx
            disp[b][1] -= f * dy
        for r in refs:
            if not nodes[r].fixed:
                pos[r][0] += disp[r][0]
                pos[r][1] += disp[r][1]

        # 2. Project hard separation constraints (flow / grouping).
        _project_separations(pos, nodes, sep_constraints)
        # 2b. Project equality (row/column) constraints (SR-831).
        _project_alignment(pos, nodes, align_constraints)
        # 3. Project non-overlap (anti-compaction). The 3-argument call is the
        # one every caller has always made, and SR-829's census MONKEYPATCHES a
        # ``patched(pos, nodes, pad)`` over this name — passing ``exempt``
        # unconditionally is a TypeError there (measured: 5 CI reds). So the
        # 4th argument goes only where a ``place`` entry actually made one.
        if exempt:
            _project_nonoverlap(pos, nodes, overlap_pad_mm, exempt)
        else:
            _project_nonoverlap(pos, nodes, overlap_pad_mm)
        # 3b. Re-seat rigidly placed parts (SR-1556) on their leader / sheet edge.
        if rigid:
            _project_rigid(pos, nodes, groups, sheet_targets)

        # 4. Divergence guard (SR-195). Explicit-Euler springs are unbounded at
        # large N / large body half-extents (the 160-part kit board, the 120-pin
        # interf_u synthesized symbol): positions blow up geometrically and reach
        # inf/NaN — which then crash _snap_grid (round(NaN)) or the scorer's
        # squared-distance (OverflowError). Real sheets are hundreds of mm; a
        # coordinate past _DIVERGE_MM (100 m) can only be the solve diverging, so
        # this branch is inert (byte-identical) for the tuned ≤30-part corpus.
        # Catch it BEFORE the next iteration's math.hypot overflows: abandon the
        # spring contribution, fall back to the structured seed placement, and let
        # the non-overlap settle below produce a finite, deterministic layout.
        if not _all_finite_bounded(pos, refs):
            for r in refs:
                pos[r][0], pos[r][1] = seed[r]
            if diag is not None:
                diag.record(component="placement", subject="(sheet)",
                            decision="spring_diverged",
                            rule="solve_layout_stability",
                            rationale=(f"force-directed solve diverged at "
                                       f"N={len(refs)}; fell back to seed "
                                       f"placement"))
            break

    # Final settle: the per-iteration spring step keeps re-pulling connected
    # parts back inside the pad, so the loop above leaves residual overlaps. Run
    # non-overlap projection ALONE to convergence (springs off) — non-overlap is
    # a hard constraint (body_overlap / cluster_bbox_overlap), it wins last.
    for _ in range(settle_iters):
        moved = (_project_nonoverlap(pos, nodes, overlap_pad_mm, exempt) if exempt
                 else _project_nonoverlap(pos, nodes, overlap_pad_mm))
        if rigid:
            _project_rigid(pos, nodes, groups, sheet_targets)
        # Re-apply flow separations so the settle can't violate supply/ground.
        _project_separations(pos, nodes, sep_constraints)
        # Re-assert alignment (SR-831): non-overlap resolves a row-mate pair
        # along the ROW axis (the aligned axis carries full penetration, so it
        # is never the least-penetration choice for a clear pair), and this
        # puts any drift from the split-push back on the shared line.
        _project_alignment(pos, nodes, align_constraints)
        if moved == 0:
            break

    # Final sanitizer (SR-195): guarantee solve_layout is total — no caller ever
    # sees a non-finite coordinate. Unreachable once the divergence guard fires,
    # but cheap insurance so a future edit can't leak NaN/inf downstream.
    result: dict[str, _XY] = {}
    for r in refs:
        x, y = pos[r][0], pos[r][1]
        if not (math.isfinite(x) and math.isfinite(y)):
            x, y = seed[r]
        result[r] = (x, y)

    if diag is not None:
        _record_residuals(diag, pos, nodes, sep_constraints, overlap_pad_mm)
    return result


# _DIVERGE_MM: divergence sentinel for solve_layout (SR-195). ~100 m — orders of
# magnitude past any real schematic sheet, so a coordinate exceeding it is
# unambiguously the explicit-Euler spring solver blowing up, never a legitimate
# placement. Kept below the ~1e154 magnitude where math.hypot(x, y) overflows so
# the guard trips a full iteration before an OverflowError can be raised.
_DIVERGE_MM = 1.0e5


def _all_finite_bounded(pos: dict[str, list[float]], refs: list[str]) -> bool:
    """True iff every coordinate is finite and within ``±_DIVERGE_MM`` — the
    spring-solver stability predicate for the divergence guard."""
    for r in refs:
        x, y = pos[r][0], pos[r][1]
        if not (math.isfinite(x) and math.isfinite(y)):
            return False
        if abs(x) > _DIVERGE_MM or abs(y) > _DIVERGE_MM:
            return False
    return True


# --- projections ------------------------------------------------------------

def _project_separations(
    pos: dict[str, list[float]],
    nodes: dict[str, PlaceNode],
    constraints: list[SepConstraint],
) -> None:
    """Enforce ``b[axis] - a[axis] >= gap`` for each ref↔ref constraint by
    splitting the correction between the two (skipping fixed nodes)."""
    for c in constraints:
        if c.a not in pos or c.b not in pos:
            continue  # net-anchored or unknown — not modeled here
        axis = 0 if c.axis == Axis.X else 1
        cur = pos[c.b][axis] - pos[c.a][axis]
        deficit = c.min_gap - cur
        if deficit <= 0:
            continue
        a_fixed = nodes[c.a].fixed
        b_fixed = nodes[c.b].fixed
        if a_fixed and b_fixed:
            continue
        if a_fixed:
            pos[c.b][axis] += deficit
        elif b_fixed:
            pos[c.a][axis] -= deficit
        else:
            pos[c.a][axis] -= deficit / 2.0
            pos[c.b][axis] += deficit / 2.0


def _project_alignment(
    pos: dict[str, list[float]],
    nodes: dict[str, PlaceNode],
    constraints: list[AlignConstraint] | None,
) -> None:
    """SR-831: enforce ``r[axis] == target`` for each alignment group. Target is
    the first fixed member's coordinate (sorted ref order — deterministic and
    declaration-order-invariant) when the group has one, else the mean of the
    members present. Fixed nodes are never moved; a group entirely of fixed
    nodes is left as-is (their poses are the contract)."""
    if not constraints:
        return
    for c in constraints:
        members = sorted(r for r in c.refs if r in pos)
        if len(members) < 2:
            continue
        axis = 0 if c.axis == Axis.X else 1
        fixed = [r for r in members if nodes[r].fixed]
        free = [r for r in members if not nodes[r].fixed]
        if not free:
            continue
        target = (pos[fixed[0]][axis] if fixed
                  else sum(pos[r][axis] for r in members) / len(members))
        for r in free:
            pos[r][axis] = target


def _rigid_groups(rigid) -> tuple[dict, dict]:
    """SR-1556: ``rigid`` rules → ``({root: [(member, (dx, dy)), ...]}, {ref:
    (side, gap)})`` — every leader-relative follower expressed as an offset
    from its group's ROOT (the one part in the chain of references that rides
    on nothing, or on the sheet), plus the sheet-edge rules. A cycle (the
    parser declines those; this is only a guard) leaves the part out."""
    lead_of = {f: (lead, off) for f, lead, off in rigid if lead is not None}
    groups: dict[str, list] = {}
    for f in lead_of:
        cur, dx, dy, seen = f, 0.0, 0.0, set()
        while cur in lead_of and cur not in seen:
            seen.add(cur)
            lead, (ox, oy) = lead_of[cur]
            dx, dy, cur = dx + ox, dy + oy, lead
        if cur not in seen:
            groups.setdefault(cur, []).append((f, (dx, dy)))
    return groups, {f: rule for f, lead, rule in rigid if lead is None}


def _rigid_plan(rigid, pos, nodes, pad: float) -> tuple[dict, dict]:
    """``(groups, sheet_targets)`` — the rigid bodies (SR-1556) plus their FROZEN
    sheet-edge lines (SR-1579), both resolved once before the solve begins."""
    groups, sheet = _rigid_groups(rigid)
    return groups, _sheet_targets(pos, nodes, groups, sheet, pad)


def _sheet_targets(pos, nodes, groups, sheet, pad: float) -> dict:
    """SR-1579: the sheet-edge clamp LINE per follower, computed ONCE from the
    seeds — ``{ref: (axis, coordinate, side)}``.

    It used to be recomputed every iteration from the live population, and
    that is what diverged: the clamp re-placed the follower at the margin,
    the follower's own springs then dragged its neighbours after it, which
    moved the extreme, which moved the margin. A 4-node repro marched the
    whole layout to x=-123.9 over 300 iterations with the span constant (a
    rigid translation, not a spread), and ``bq25622_charger`` solved its
    placed IC to x=-3122 — under ``_DIVERGE_MM``, so the divergence guard
    never saw it. Freezing the line at the seeds removes the feedback: the
    target cannot be moved by the thing it constrains.

    Ship-level outboardness does not depend on this being exact — glue's
    ``user_place.reassert`` recomputes the sheet pose from the FINAL ink
    boxes after block packing, which is the pose that is emitted."""
    out: dict = {}
    for f, (side, gap) in sheet.items():
        body = {f} | {m for m, _o in groups.get(f, ())}
        others = [r for r in pos if r not in body]
        if not others:
            continue
        hx, hy = nodes[f].half
        if side == "left":
            out[f] = (0, min(pos[r][0] - nodes[r].half[0] for r in others) - pad - gap - hx, side)
        elif side == "right":
            out[f] = (0, max(pos[r][0] + nodes[r].half[0] for r in others) + pad + gap + hx, side)
        elif side == "above":
            out[f] = (1, min(pos[r][1] - nodes[r].half[1] for r in others) - pad - gap - hy, side)
        else:
            out[f] = (1, max(pos[r][1] + nodes[r].half[1] for r in others) + pad + gap + hy, side)
    return out


def _project_rigid(pos, nodes, groups, sheet_targets) -> None:
    """SR-1556: hold every placed group RIGID, as one body.

    Members move freely in the spring and non-overlap steps (a pinned member
    would discard its spring reaction and every push it takes — measured on
    sonde_u, the whole sheet then crept ~850 mm over the solve, flinging the
    placed part's own satellites 100 mm off it). Here the group's net
    displacement — each member's drift off its rigid slot, averaged over the
    body — is folded into the root and every member is re-seated from it, so
    the body moves the way the forces on all of it say. A ``fixed`` root does
    not move. A sheet-edge root is then held ``gap`` + ``pad`` beyond the
    extreme of every node outside its group, free along the other axis."""
    for root, members in groups.items():
        if not nodes[root].fixed:
            n = len(members) + 1.0
            for k in (0, 1):
                pos[root][k] += sum(pos[f][k] - (pos[root][k] + off[k])
                                    for f, off in members) / n
        for f, off in members:
            pos[f][0] = pos[root][0] + off[0]
            pos[f][1] = pos[root][1] + off[1]
    # SR-1579: ONE-SIDED against a FROZEN line (see ``_sheet_targets``). Push the
    # follower out only while it is inside the margin; a satisfied constraint is
    # inert. Re-placing it every iteration — even at the right coordinate — is
    # what let the clamp chase the extreme its own springs were moving.
    for f, (axis, target, side) in sheet_targets.items():
        if f not in pos:
            continue
        inward_is_greater = side in ("left", "above")
        if (pos[f][axis] > target) if inward_is_greater else (pos[f][axis] < target):
            pos[f][axis] = target
        for m, off in groups.get(f, ()):
            pos[m][0] = pos[f][0] + off[0]
            pos[m][1] = pos[f][1] + off[1]


def _project_nonoverlap(
    pos: dict[str, list[float]],
    nodes: dict[str, PlaceNode],
    pad: float,
    exempt: frozenset = frozenset(),
) -> int:
    """Push overlapping body boxes apart along the axis of least penetration,
    keeping ``pad`` mm of readable gap. Returns the number of pairs moved.
    ``exempt`` pairs (``frozenset({a, b})``, SR-1556's leader/follower) are
    never pushed."""
    refs = list(pos)
    moved = 0
    for i in range(len(refs)):
        ra = refs[i]
        for j in range(i + 1, len(refs)):
            rb = refs[j]
            if exempt and frozenset((ra, rb)) in exempt:
                continue
            hax, hay = nodes[ra].half
            hbx, hby = nodes[rb].half
            dx = pos[rb][0] - pos[ra][0]
            dy = pos[rb][1] - pos[ra][1]
            # Required center separation (with pad) on each axis.
            need_x = hax + hbx + pad
            need_y = hay + hby + pad
            pen_x = need_x - abs(dx)
            pen_y = need_y - abs(dy)
            if pen_x <= 0 or pen_y <= 0:
                continue  # already clear on at least one axis
            # Resolve along the axis of least penetration.
            a_fixed = nodes[ra].fixed
            b_fixed = nodes[rb].fixed
            if a_fixed and b_fixed:
                continue
            if pen_x < pen_y:
                push = pen_x * (1.0 if dx >= 0 else -1.0)
                _split_push(pos, ra, rb, 0, push, a_fixed, b_fixed)
            else:
                push = pen_y * (1.0 if dy >= 0 else -1.0)
                _split_push(pos, ra, rb, 1, push, a_fixed, b_fixed)
            moved += 1
    return moved


def _split_push(pos, ra, rb, axis, push, a_fixed, b_fixed) -> None:
    if a_fixed:
        pos[rb][axis] += push
    elif b_fixed:
        pos[ra][axis] -= push
    else:
        pos[ra][axis] -= push / 2.0
        pos[rb][axis] += push / 2.0


def _record_residuals(
    diag: Diagnostics,
    pos: dict[str, list[float]],
    nodes: dict[str, PlaceNode],
    constraints: list[SepConstraint],
    pad: float,
) -> None:
    """Record which flow constraints are still violated and how many body pairs
    still overlap — the placement-layer diagnostic signal."""
    for c in constraints:
        if c.a not in pos or c.b not in pos:
            continue
        axis = 0 if c.axis == Axis.X else 1
        slack = (pos[c.b][axis] - pos[c.a][axis]) - c.min_gap
        diag.record(
            component="placement",
            subject=f"{c.a}->{c.b}",
            decision="satisfied" if slack >= -1e-6 else "VIOLATED",
            rule="flow_separation",
            rationale=c.reason or f"{c.b}-{c.a} >= {c.min_gap} on {c.axis.value}",
            features={"axis": c.axis.value, "gap": c.min_gap, "slack": round(slack, 3)},
            margins={"sep": (slack, c.min_gap or 1.0)},
        )
    overlaps = 0
    refs = list(pos)
    for i in range(len(refs)):
        for j in range(i + 1, len(refs)):
            ra, rb = refs[i], refs[j]
            hax, hay = nodes[ra].half
            hbx, hby = nodes[rb].half
            if (abs(pos[rb][0] - pos[ra][0]) < hax + hbx + pad
                    and abs(pos[rb][1] - pos[ra][1]) < hay + hby + pad):
                overlaps += 1
    diag.record(
        component="placement", subject="(sheet)", decision=f"{overlaps}_overlaps",
        rule="nonoverlap_residual",
        rationale=f"{overlaps} body pair(s) still within pad after solve",
        features={"overlaps": overlaps},
    )


# --- adapter ----------------------------------------------------------------

def place_residual(
    graph: NetGraph,
    plan: LayoutPlan,
    template_geometry: Geometry,
    *,
    sizes: Optional[dict[str, tuple[float, float]]] = None,
    diag: Optional[Diagnostics] = None,
) -> Geometry:
    """Place residual parts under the plan's constraints; return updated geometry.

    Template-placed parts (in ``template_geometry.part_poses``) enter as FIXED
    nodes; everything else in the plan's blocks is movable. Edges come from the
    spec's nets; separation constraints from ``plan.flow_constraints``.

    TODO(step8-glue): body half-extents (``sizes``) come from the symbol catalog
    at emit time; until the pipeline supplies them this falls back to a default
    half-extent, so non-overlap is approximate. Net→edge extraction also needs
    the (currently minimal) NetGraph; pass ``sizes`` to exercise the solver.
    """
    spec = graph.spec
    nets = getattr(spec, "nets", None)
    if nets is None and isinstance(spec, dict):
        nets = spec.get("nets", [])
    nets = nets or []

    nodes: dict[str, PlaceNode] = {}
    for ref, (xy, _rot) in template_geometry.part_poses.items():
        half = (sizes or {}).get(ref, (2.5, 2.5))
        nodes[ref] = PlaceNode(pos=xy, half=half, fixed=True)
    for block in plan.blocks:
        for ref in block.member_refs:
            if ref in nodes:
                continue
            half = (sizes or {}).get(ref, (2.5, 2.5))
            nodes[ref] = PlaceNode(pos=(0.0, 0.0), half=half, fixed=False)

    edges: list[tuple[str, str, float]] = []
    for net in nets:
        node_list = net.get("nodes") if isinstance(net, dict) else getattr(net, "nodes", [])
        refs = [n[0] if isinstance(n, (list, tuple)) else getattr(n, "ref", None)
                for n in (node_list or [])]
        refs = [r for r in refs if r in nodes]
        for i in range(len(refs) - 1):  # chain springs across the net
            edges.append((refs[i], refs[i + 1], 1.0))

    if not nodes:
        return template_geometry
    placed = solve_layout(nodes, edges, plan.flow_constraints,
                          align_constraints=getattr(plan, "align_constraints", None),
                          diag=diag)

    out = Geometry(
        part_poses=dict(template_geometry.part_poses),
        wires=list(template_geometry.wires),
        labels=list(template_geometry.labels),
        power_symbols=list(template_geometry.power_symbols),
        sheet=template_geometry.sheet,
    )
    for ref, xy in placed.items():
        if not nodes[ref].fixed:
            rot = out.part_poses.get(ref, ((0.0, 0.0), 0.0))[1]
            out.part_poses[ref] = (xy, rot)
    return out


# --- Phase 2: band-seed + pin_anchor / stat_fanout levers (moved from glue.py) -

def _seed_by_block(
    members_by_block: dict[str, list[str]],
    order: list[str],
    *,
    spacing: float = 20.0,
    gap: float = 40.0,
) -> dict[str, _XY]:
    """Seed each block's parts into its own horizontal band (a grid within the
    band), laying bands left-to-right in ``order``. This is how the Step-8 plan
    separates subsystems before the solver refines — the fix for the cramped,
    subsystem-overlapping layouts the first sample run exposed."""
    seeds: dict[str, _XY] = {}
    cx = 0.0
    for gid in order:
        refs = sorted(members_by_block.get(gid, []))
        if not refs:
            continue
        cols = max(1, int(math.ceil(math.sqrt(len(refs)))))
        for i, ref in enumerate(refs):
            row, col = divmod(i, cols)
            seeds[ref] = (cx + col * spacing, row * spacing)
        cx += cols * spacing + gap
    return seeds


# pin_anchor: how far beyond the IC pin TIP to place the resistor center along the
# pin's outward axis (plus the resistor's own half-extent in that axis). Keeping
# the resistor — and therefore its connecting wire — RIGHT of the pin tip is what
# stops the SCL/SDA bus raking the pin column (the rake band is body-edge..tip).
_PIN_ANCHOR_PROXIMITY_MM = 5.08
# FLOOR on the center-to-center spacing of sibling resistors anchored to the same
# IC, spread along the pin column. The effective pitch is derived per pair from
# the pin-inclusive half-extents (see the spread in _snap_signal_resistors) —
# this constant alone equals Device:R's tip-to-tip span, and using it as the
# pitch put squeezed neighbours' facing pin tips exactly coincident (SR-915).
_PIN_ANCHOR_SIBLING_GAP_MM = 7.62


def _snap_signal_resistors(parts, circuit, catalog, halves, *, diag=None) -> set:
    """``pin_anchor`` lever: snap each 2-pin resistor that connects a >=3-pin IC
    SIGNAL pin to a rail/label so it sits flush OUTSIDE that IC pin — the gold
    layout for I2C pull-ups / series resistors (R beside SCL/SDA, rail pin facing
    away). The cluster placer leaves these drifting (bq25622 R1/R2 land ABOVE U1,
    so the SCL/SDA bus then routes DOWN U1's right pin column and rakes pins
    12-18); placing each R beyond the pin TIP keeps its connecting wire RIGHT of
    the stub band (body-edge..tip), where it cannot rake. This is the pin-level
    anchor decap_anchor's center-spring can't provide (see its note). Returns the
    set of refs snapped.

    Detection: ref starts with 'R', is on exactly 2 nets, exactly one of which has
    a >=3-pin IC member (the consumer) — that net's IC pin is the anchor. Siblings
    anchored to the same consumer/side spread along the pin column (perpendicular
    to the pin's outward axis) so their bodies don't overlap.
    """
    pin_counts: dict = {}
    for net in circuit.nets:
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
    nets_of: dict = {}
    for net in circuit.nets:
        seen: set = set()
        for r, _p in net.nodes:
            if r in seen:
                continue
            seen.add(r)
            nets_of.setdefault(r, []).append(net)

    # (ref, consumer, cpin, ox, oy, pin_world) for each detected signal resistor.
    targets: list = []
    for ref in sorted(parts):
        if not ref.startswith("R"):
            continue
        rnets = nets_of.get(ref, [])
        if len(rnets) != 2:
            continue
        # The IC-side net of a true pull-up / series-to-pin resistor connects ONLY
        # this resistor and ONE >=3-pin IC (a dedicated point-to-point). A net that
        # also carries a THIRD component is a driver/divider, not a pin pull-up —
        # e.g. bq25622 R3's STAT_DRV net fans to D1 (the LED), so R3 belongs in the
        # LED motif, NOT anchored to U1. (Its cluster can't gate this: the planner
        # re-clusters R3 into 'charger' upstream, so R3's layout group == U1's.)
        consumer = cpin = None
        for net in rnets:
            others = {r for (r, _p) in net.nodes if r != ref}
            if len(others) != 1:
                continue
            c = next(iter(others))
            if pin_counts.get(c, 0) >= 3 and c in parts:
                cpins = [p for (r, p) in net.nodes if r == c]
                if cpins:
                    consumer, cpin = c, cpins[0]
                    break
        if consumer is None:
            continue
        cpart = parts[consumer]
        try:
            pwx, pwy = pin_world_position(cpart, cpin, catalog)
            ox, oy = pin_outward_unit(cpart, cpin, catalog)
        except Exception:
            continue
        # axis-quantize the outward direction (the router is orthogonal)
        if abs(ox) >= abs(oy):
            ox, oy = (1.0 if ox >= 0 else -1.0), 0.0
        else:
            ox, oy = 0.0, (1.0 if oy >= 0 else -1.0)
        targets.append((ref, consumer, cpin, ox, oy, pwx, pwy))

    if not targets:
        return set()

    from collections import defaultdict
    groups: dict = defaultdict(list)
    for t in targets:
        _ref, consumer, _cpin, ox, oy, _pwx, _pwy = t
        groups[(consumer, ox, oy)].append(t)

    snapped: set = set()
    for (consumer, ox, oy), members in groups.items():
        anchored: list = []     # [ref, cpin, nx, ny]
        for (ref, _c, cpin, _ox, _oy, pwx, pwy) in members:
            rhw, rhh = halves.get(ref, (1.5, 3.81))
            reach = _PIN_ANCHOR_PROXIMITY_MM + abs(ox) * rhw + abs(oy) * rhh
            # Half-extent ALONG the column axis (perpendicular to outward) —
            # pin-INCLUSIVE, from the same ``halves`` the reach uses.
            h_col = rhh if oy == 0 else rhw
            anchored.append([ref, cpin, pwx + ox * reach, pwy + oy * reach, h_col])
        # Spread siblings along the pin-column axis (perpendicular to outward),
        # cascading away from the first. The gap must clear the parts' PIN TIPS,
        # not just their bodies: a vertical Device:R spans 7.62 mm tip-to-tip, so
        # the old fixed 7.62 center-to-center pitch put squeezed neighbours'
        # facing tips EXACTLY coincident — an electrical contact in both netlist
        # frames. When the facing pins carry different nets that is a net MERGE
        # (SR-915, tps59124: R3.2/GND landed on R1.1/TRIP1 and shorted R1 out of
        # the TRIP divider). Derive the pitch from the pin-inclusive half-extents
        # plus TWO grid cells: each coordinate is grid-snapped independently
        # below, so one cell of the slack can be eaten by rounding and at least
        # one cell of tip clearance always survives.
        def _gap(prev, cur) -> float:
            return max(_PIN_ANCHOR_SIBLING_GAP_MM,
                       prev[4] + cur[4] + 2 * _GRID_MM)
        if oy == 0:                         # right/left side → column runs in Y
            anchored.sort(key=lambda a: a[3], reverse=True)
            for i in range(1, len(anchored)):
                gap = _gap(anchored[i - 1], anchored[i])
                if anchored[i - 1][3] - anchored[i][3] < gap:
                    anchored[i][3] = anchored[i - 1][3] - gap
        else:                               # top/bottom side → column runs in X
            anchored.sort(key=lambda a: a[2])
            for i in range(1, len(anchored)):
                gap = _gap(anchored[i - 1], anchored[i])
                if anchored[i][2] - anchored[i - 1][2] < gap:
                    anchored[i][2] = anchored[i - 1][2] + gap
        for ref, cpin, nx, ny, _h in anchored:
            parts[ref] = replace(parts[ref], at_mm=(_snap_grid(nx), _snap_grid(ny)))
            snapped.add(ref)
            if diag is not None:
                diag.record(component="grouping", subject=ref, decision="snapped",
                            rule="pin_anchor",
                            rationale=f"flush outside {consumer}.{cpin} "
                                      f"at ({nx:.1f},{ny:.1f})")
    return snapped


def _snap_grid_away(coord: float, direction: float) -> float:
    """Snap ``coord`` to the grid, rounding in ``direction``'s sign so the
    rounding can never move a pushed body back toward what it was pushed off."""
    cells = coord / _GRID_MM
    snapped = math.ceil(cells - 1e-9) if direction > 0 else math.floor(cells + 1e-9)
    return snapped * _GRID_MM


def settle_snapped_nonoverlap(
    parts,
    nodes: dict[str, PlaceNode],
    snapped: set,
    catalog,
    *,
    frozen: frozenset = frozenset(),   # deliberately-posed refs that never yield
    gap: float = _GRID_MM,
    max_passes: int = 8,
    bbox_of=None,   # test seam: (part) -> world bbox, replacing body_world_bbox
    diag: Diagnostics | None = None,
) -> int:
    """Clear TRUE body↔body overlaps a post-solve snap introduced (SR-951).

    ``solve_layout`` ends with "non-overlap is a hard constraint, it wins
    last" — but a post-solve snap like ``pin_anchor`` re-places parts without
    re-projecting, so an anchored R can land ON a body the solver had left
    clear (i2c_bidir_ports: R2's anchor row held Cdec — a 1.16 mm²
    ``body_overlap`` HARD shipped). The snapped refs are authoritative (their
    pose IS the lever's contract — flush outside the anchor pin); the OTHER
    body yields. A snapped↔fixed overlap is left standing for the scorer:
    moving either side would break a stronger contract than legibility.

    Deliberately MINIMAL scope, measured not designed: an earlier draft
    re-ran the solver's keepout-pad projection (label-aware halves, 2.54 mm
    pad) over every pair, and displacing parts that merely sat INSIDE the pad
    regressed lt8640 (HARD 1→2) and lt8640s (HARD 0→1) while fixing nothing
    there — the solver tolerates residual pad violations by design. So this
    settles only pairs where a snapped ref's REAL body bbox (scorer truth:
    ``body_world_bbox``) overlaps another part's, pushing the movable body
    just clear along the axis of least penetration plus ``gap``, grid-snapped
    AWAY so rounding can't re-enter. Everything lex-neutral stays
    byte-identical.

    Returns the number of parts whose position changed.
    """
    from ...sch.geometry import body_world_bbox

    def _bbox(r):
        # body_world_bbox is anchored on the part's CURRENT at_mm, so it
        # tracks positions updated inside the pass loop.
        if bbox_of is not None:
            return bbox_of(parts[r])
        try:
            return body_world_bbox(parts[r], _lib_id(parts[r]), catalog)
        except Exception:
            return None

    refs = sorted(r for r in parts if r not in snapped)
    total_moved: set = set()
    for _ in range(max_passes):
        moved_this_pass = 0
        for s in sorted(snapped):
            if s not in parts:
                continue
            sb = _bbox(s)
            if sb is None:
                continue
            sx0, sy0, sx1, sy1 = sb
            for r in refs:
                rb = _bbox(r)
                if rb is None:
                    continue
                rx0, ry0, rx1, ry1 = rb
                pen_x = min(sx1, rx1) - max(sx0, rx0)
                pen_y = min(sy1, ry1) - max(sy0, ry0)
                if pen_x <= 0 or pen_y <= 0:
                    continue        # bodies clear — keepout-pad squeezes stay put
                if r in frozen or (r in nodes and nodes[r].fixed):
                    continue        # template pose outranks this repair
                px, py = parts[r].at_mm
                scx, scy = (sx0 + sx1) / 2.0, (sy0 + sy1) / 2.0
                rcx, rcy = (rx0 + rx1) / 2.0, (ry0 + ry1) / 2.0
                if pen_x <= pen_y:
                    d = 1.0 if rcx >= scx else -1.0
                    px = _snap_grid_away(px + d * (pen_x + gap), d)
                else:
                    d = 1.0 if rcy >= scy else -1.0
                    py = _snap_grid_away(py + d * (pen_y + gap), d)
                before = parts[r].at_mm
                parts[r] = replace(parts[r], at_mm=(px, py))
                moved_this_pass += 1
                total_moved.add(r)
                if diag is not None:
                    diag.record(
                        component="placement", subject=r, decision="displaced",
                        rule="pin_anchor_nonoverlap",
                        rationale=(f"body overlapped snapped {s}: "
                                   f"({before[0]:.1f},{before[1]:.1f})"
                                   f"→({px:.1f},{py:.1f})"))
        if not moved_this_pass:
            break
    return len(total_moved)


# stat_fanout (Scope B): a status/indicator motif is a 2-pin series resistor on
# ONE >=3-pin IC signal/status pin whose IC-side net ALSO carries a non-passive
# indicator part (an LED / diode) — the case pin_anchor deliberately REJECTS
# (its IC-side net fans to a third component, so it is not a pull-up). The cluster
# placer strands the whole branch in its own subsystem (bq25622 R3+D1 land top-
# left, ~88 mm from U1.STAT on the right edge). This relocates the branch beside
# the driving pin: R flush outboard of the pin, the rail glyph further outboard,
# and the chained indicator (D1) on the FAR side of R along the pin column so the
# stack reads +rail → R → STAT_DRV node → D → GND (gold's layout).
_STAT_R_PROXIMITY_MM = 10.16   # R center outboard of the pin tip (clears the pin
#                                stub band + leaves room for a short STAT_DRV jog)
_STAT_R_DROP_MM = 8.89         # R center BELOW the pin row (out of the I2C pull-up
#                                rows that sit just below the right-edge signal pins)
_STAT_CHAIN_GAP_MM = 11.43     # center-to-center R → indicator along the pin column
#                                (leaves room between R's outer pad row and the
#                                indicator's near pad for the net-label glyph that
#                                bonds the shared node — gold keeps the gap open)



def _fanout_indicator_motif(parts, circuit, catalog, halves, *,
                            held=frozenset(), hints_out=None, diag=None) -> set:
    """``stat_fanout`` lever (Scope B): re-place a status-indicator branch (series
    R + LED) flush beside its driving IC signal pin, fanning the chain outboard —
    gold's bq25622 STAT layout (R below U1.STAT, LED below R, on the right edge).
    Returns the set of refs re-placed (empty if no motif). ``hints_out`` (if given)
    is filled with annotation OFFSET hints for the indicator caption (applied to
    ``geometry.annotation_hints`` once geometry is built — it doesn't exist yet at
    placement/template time). A branch with a part in ``held`` (pinned by the
    author, #965) is left where it stands."""
    found = _detect_indicator_motif(parts, circuit, catalog)
    if found is None or not held.isdisjoint(found[:2]):
        return set()
    rref, dref, ic, ic_pad, shared_net, rail_net = found
    icpart = parts.get(ic)
    if icpart is None:
        return set()
    try:
        pwx, pwy = pin_world_position(icpart, ic_pad, catalog)
        ox, oy = pin_outward_unit(icpart, ic_pad, catalog)
    except Exception:
        return set()
    # axis-quantize the pin's outward direction (orthogonal router).
    if abs(ox) >= abs(oy):
        ox, oy = (1.0 if ox >= 0 else -1.0), 0.0
    else:
        ox, oy = 0.0, (1.0 if oy >= 0 else -1.0)

    # The chain runs along the column axis PERPENDICULAR to the pin's outward
    # axis. For a right/left-edge pin (outward ±X) the chain drops in +Y (below
    # the pin row, clear of the pull-up rows). For a top/bottom pin (outward ±Y)
    # it runs in +X. The drop direction is AWAY from the IC body center along the
    # column axis so the branch leaves the chip's pin band.
    icx, icy = icpart.at_mm
    if oy == 0:                                  # ±X pin → chain in Y
        col = (0.0, 1.0 if (pwy >= icy) else -1.0)
    else:                                        # ±Y pin → chain in X
        col = (1.0 if (pwx >= icx) else -1.0, 0.0)

    rhw, rhh = halves.get(rref, (1.5, 3.81))
    # R center: outboard of the pin tip along the pin's outward axis.
    rx = pwx + ox * (_STAT_R_PROXIMITY_MM + abs(ox) * rhw)
    ry = pwy + oy * (_STAT_R_PROXIMITY_MM + abs(oy) * rhh)
    # Drop the chain START past every OTHER part that already occupies the
    # outboard side along the column axis (the bypass-rail caps + pull-ups land
    # below a right-edge status pin), so the indicator never collides with them —
    # the gold lands R below the bottom-most right-edge thing. The chain then needs
    # room for R (half) + gap + indicator (half) past that frontier.
    drop = _STAT_R_DROP_MM
    frontier = None
    for other, op in parts.items():
        if other in (rref, dref):
            continue
        try:
            ob = body_world_bbox(op, _lib_id(op), catalog)
        except Exception:
            continue
        # only parts on the chain's outboard half-plane + roughly in its lane
        if col[1] != 0:        # vertical chain
            if abs(((ob[0] + ob[2]) / 2.0) - rx) > 12.7:
                continue
            edge = ob[3] if col[1] > 0 else ob[1]
            cand = (edge - pwy) * col[1]
        else:                  # horizontal chain
            if abs(((ob[1] + ob[3]) / 2.0) - ry) > 12.7:
                continue
            edge = ob[2] if col[0] > 0 else ob[0]
            cand = (edge - pwx) * col[0]
        if cand > 0:
            frontier = cand if frontier is None else max(frontier, cand)
    if frontier is not None:
        drop = max(drop, frontier + _STAT_R_DROP_MM)
    rx += col[0] * drop
    ry += col[1] * drop

    # Orient R so its RAIL pad points back toward the pin row (-col, up toward the
    # IC/+rail) and its SHARED (signal) pad faces further outboard (+col, down
    # toward the indicator), so the chain reads +rail → R → shared-node → indicator
    # → GND down the column (gold's bq25622 STAT stack).
    shared_pad = next((p for p in ("1", "2")
                       if _pad_on_net(circuit, rref, p) == shared_net), None)
    rail_pad = "2" if shared_pad == "1" else "1"
    ncol = (-col[0], -col[1])
    rrot = _orient_two_pin(parts[rref], catalog, rail_pad, ncol)  # rail pad up (-col)
    parts[rref] = replace(parts[rref], at_mm=(_snap_grid(rx), _snap_grid(ry)),
                          rotation_deg=rrot)

    # Indicator (D1) one chain-gap further along the column from R; anode (shared
    # net) toward R, cathode (the other pin) further outboard.
    dx = _snap_grid(rx + col[0] * _STAT_CHAIN_GAP_MM)
    dy = _snap_grid(ry + col[1] * _STAT_CHAIN_GAP_MM)
    d_shared_pad = next((p for p in ("1", "2")
                         if _pad_on_net(circuit, dref, p) == shared_net), None)
    if d_shared_pad is not None:
        # shared (anode) pad should face BACK toward R (i.e. along -col); the
        # other pad (cathode → GND) faces further outboard (+col).
        drot = _orient_two_pin(parts[dref], catalog, d_shared_pad, (-col[0], -col[1]))
        parts[dref] = replace(parts[dref], at_mm=(dx, dy), rotation_deg=drot)
    else:
        parts[dref] = replace(parts[dref], at_mm=(dx, dy))

    # The cathode→GND glyph stubs outboard (+col) from D1; on a vertical chain the
    # default rot-270 LED Value text lands as a strip beside the cathode and the GND
    # glyph's corner overlaps it (label_over_annotation HARD). Hint the indicator's
    # Reference + Value off to the LATERAL side (perpendicular to the chain), clear
    # of the GND-glyph column — gold's left-of-D1 caption tuck.
    if hints_out is not None:
        # lateral unit perpendicular to the chain column
        lat = (1.0, 0.0) if col[0] == 0 else (0.0, 1.0)
        # push captions to whichever lateral side is the IC body side (inboard),
        # away from the page edge — and well clear of the cathode/GND column.
        side = -1.0 if (lat[0] * ox + lat[1] * oy) >= 0 else 1.0
        off = 5.08
        rdx, rdy = lat[0] * side * off, lat[1] * side * off
        just = "left" if side < 0 else "right"
        hints_out[dref] = ((rdx, rdy - 1.27, just), (rdx, rdy + 1.27, just))

    if diag is not None:
        diag.record(component="grouping", subject=rref, decision="fanned",
                    rule="stat_fanout",
                    rationale=f"indicator motif {rref}+{dref} beside {ic}.{ic_pad} "
                              f"(shared {shared_net}, rail {rail_net})")
    return {rref, dref}


def net_star_hub(refs: list[str], pin_counts: dict[str, int]) -> str | None:
    """The hub for SR-827's hyperedge star: the highest-pin-count member of ``refs``,
    ties broken by the alphabetically FIRST ref so the choice is deterministic and
    order-invariant.

    For a supply or GND net that is the consumer IC — which is exactly what the
    ``decap_anchor`` lever hand-rolls for one special case (see its note in
    ``glue.py``: the chain "spreads decaps along the IC side"). Returns ``None``
    for a net with fewer than 2 members, which contributes no springs either way.
    """
    if len(refs) < 2:
        return None
    # DESCENDING pin count, then ASCENDING ref name. (`max` on a (count, name)
    # key would break ties toward the LAST name, contradicting the docstring.)
    return min(set(refs), key=lambda r: (-pin_counts.get(r, 0), r))


def hyperedge_star_pairs(refs: list[str],
                         pin_counts: dict[str, int]) -> list[tuple[str, str]]:
    """``(hub, member)`` springs modelling ``refs`` as a hyperedge rather than a
    declaration-order chain.

    A net has no inherent linear order, so the chain
    ``[(refs[i], refs[i+1]) ...]`` encodes the node list's order as graph SHAPE.
    Measured on the raw solver (1 IC + 4 decaps + 1 R, all 720 permutations):
    chain gives 360 distinct layouts and a 26.00 mm worst positional delta; this
    star gives 1 layout and 0.00 mm.

    ⚠ Order-invariance of the SHIPPED emit does not depend on this — ``_run_once``
    canonicalizes the spec at entry (measured: 8 fixtures byte-identical under
    shuffled node/net/part order). This is the modelling fix, not a determinism
    fix.
    """
    hub = net_star_hub(refs, pin_counts)
    if hub is None:
        return []
    return [(hub, r) for r in sorted(set(refs)) if r != hub]
