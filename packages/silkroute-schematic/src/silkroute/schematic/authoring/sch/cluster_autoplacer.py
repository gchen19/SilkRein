"""Schematic autoplacer for one cluster — autorouter discipline.

Same shape as the PCB autorouter (Freerouting integration in
``kicad_mcp.autorouter``):

- Objective: minimize total wire length.
- Hard constraint: the artifact's score doesn't worsen (lex tuple
  non-increasing on the EMITTED ``.kicad_sch``).
- Move space: candidate part positions / rotations within the cluster.
- Acceptance: real ``score_schematic`` on the real emitted file —
  never an in-process prediction.

That last point is the whole reason this module exists separately
from :mod:`..trace_solver.cluster_optimizer`. The earlier optimizer
ranked candidates against an L-route + label-bbox heuristic; the live
emitter's give-up-to-label fallback (``sch_writer.py`` ``elif strat
== "wire":``) sometimes replaced a "good" predicted wire with worse
per-pin labels, so the optimizer accepted moves the renderer then
rejected via labelling. Seam E2 attempts to couple the predicted
optimizer to the umbrella were reverted twice for that reason
(commits ``cc11dba`` and earlier). The cure named in
[[project-asymmetric-keepout-root-cause]] is to re-run the actual
emitter + scorer on each candidate — slower but it can't diverge from
what ships.

**Designed for parallel execution:** :func:`optimize_cluster` is a
pure function of its inputs. Cluster A's interior moves don't affect
Cluster B's interior, so N clusters can run in N processes via
``concurrent.futures.ProcessPoolExecutor`` with no shared state. Each
process needs its own temp emission directory (it writes
``.kicad_sch`` files per iteration); the function takes ``work_dir``
explicitly for that reason.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Optional

from silkroute.core.authoring.pcb.spec_model import CircuitSpec, NetSpec, PartSpec
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from .boundary_score import BoundaryScore, score_schematic
from .constants import PLACEMENT_GRID
from .geometry import pin_outward_unit, rotate_2d
from .keepout import keepout_half_extents, label_aware_half_extents


def _snap_grid(
    xy: tuple[float, float], grid: float = PLACEMENT_GRID,
) -> tuple[float, float]:
    """Snap a part position onto the placement grid. Symbol pins are at
    grid-multiple offsets, so a grid-aligned origin lands every pin (and
    every wire end touching it) on the connection grid."""
    return (round(xy[0] / grid) * grid, round(xy[1] / grid) * grid)


# Acceptance key: (lex_tuple, emitted_wire_length). Lexicographic
# compare with the lex tuple FIRST means a wirelength reduction
# can never trade against a single new LETHAL / HARD. SOFT and
# COSMETIC are inside the same lex tuple so they're treated as
# hard gates too — relaxing to "ignore SOFT/COSMETIC drift" is an
# easy follow-up but starts conservative.
#
# Wirelength here is the Manhattan sum of EMITTED wire segments
# (see :func:`compute_emitted_wire_length`), not HPWL. The emitted
# metric correctly rewards the give-up-to-label fallback: when the
# router can't draw a clean wire and emits per-pin labels instead,
# the wire-length on that net drops to ~zero, signalling to the
# optimizer that the layout has been handled (just by labels, not
# by visible wires).
AcceptanceKey = tuple[tuple[int, int, int, int], float]


# Default rotations to try for symmetric passives. ``0`` and ``90``
# only — 180 / 270 flip pin order which we don't want to do silently
# (swaps pad 1 / pad 2 conventions, breaks polarity-sensitive parts
# like LEDs and diodes). Asymmetric multi-pin ICs aren't rotated at
# all; their pin layout is too informative to scramble.
_ROTATIONS_FOR_PASSIVES: tuple[float, ...] = (0.0, 90.0)


# Multi-pin threshold above which a part is treated as "complex" and
# isn't rotated by the optimizer. Tunable; matches the
# :func:`label_aware_half_extents` ``multi_pin_threshold=6`` default
# convention used elsewhere in placement.
_COMPLEX_PIN_THRESHOLD = 6


# Breathing room between a teleported part's body and its target pin
# tip. 6 mm matches ``decoupler_snap.DECOUPLER_PROXIMITY_MM`` and is
# wide enough for a label stub + a couple of mm of wire visible
# between the cap and the consumer's pin tip.
_TELEPORT_PROXIMITY_MM = 6.0


@dataclass(frozen=True)
class AutoplacerConfig:
    """Knobs the caller might want to tune. Defaults are chosen so
    the toy converges in well under a minute; solar_charger-scale
    runs may want larger budgets."""

    max_iters: int = 200
    """Maximum candidate evaluations. The hill-climb stops earlier
    once :attr:`stall_iters` accepted-move-free iterations pass."""

    stall_iters: int = 40
    """Convergence proxy — stop after this many iterations without
    any accepted move."""

    seed: int = 0
    """Random seed for the move generator. Same seed + same inputs
    ⇒ deterministic optimization, which keeps the regression test
    surface flat."""

    shift_step_mm: float = PLACEMENT_GRID
    """Single-axis shift granularity. KiCad's symbol grid is 2.54
    mm; smaller would let parts land off-grid (gross), larger would
    make convergence step over good positions."""

    rotation_enabled: bool = True
    """If False, never propose rotation moves. Useful when the
    caller has already fixed rotations via a placement hint."""

    use_constructive_init: bool = True
    """If True, run :func:`constructive_initial_placement` as a pre-
    pass before the hill-climb. Anchors every cap / resistor at its
    consumer pin's outward direction, with siblings staggered along
    the body edge. The hill-climb then refines from a near-optimal
    starting point instead of from whatever (possibly stretched)
    layout the upstream placer settled on. Turn off for diagnostic
    runs that want to measure pure hill-climb behaviour."""


@dataclass
class _Eval:
    """One candidate placement and its measured score. Immutable
    snapshots simplify rollback on reject. ``wire_length_mm`` is the
    Manhattan sum of every emitted wire segment — labels contribute
    zero, which encodes the emitter's give-up-to-label fallback as a
    wirelength reward (a label-routed net is "free" in this metric)."""
    positions: dict[str, tuple[float, float]]
    rotations: dict[str, float]
    score: BoundaryScore
    wire_length_mm: float

    @property
    def acceptance_key(self) -> AcceptanceKey:
        return (self.score.lex_tuple(), self.wire_length_mm)


def _pin_world_position(
    part: PartSpec, pad: str, catalog: SymbolCatalog,
) -> Optional[tuple[float, float]]:
    """Return the pin tip in world coords for ``part.pad``.

    World Y is down; the lib's Y-up convention is flipped via
    :func:`rotate_2d` with ``-y``. Returns ``None`` if the pad isn't
    on the library symbol (extractor + spec disagree on pad numbers
    happens with extra-lib_symbols round-trips).
    """
    try:
        lx, ly = catalog.pin_local(part.symbol, pad)
    except Exception:
        return None
    rx, ry = rotate_2d(lx, -ly, part.rotation_deg)
    return (part.at_mm[0] + rx, part.at_mm[1] + ry)


def compute_hpwl(
    circuit: CircuitSpec, catalog: SymbolCatalog,
    restrict_to_refs: Optional[set[str]] = None,
    *,
    weight_by_node_count: bool = True,
) -> float:
    """Sum half-perimeter wirelength across nets, weighted.

    Per-net HPWL = ``(max_x - min_x) + (max_y - min_y)`` over the
    net's pin world-coords. With ``weight_by_node_count=True``
    (default) each net's contribution is divided by ``max(1,
    node_count - 1)``.

    Why the weight: a 2-node net like ``PMID`` has 1 connection
    pair, so HPWL == its Manhattan distance — the cost of failing
    to place its cap next to U1 is the whole bbox. A 7-node power
    rail like ``GND`` has 6 connection pairs whose bbox barely
    changes when any one cap moves; without weighting it dominates
    the gradient and pulls caps toward whichever GND-on-net part
    happens to be a local outlier (the C3-stuck-next-to-D1 case on
    opt-14). Dividing by node-count-minus-one gives every
    "connection pair" equal weight, which matches the user's
    intuition that "each decoupler should be near its consumer pin"
    rather than "rails should be tightly bunched".

    Pass ``weight_by_node_count=False`` to get the textbook
    unweighted HPWL — useful for cross-checking. The autoplacer
    uses the weighted version by default.

    Pass ``restrict_to_refs`` (e.g. one cluster's refs) to count
    only nets that touch the cluster.
    """
    parts_by_ref = {p.ref: p for p in circuit.parts}
    total = 0.0
    for net in circuit.nets:
        if restrict_to_refs is not None:
            if not any(ref in restrict_to_refs for ref, _pad in net.nodes):
                continue
        xs: list[float] = []
        ys: list[float] = []
        for ref, pad in net.nodes:
            part = parts_by_ref.get(ref)
            if part is None:
                continue
            tip = _pin_world_position(part, pad, catalog)
            if tip is None:
                tip = part.at_mm
            xs.append(tip[0])
            ys.append(tip[1])
        if not xs:
            continue
        net_hpwl = (max(xs) - min(xs)) + (max(ys) - min(ys))
        if weight_by_node_count:
            net_hpwl /= max(1, len(net.nodes) - 1)
        total += net_hpwl
    return total


def compute_emitted_wire_length(sch_path: Path) -> float:
    """Sum Manhattan length of every ``(wire (pts …))`` segment in
    the emitted ``.kicad_sch``.

    This is the "true" wire-length metric — what the renderer
    actually draws. KiCad schematic wires are always orthogonal
    (horizontal or vertical), so per segment the Manhattan length
    is ``|x2 - x1| + |y2 - y1|``.

    HPWL doesn't capture two things this does:

    1. **The give-up-to-label fallback** (``sch_writer`` ``elif
       strat == "wire":``). When the 2-node router can't find a
       clean detour, it emits per-pin labels instead of a wire. The
       drawn wire-length on that net then drops to ~10 mm (just the
       two pin stubs) regardless of how far apart the pins are.
       HPWL says the net is still "long"; this function says it's
       short, which is what the optimizer should reward.

    2. **L-route detours**: a clean wire that has to bend around
       another body has more length than the Manhattan straight
       line. HPWL is a lower bound; this is the actual length.

    Together those make this the right wirelength gradient for the
    optimizer. The cost is one extra file parse per evaluation, but
    we already emit the file to score it, so this is incremental.
    """
    import sexpdata
    try:
        data = sexpdata.loads(sch_path.read_text())
    except Exception:
        return 0.0
    total = 0.0
    for item in data:
        if not (isinstance(item, list) and item):
            continue
        head = item[0]
        head_str = head.value() if hasattr(head, "value") else str(head)
        if head_str != "wire":
            continue
        pts_xs: list[float] = []
        pts_ys: list[float] = []
        for sub in item[1:]:
            if not (isinstance(sub, list) and sub):
                continue
            sub_head = sub[0]
            sub_head_str = (
                sub_head.value() if hasattr(sub_head, "value") else str(sub_head)
            )
            if sub_head_str != "pts":
                continue
            for xy in sub[1:]:
                if not (isinstance(xy, list) and len(xy) >= 3):
                    continue
                xy_head = xy[0]
                xy_head_str = (
                    xy_head.value() if hasattr(xy_head, "value") else str(xy_head)
                )
                if xy_head_str != "xy":
                    continue
                pts_xs.append(float(xy[1]))
                pts_ys.append(float(xy[2]))
        for i in range(len(pts_xs) - 1):
            total += abs(pts_xs[i + 1] - pts_xs[i]) + abs(pts_ys[i + 1] - pts_ys[i])
    return total


def _apply_trial(
    circuit: CircuitSpec,
    positions: dict[str, tuple[float, float]],
    rotations: dict[str, float],
) -> CircuitSpec:
    """Return a copy of ``circuit`` with the given positions /
    rotations applied. Other parts unchanged. The copy is shallow on
    nets (immutable for placement) but new PartSpec instances for
    every part — :class:`PartSpec` is a dataclass so ``replace``
    handles the copy."""
    new_parts: list[PartSpec] = []
    for p in circuit.parts:
        if p.ref in positions:
            x, y = positions[p.ref]
            rot = rotations.get(p.ref, p.rotation_deg)
            new_parts.append(replace(p, at_mm=(x, y), rotation_deg=rot))
        else:
            new_parts.append(p)
    return replace(circuit, parts=new_parts)


def _connected_partners(
    ref: str, nets: list[NetSpec],
) -> list[tuple[str, str]]:
    """Return ``(partner_ref, partner_pad)`` pairs sharing any net
    with ``ref``. Each partner appearance on a shared net contributes
    one entry, so a 5-cap power rail produces 5 entries for the IC.

    Uniform random picks from this list. Pin-count weighting (favour
    big ICs as the "consumer") was tried and made things WORSE on
    the toy: caps locked onto U1's body, every move overlapped, none
    accepted. The uniform mix lets the optimizer drift around other
    caps too, which gives it more exploration paths to reach U1's
    pins without colliding head-on with U1's body.
    """
    partners: list[tuple[str, str]] = []
    for net in nets:
        node_refs = {r for r, _ in net.nodes}
        if ref not in node_refs:
            continue
        for r, pad in net.nodes:
            if r != ref:
                partners.append((r, pad))
    return partners


def _generate_move(
    rng: random.Random,
    cluster_refs: list[str],
    config: AutoplacerConfig,
    parts_by_ref: dict[str, PartSpec],
    nets: list[NetSpec],
    catalog: SymbolCatalog,
) -> tuple[str, dict[str, tuple[float, float]], dict[str, float]]:
    """Sample one candidate move from the move set.

    Returns ``(kind, position_overrides, rotation_overrides)``.

    Move types:

    - ``shift_toward``: pick a ref, pick one of its connected
      partners, shift one grid step toward that partner's CURRENT
      pin world-coord. Greedy — biases the search toward layouts
      where pin pairs are close. Random hill-climb with axis-uniform
      shifts wastes ~⅞ of moves pulling parts further from their
      consumers; directed shifts find the wirelength gradient in
      one step.
    - ``shift_random``: occasionally bypass the bias with a uniform
      ±X / ±Y kick. Lets the optimizer escape local pockets where
      every directed move overlaps with something.
    - ``swap``: exchange two refs' positions. Useful for permuting
      decouplers between consumer-pin sides.
    - ``rotate``: 2-pin passive only; flip between 0° and 90°.
    """
    if len(cluster_refs) < 2:
        move_kinds = ["shift_toward", "shift_random"]
    else:
        # ``teleport`` jumps a part directly to one of its consumer
        # pins' outward direction, bypassing the obstacle field that
        # blocks hill-climb shifts. Included in the rotation roughly
        # once every 5 picks — frequent enough to escape local
        # minima where shifts can't reach the partner pin, rare
        # enough that the optimizer still does fine-grained shift
        # refinement once parts are in the right neighbourhood.
        move_kinds = [
            "shift_toward", "shift_toward", "shift_toward",
            "shift_random", "swap", "teleport",
        ]
    if config.rotation_enabled:
        rotatable = [
            r for r in cluster_refs
            if _pin_count(parts_by_ref[r], catalog) < _COMPLEX_PIN_THRESHOLD
        ]
        if rotatable:
            move_kinds.append("rotate")
    kind = rng.choice(move_kinds)
    step = config.shift_step_mm
    if kind == "shift_toward":
        ref = rng.choice(cluster_refs)
        partners = _connected_partners(ref, nets)
        if not partners:
            kind = "shift_random"
        else:
            partner_ref, partner_pad = rng.choice(partners)
            partner_part = parts_by_ref.get(partner_ref)
            if partner_part is None:
                kind = "shift_random"
            else:
                target = _pin_world_position(partner_part, partner_pad, catalog)
                if target is None:
                    target = partner_part.at_mm
                cur_x, cur_y = parts_by_ref[ref].at_mm
                dx = target[0] - cur_x
                dy = target[1] - cur_y
                if abs(dx) < 0.5 and abs(dy) < 0.5:
                    kind = "shift_random"
                else:
                    sx = step * (1 if dx > 0 else -1) if abs(dx) >= abs(dy) else 0.0
                    sy = step * (1 if dy > 0 else -1) if abs(dy) > abs(dx) else 0.0
                    return kind, {ref: (cur_x + sx, cur_y + sy)}, {}
    if kind == "teleport":
        # Jump ``ref`` directly to one of its connected partner pins'
        # outward direction. Designed to escape the local-minimum
        # trap where directed shifts toward a partner keep bouncing
        # off intervening obstacles. Same accept gate applies — if
        # the destination clashes, ``score_schematic`` surfaces the
        # HARD and the optimizer rejects.
        #
        # Partner pool is FILTERED to partners with strictly more
        # library pins than the moving ref. Rationale: a 2-pin cap
        # on a GND rail with 5 other caps + D1 shouldn't teleport
        # to D1 (2 pins) — D1 isn't a consumer for that cap, it
        # just happens to share GND. Without this gate the
        # opt-14 / opt-15 runs reliably stranded C3 next to D1 via
        # one accepted GND-net teleport that ``label_over_annotation``
        # HARDs near LED bake in. Pin-count strict-greater is the
        # narrow filter that says "consumer pin only"; selecting
        # uniformly within that pool keeps the exploration breadth
        # of the original uniform pick.
        ref = rng.choice(cluster_refs)
        own_pc = _pin_count(parts_by_ref[ref], catalog)
        all_partners = _connected_partners(ref, nets)
        partners = [
            (pr, pp) for pr, pp in all_partners
            if _pin_count(parts_by_ref.get(pr), catalog) > own_pc
        ]
        if not partners:
            kind = "shift_random"
        else:
            partner_ref, partner_pad = rng.choice(partners)
            partner_part = parts_by_ref.get(partner_ref)
            if partner_part is None or not partner_part.symbol:
                kind = "shift_random"
            else:
                pin_world = _pin_world_position(
                    partner_part, partner_pad, catalog,
                )
                if pin_world is None:
                    kind = "shift_random"
                else:
                    try:
                        ux, uy = pin_outward_unit(
                            partner_part, partner_pad, catalog,
                        )
                    except Exception:
                        ux, uy = (1.0, 0.0)
                    # Snap the teleport target onto the placement
                    # grid so we don't introduce sub-grid offsets
                    # the placer's other passes assume are absent.
                    grid = config.shift_step_mm
                    tx = pin_world[0] + ux * _TELEPORT_PROXIMITY_MM
                    ty = pin_world[1] + uy * _TELEPORT_PROXIMITY_MM
                    tx = round(tx / grid) * grid
                    ty = round(ty / grid) * grid
                    return kind, {ref: (tx, ty)}, {}
    if kind == "shift_random":
        ref = rng.choice(cluster_refs)
        dx, dy = rng.choice(
            ((step, 0.0), (-step, 0.0), (0.0, step), (0.0, -step))
        )
        old_x, old_y = parts_by_ref[ref].at_mm
        return kind, {ref: (old_x + dx, old_y + dy)}, {}
    if kind == "swap":
        a, b = rng.sample(cluster_refs, 2)
        pa = parts_by_ref[a].at_mm
        pb = parts_by_ref[b].at_mm
        return kind, {a: pb, b: pa}, {}
    # rotate
    ref = rng.choice(rotatable)
    cur = parts_by_ref[ref].rotation_deg
    new = rng.choice(
        tuple(r for r in _ROTATIONS_FOR_PASSIVES if abs(r - cur) > 0.5)
    )
    return kind, {}, {ref: new}


def _pin_count(part: Optional[PartSpec], catalog: SymbolCatalog) -> int:
    """Pad count from the library symbol, or 0 if not found. Library
    misses are treated as low pin count so the optimizer doesn't
    refuse to rotate parts whose symbol it can't resolve — better to
    over-permit than block convergence on a catalog gap. ``None``
    parts return 0 so callers can pass dict lookups directly."""
    if part is None or not part.symbol:
        return 0
    try:
        return len(catalog.pin_numbers(part.symbol))
    except Exception:
        return 0


def _evaluate(
    circuit: CircuitSpec,
    positions: dict[str, tuple[float, float]],
    rotations: dict[str, float],
    catalog: SymbolCatalog,
    work_dir: Path,
    emit_callback: Callable[[CircuitSpec, Path], None],
    iter_idx: int,
    restrict_to_refs: Optional[set[str]],
) -> _Eval:
    """Apply trial placement, emit, score, compute the Manhattan
    cost.

    The cost is **HPWL** (sum of per-net Manhattan bounding-box
    distance) — the "true Manhattan distance" metric. The emitter's
    give-up-to-label fallback is orthogonal: it changes whether the
    distance is rendered as a drawn wire or per-pin labels, but the
    underlying Manhattan distance the optimizer minimizes is the
    same either way. Using HPWL gives the optimizer a smooth
    gradient even when most nets emit as labels (which would
    saturate :func:`compute_emitted_wire_length` to a near-constant
    "all-stubs" value with no signal to climb).
    """
    trial_circuit = _apply_trial(circuit, positions, rotations)
    sch_path = work_dir / f"trial_{iter_idx:05d}.kicad_sch"
    emit_callback(trial_circuit, sch_path)
    # Gap-2 (critical-net proximity): pass the trial circuit so
    # score_schematic auto-derives critical_attachments and folds
    # CRITICAL_ATTACH_FAR into the lex tuple. Without ``spec=`` the
    # hill-climb's objective is blind to decoupler/oscillator
    # placement intent — the constructive pin-side seed then never
    # "sticks" because snapping a cap to its pin doesn't improve any
    # scored kind. With it, decoupler-far (SOFT) and oscillator/
    # load-cap-far (HARD) are in the acceptance key, so the optimizer
    # actively pulls caps/crystals onto their consumer pins.
    #
    # detect_net_merge=True makes the accept gate ERC-merge-aware: a
    # move that bonds two nets on one wire component (multiple_net_names)
    # registers as a LETHAL so the optimizer rejects it. Without it the
    # scorer is blind to coincidence merges and the hill-climb lands
    # ERC-shorting layouts (bq25622 +3V3/SDA, GND/STAT_DRV).
    #
    # Phase 4 (2026-06-09): score_schematic now defaults the wire_over_pin_stub
    # / wire_body_lethal detectors ON (the canonical sch_gd artifact-lethal
    # surface). This LEGACY build_sch hill-climb explicitly keeps them OFF: it
    # runs on solar_charger, which has un-fixed pin-stub rakes the sch_gd path
    # drives to 0 but this placer does not — promoting them to LETHAL in the
    # accept key would change its accepted-move set (perturbing build_sch
    # emission / goldens). The accept gate stays net-merge-only, exactly as
    # before Phase 4.
    # SR-1559: detect_text_eclipse defaults ON in score_schematic now; this LEGACY
    # accept gate keeps it OFF for the same reason it keeps the two above OFF —
    # promoting a class in the accept key changes build_sch's accepted-move set.
    score = score_schematic(
        sch_path, spec=trial_circuit, detect_net_merge=True,
        detect_wire_over_pin_stub=False, detect_wire_body_lethal=False,
        detect_text_eclipse=False,
    )
    wire_length = compute_hpwl(
        trial_circuit, catalog, restrict_to_refs,
    )
    return _Eval(
        positions=dict(positions),
        rotations=dict(rotations),
        score=score,
        wire_length_mm=wire_length,
    )


def constructive_initial_placement(
    *,
    cluster_refs: list[str],
    circuit: CircuitSpec,
    catalog: SymbolCatalog,
    proximity_mm: float = _TELEPORT_PROXIMITY_MM,
) -> tuple[dict[str, tuple[float, float]], dict[str, float]]:
    """Pin-side-aware seed placement for a cluster.

    For each ``cluster_refs`` member:

    1. Find the partner with the most library pins (the "consumer"
       IC — caps and resistors aren't consumers).
    2. Pick the consumer-side pin that's actually on this ref's net
       (e.g., for a VBUS-net cap whose consumer is U1, use U1's pin
       on that net).
    3. Place the ref at ``pin_world + outward * proximity``.

    When multiple refs share the SAME consumer pin (e.g. C1 and C2
    both decoupling VBUS through pin 18), the second and further ones
    are staggered along the perpendicular axis so they don't all
    occupy the same square.

    Refs without an IC partner (or whose only partners are smaller-
    pin-count parts) keep their current position from ``circuit`` —
    this leaves resistors / LEDs that aren't decouplers alone, since
    the construction has no good target for them.

    Returns ``(positions, rotations)`` ready to merge into a trial
    circuit. Hill-climb can then refine. Replaces the "stretched-
    cluster" starting point with a tightly-anchored one in O(refs);
    on a 10-part cluster this is microseconds.
    """
    parts_by_ref = {p.ref: p for p in circuit.parts}
    positions: dict[str, tuple[float, float]] = {}
    rotations: dict[str, float] = {}

    # First pass: figure out each ref's preferred (consumer_ref,
    # consumer_pad). Collect into a per-(consumer, pad) list so the
    # second pass can stagger siblings.
    targets: dict[str, tuple[str, str]] = {}
    for ref in cluster_refs:
        part = parts_by_ref.get(ref)
        if part is None or not part.symbol:
            continue
        best_partner: Optional[tuple[str, str, int]] = None
        for net in circuit.nets:
            node_refs = {r for r, _ in net.nodes}
            if ref not in node_refs:
                continue
            for partner_ref, partner_pad in net.nodes:
                if partner_ref == ref:
                    continue
                partner_part = parts_by_ref.get(partner_ref)
                if partner_part is None:
                    continue
                pc = _pin_count(partner_part, catalog)
                if best_partner is None or pc > best_partner[2]:
                    best_partner = (partner_ref, partner_pad, pc)
        if best_partner is None:
            continue
        # Only treat partners with strictly more pins than this ref
        # as a "consumer". A 2-pin cap on a net with another 2-pin
        # cap shouldn't try to anchor on the other cap.
        own_pc = _pin_count(part, catalog)
        if best_partner[2] <= own_pc:
            continue
        targets[ref] = (best_partner[0], best_partner[1])

    siblings: dict[tuple[str, str], list[str]] = {}
    for ref, (cref, cpad) in targets.items():
        siblings.setdefault((cref, cpad), []).append(ref)

    # Second pass: compute world target per ref, stagger by sibling
    # index. The stagger axis is perpendicular to the pin's outward
    # direction so caps spread out along the consumer's body edge,
    # not stacked on top of each other.
    grid = PLACEMENT_GRID
    sibling_step_mm = max(grid, 2.0 * grid)  # 5.08 mm — one symbol slot
    for (cref, cpad), refs_at_pin in siblings.items():
        consumer_part = parts_by_ref.get(cref)
        if consumer_part is None:
            continue
        pin_world = _pin_world_position(consumer_part, cpad, catalog)
        if pin_world is None:
            continue
        try:
            ux, uy = pin_outward_unit(consumer_part, cpad, catalog)
        except Exception:
            ux, uy = (1.0, 0.0)
        # Perpendicular to outward — used to spread siblings.
        if abs(ux) >= abs(uy):
            px, py = (0.0, 1.0)
        else:
            px, py = (1.0, 0.0)
        for i, ref in enumerate(sorted(refs_at_pin)):
            half = (i + 1) // 2
            sign = 1.0 if i % 2 == 1 else (-1.0 if i > 0 else 0.0)
            offset = half * sibling_step_mm * sign
            tx = pin_world[0] + ux * proximity_mm + px * offset
            ty = pin_world[1] + uy * proximity_mm + py * offset
            tx = round(tx / grid) * grid
            ty = round(ty / grid) * grid
            positions[ref] = (tx, ty)
            rotations[ref] = parts_by_ref[ref].rotation_deg

    # Post-construction body separation. Two caps targeting adjacent
    # consumer pins (e.g. R1 → U1.pin13, R2 → U1.pin12, world Y
    # 2.54 mm apart) get placed inside each other's keepout halo
    # because the pin-spacing is finer than the body keepout. Walk
    # all pairs, push the second-of-each-pair outward along the
    # half-extent axis until they clear. This is bounded by the
    # number of refs we just placed (small) and runs once.
    he: dict[str, tuple[float, float]] = {}
    for ref in positions:
        part = parts_by_ref[ref]
        lib = part.symbol
        if not lib:
            he[ref] = (5.0, 5.0)
            continue
        try:
            he[ref] = label_aware_half_extents(part, lib, catalog)
        except Exception:
            he[ref] = (5.0, 5.0)
    ordered = sorted(positions.keys())
    for _sweep in range(4):  # a few sweeps to settle chains of pushes
        any_pushed = False
        for i, a in enumerate(ordered):
            ax, ay = positions[a]
            ahw, ahh = he[a]
            for b in ordered[i + 1:]:
                bx, by = positions[b]
                bhw, bhh = he[b]
                dx = ax - bx
                dy = ay - by
                ox = (ahw + bhw) - abs(dx)
                oy = (ahh + bhh) - abs(dy)
                if ox <= 0 or oy <= 0:
                    continue
                # Push along the smaller-overlap axis so we don't
                # cross the consumer pin row pointlessly. The push
                # is shared 50/50 so neither ref drifts too far
                # from its original target; constructive intent is
                # preserved as much as keepout allows.
                if ox <= oy:
                    push = ox + grid
                    sign = 1.0 if dx >= 0 else -1.0
                    positions[a] = (ax + sign * push / 2, ay)
                    positions[b] = (bx - sign * push / 2, by)
                else:
                    push = oy + grid
                    sign = 1.0 if dy >= 0 else -1.0
                    positions[a] = (ax, ay + sign * push / 2)
                    positions[b] = (bx, by - sign * push / 2)
                # Snap to grid.
                positions[a] = (
                    round(positions[a][0] / grid) * grid,
                    round(positions[a][1] / grid) * grid,
                )
                positions[b] = (
                    round(positions[b][0] / grid) * grid,
                    round(positions[b][1] / grid) * grid,
                )
                any_pushed = True
        if not any_pushed:
            break

    return positions, rotations


@dataclass(frozen=True)
class OptimizeResult:
    """Optimizer outcome — what changed and by how much."""
    positions: dict[str, tuple[float, float]]
    rotations: dict[str, float]
    initial_key: AcceptanceKey
    final_key: AcceptanceKey
    accepted_moves: int
    total_evals: int
    final_sch_path: Optional[Path]


def optimize_cluster(
    *,
    cluster_name: str,
    cluster_refs: list[str],
    circuit: CircuitSpec,
    catalog: SymbolCatalog,
    emit_callback: Callable[[CircuitSpec, Path], None],
    work_dir: Path,
    config: AutoplacerConfig = AutoplacerConfig(),
) -> OptimizeResult:
    """Hill-climb part positions / rotations within one cluster.

    Args:
        cluster_name: human label for logging; not used in math.
        cluster_refs: refs whose positions / rotations may move. Refs
            not in this list stay frozen at their current circuit
            values. This is what makes the function parallelizable:
            each cluster's optimizer sees the full circuit but only
            mutates its own refs.
        circuit: starting circuit. ``circuit.parts`` provides initial
            positions + rotations.
        catalog: symbol catalog for pin lookups (HPWL needs world
            pin positions).
        emit_callback: ``(circuit, sch_path) → None``. The caller
            decides which schematic emitter to invoke and with what
            flags; the autoplacer just hands it a trial circuit and
            a destination path. This is how the toy/solar_charger
            callers thread their own ``build_sch`` invocation
            (extra_lib_symbols, hierarchical settings, etc.).
        work_dir: scratch directory for intermediate ``.kicad_sch``
            files. Each candidate emit goes to a numbered file so a
            debug session can replay the trajectory. Pass a unique
            directory per parallel worker.
        config: tuning knobs — see :class:`AutoplacerConfig`.

    Returns an :class:`OptimizeResult` whose ``positions`` /
    ``rotations`` are the BEST seen, NOT the last iterate (a stalled
    final iteration may have rejected several moves).

    Acceptance discipline: a candidate is accepted iff its
    ``(lex_tuple, hpwl)`` is strictly less than the current best's
    by lexicographic ordering. Lex first means wirelength reductions
    never trade against a new LETHAL or HARD. SOFT and COSMETIC
    drifts are also blocked — relaxing those is a follow-up.
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    parts_by_ref = {p.ref: p for p in circuit.parts}
    cluster_set = set(cluster_refs)
    rng = random.Random(config.seed)

    # Grid-snap the baseline. Spec ``at_mm`` are usually "nice" mm
    # values (110, 95, …) NOT on the 2.54 mm placement grid, and every
    # move type either adds a grid-multiple delta (shift_*), snaps
    # (teleport/constructive), or swaps — so an off-grid base stays
    # off-grid forever, putting the anchor chip's pins (and thus every
    # wire end touching them) off the connection grid. KiCad ERC then
    # flags endpoint_off_grid on the whole sheet. Snapping the baseline
    # once propagates on-grid through the entire search (grid-delta
    # moves preserve it). The displacement is <half a grid, so the
    # baseline lex/proximity is unchanged in practice.
    init_positions = {
        r: _snap_grid(parts_by_ref[r].at_mm) for r in cluster_refs
    }
    init_rotations = {r: parts_by_ref[r].rotation_deg for r in cluster_refs}
    # Capture the baseline lex/wirelength at the placer-supplied
    # starting layout — that's what the caller saw when they looked
    # at the placer's render, and ``initial_key`` should reflect it
    # so the optimizer's improvement is reported against the right
    # zero. The constructive pre-pass below will then jump the
    # working state away from this point, but we still report
    # against it.
    baseline = _evaluate(
        circuit, init_positions, init_rotations, catalog,
        work_dir, emit_callback, iter_idx=0,
        restrict_to_refs=cluster_set,
    )
    initial_key = baseline.acceptance_key
    best = baseline

    # Constructive pre-pass: pin every cap / resistor to its consumer
    # pin's outward direction. The hill-climb then refines from there
    # instead of from the stretched layout the upstream placer left.
    # ONLY adopt the constructive layout if it doesn't worsen lex
    # vs baseline — if construction picked a "consumer" pin that
    # belongs to a part in a DIFFERENT cluster (e.g. led-cluster's
    # D1 finding U1 in charger as its highest-pin partner), the
    # construction would drag the cluster across the sheet and
    # multiply HARDs. Keeping baseline in that case lets the
    # hill-climb refine from a known-OK state instead.
    constructive_adopted = False
    if config.use_constructive_init:
        cons_pos, cons_rot = constructive_initial_placement(
            cluster_refs=cluster_refs,
            circuit=circuit,
            catalog=catalog,
        )
        if cons_pos:
            trial_positions = dict(init_positions)
            trial_rotations = dict(init_rotations)
            trial_positions.update(cons_pos)
            trial_rotations.update(cons_rot)
            cons_eval = _evaluate(
                circuit, trial_positions, trial_rotations, catalog,
                work_dir, emit_callback, iter_idx=1,
                restrict_to_refs=cluster_set,
            )
            if cons_eval.acceptance_key <= best.acceptance_key:
                best = cons_eval
                constructive_adopted = True

    accepted = 0
    total_evals = 2 if config.use_constructive_init else 1
    stall = 0
    # Track the latest emitted path for the BEST evaluation so the
    # caller can hand it straight to the renderer without re-emitting.
    best_sch_path: Optional[Path] = (
        work_dir / "trial_00001.kicad_sch"
        if constructive_adopted
        else work_dir / "trial_00000.kicad_sch"
    )

    # Working circuit tracks the BEST state. Every accepted move
    # commits into this circuit; rejected moves leave it alone.
    working_circuit = _apply_trial(circuit, best.positions, best.rotations)
    working_parts_by_ref = {p.ref: p for p in working_circuit.parts}

    start_iter = 2 if config.use_constructive_init else 1
    for it in range(start_iter, config.max_iters + start_iter):
        kind, pos_override, rot_override = _generate_move(
            rng, cluster_refs, config,
            working_parts_by_ref, circuit.nets, catalog,
        )
        if not pos_override and not rot_override:
            continue
        # Build the trial positions / rotations dict by overlaying the
        # move onto the best-so-far. Crucially we copy the CURRENT
        # best, not the original — so successive accepted moves stack.
        trial_positions = dict(best.positions)
        trial_rotations = dict(best.rotations)
        trial_positions.update(pos_override)
        trial_rotations.update(rot_override)

        candidate = _evaluate(
            working_circuit,
            trial_positions, trial_rotations, catalog,
            work_dir, emit_callback, iter_idx=it,
            restrict_to_refs=cluster_set,
        )
        total_evals += 1
        if candidate.acceptance_key < best.acceptance_key:
            best = candidate
            best_sch_path = work_dir / f"trial_{it:05d}.kicad_sch"
            working_circuit = _apply_trial(
                working_circuit, candidate.positions, candidate.rotations,
            )
            working_parts_by_ref = {p.ref: p for p in working_circuit.parts}
            accepted += 1
            stall = 0
        else:
            stall += 1
            if stall >= config.stall_iters:
                break

    return OptimizeResult(
        positions=best.positions,
        rotations=best.rotations,
        initial_key=initial_key,
        final_key=best.acceptance_key,
        accepted_moves=accepted,
        total_evals=total_evals,
        final_sch_path=best_sch_path,
    )


def optimize_cluster_multirestart(
    *,
    cluster_name: str,
    cluster_refs: list[str],
    circuit: CircuitSpec,
    catalog: SymbolCatalog,
    emit_callback: Callable[[CircuitSpec, Path], None],
    work_dir: Path,
    config: AutoplacerConfig = AutoplacerConfig(),
    n_restarts: int = 4,
) -> OptimizeResult:
    """Run :func:`optimize_cluster` ``n_restarts`` times with seeds
    ``{config.seed, config.seed+1, …}`` and return the best.

    Hill-climb with the autorouter accept gate is greedy: every move
    must strictly improve ``(lex, hpwl)``, so once the optimizer
    settles in a basin it never leaves. Different random seeds
    explore different basins; for any problem with multiple local
    minima — which is every interesting placement problem —
    multi-restart is the cheapest way to widen the search.

    Each restart gets its own ``work_dir/seed_<n>/`` so trial files
    don't collide. Sequential today; ``concurrent.futures.Process
    PoolExecutor.map`` over this loop is straightforward once the
    ``emit_callback`` closure is made pickleable (functools.partial
    over a module-level emit function).

    The "by cluster to enable a high level of parallelization" design
    note: ``optimize_cluster`` is already pure over its inputs, so
    *clusters* can run in parallel even without parallelizing
    restarts inside one cluster. Two layers of parallelism on tap.
    """
    if n_restarts < 1:
        raise ValueError(f"n_restarts must be ≥ 1, got {n_restarts}")
    best_result: Optional[OptimizeResult] = None
    for i in range(n_restarts):
        seed = config.seed + i
        restart_cfg = replace(config, seed=seed)
        restart_dir = work_dir / f"seed_{seed}"
        result = optimize_cluster(
            cluster_name=cluster_name,
            cluster_refs=cluster_refs,
            circuit=circuit,
            catalog=catalog,
            emit_callback=emit_callback,
            work_dir=restart_dir,
            config=restart_cfg,
        )
        if best_result is None or result.final_key < best_result.final_key:
            best_result = result
    assert best_result is not None
    return best_result
