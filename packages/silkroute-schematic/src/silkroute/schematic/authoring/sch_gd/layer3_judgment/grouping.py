"""Build the LayoutPlan from grouping + flow intent (migration Step 8).

The judgment layer: decide functional grouping (which parts form a block) and
the coarse block order, and express flow intent as separation constraints. The
lower layers realize it — placement seeds parts by block and keeps blocks apart
(the fix for the cramped, subsystem-overlapping layouts the first sample run
exposed), routing/wire-label consume the same plan.

Grouping source, in priority order:
  1. explicit ``part.subsystem`` hints (the corpus uses these);
  2. else Louvain communities via ``subsystem_inference.infer_subsystems_from_nets``;
  3. else a single block.

Flow constraints (``SepConstraint``s the placement solver enforces) are emitted
only where they're actually derivable:
  - signal flow L→R needs per-net driver/consumer direction. The hand-authored
    specs carry none, so none are emitted here (the code path exists + is tested
    on a synthetic). When ``NetSpec.direction`` is populated it would slot in.
  - supply-up / ground-down is a *symbol orientation* concern, not part
    placement, so it is deliberately NOT a placement constraint here.

So on the current corpus the plan's value is grouping + block order; the
inter-block separation is realized by the placement seeder (see glue), which is
what the findings called for.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Optional

from ..diagnostics import Diagnostics
from ..ir import AlignConstraint, Axis, Block, BlockKind, LayoutPlan, NetGraph, SepConstraint


def build_layout_plan(graph: NetGraph, *, diag: Optional[Diagnostics] = None) -> LayoutPlan:
    """Produce the LayoutPlan that drives placement (and, later, templates)."""
    spec = graph.spec
    parts = list(getattr(spec, "parts", []) or [])
    if not parts:
        return LayoutPlan()

    groups = _group_parts(spec, parts)
    merged_groups = _merge_support_blocks(spec, groups, diag,
                                          invented=_invented_block_ids(parts, groups))
    merged_support = merged_groups != groups  # a support appendage was folded in
    groups = merged_groups

    # Block order drives the placement seeder's left→right bands (glue
    # _seed_by_block + block-tiling). Default is deterministic alphabetical;
    # R12 (flow) upgrades it to source→sink topological order WHEN nets carry
    # ``driver`` direction (opt-in — designs without it are byte-unchanged, so
    # solar_charger and the unannotated fixtures keep alphabetical).
    block_order = _flow_ordered_blocks(spec, groups, diag)
    sheet_of = {p.ref: (getattr(p, "sheet", None) or "/") for p in parts}

    blocks: list[Block] = []
    for gid in block_order:
        members = tuple(sorted(r for r, g in groups.items() if g == gid))
        # A block lives on the sheet of its (sorted-first) member.
        sheet = sheet_of.get(members[0], "/") if members else "/"
        blocks.append(Block(id=gid, member_refs=members, kind=BlockKind.CLUSTER, sheet=sheet))
        if diag is not None:
            diag.record(
                component="grouping", subject=gid, decision="block",
                rule="subsystem_or_louvain",
                rationale=f"{len(members)} parts grouped into block {gid!r}",
                features={"size": len(members)},
            )

    flow = _flow_constraints(spec, diag)

    return LayoutPlan(blocks=blocks, flow_constraints=flow,
                      block_order=list(block_order), merged_support=merged_support)


def _group_parts(spec, parts) -> dict[str, str]:
    """Map ref → block id, preferring explicit subsystem hints."""
    sub_of = {p.ref: (getattr(p, "subsystem", None) or None) for p in parts}
    if any(v for v in sub_of.values()):
        return {ref: (sub or "misc") for ref, sub in sub_of.items()}
    # Fall back to Louvain net-graph communities.
    try:
        from ...subsystem_inference import infer_subsystems_from_nets

        res = infer_subsystems_from_nets(spec)
        return {p.ref: res.subsystems.get(p.ref, "misc") for p in parts}
    except Exception:
        return {p.ref: "main" for p in parts}


def _invented_block_ids(parts, groups: dict) -> frozenset:
    """The block ids ``_group_parts`` MADE UP, as opposed to took from the spec (SR-2003).

    ``_group_parts`` has exactly three sources of a name the spec never wrote: the
    Louvain communities (``subsystem_N``), the ``misc`` bucket for a part with no
    hint on a spec that hints others, and the ``main`` single-block fallback. Every
    other id is some part's own ``subsystem``. So an id is invented iff no part in
    the spec carries it — which is a statement about where the name came from, not
    about what it looks like: a spec that names a subsystem ``subsystem_0`` (or
    ``misc``) owns that name."""
    spec_names = {getattr(p, "subsystem", None) for p in parts}
    return frozenset(g for g in groups.values() if g not in spec_names)


def _net_iter(spec):
    """Yield (net_name, [(ref, pad)...]) for spec nets — accepts NetSpec objects or dicts."""
    nets = getattr(spec, "nets", None)
    if nets is None and isinstance(spec, dict):
        nets = spec.get("nets", [])
    for net in (nets or []):
        if isinstance(net, dict):
            name, nodes = net.get("name", ""), net.get("nodes", [])
        else:
            name, nodes = getattr(net, "name", ""), getattr(net, "nodes", [])
        refs = []
        for node in (nodes or []):
            ref = node[0] if isinstance(node, (list, tuple)) else getattr(node, "ref", None)
            pad = node[1] if isinstance(node, (list, tuple)) else getattr(node, "pad", None)
            if ref is not None:
                refs.append((ref, pad))
        yield name, refs


def _merge_support_blocks(spec, groups: dict, diag: Optional[Diagnostics],
                          *, invented: frozenset = frozenset()) -> dict:
    """Merge a SUPPORT-ONLY block — one whose every member is a ≤2-pin part (an R/C/L/
    D/LED indicator or support appendage, NO multi-pin IC) — into the block it shares
    the most nets with, and record the host on ``part.layout_group`` so the serializer's
    subsystem-box / keepout (which read it through ``layout_group_of``) treat the merged
    parts as part of the host (else a stale box is drawn at their new spots and overlaps
    it). NOT on ``part.subsystem`` (SR-1992): that is what the spec said, and the symbol's
    ``Subsystem`` property is emitted from it — writing the host there shipped
    ``Subsystem: subsystem_0`` on parts whose spec named no subsystem, and renamed the
    ones it did name (bq25622_charger's ``led`` pair came out ``charger``).

    Keeps a small LED/indicator string clustered WITH the IC it hangs off, instead of
    flung into its own far sheet box (bq25622 D1+R3 off U1's STAT pin; gold keeps it by
    the STAT pin). A block containing ANY multi-pin IC is never merged, so genuine
    multi-subsystem designs (signal_bus mcu/dac, dual_ldo's two LDOs, signal_chain's
    sensor/gain/adc) are untouched — across the corpus this fires ONLY on bq25622. A
    single-block design has nothing to merge. ``parse_spec`` rebuilds parts per
    ``run_on_spec`` call, so the ``part.layout_group`` write never leaks across calls.
    Pin counts come from the netlist (distinct pads per ref).

    ``invented`` (SR-2003) is the set of block ids the grouping made up; a fold into one
    is recorded on ``part.layout_group_invented`` so the cluster box drawn around the
    folded parts carries no title (``spec_model.untitled_layout_groups``)."""
    block_members: dict[str, list[str]] = defaultdict(list)
    for ref, g in groups.items():
        block_members[g].append(ref)
    if len(block_members) < 2:
        return groups

    pins: dict[str, set] = defaultdict(set)
    ref_nets: dict[str, set] = defaultdict(set)
    for name, refs in _net_iter(spec):
        for ref, pad in refs:
            pins[ref].add(pad)
            ref_nets[ref].add(name)

    part_of = {p.ref: p for p in (getattr(spec, "parts", None) or [])}
    out = dict(groups)
    # One pass suffices on the corpus; loop so a chain of appendages resolves, and
    # never merge INTO another support-only block (don't collapse two appendages).
    for _ in range(len(block_members)):
        bm: dict[str, list[str]] = defaultdict(list)
        for ref, g in out.items():
            bm[g].append(ref)
        if len(bm) < 2:
            break
        merged_one = False
        for g in sorted(bm):
            members = bm[g]
            if not all(len(pins.get(r, ())) <= 2 for r in members):
                continue  # has an IC → a real subsystem, keep it
            gnets = set().union(*(ref_nets[r] for r in members)) if members else set()
            best, best_score = None, 0
            for h in sorted(bm):
                if h == g:
                    continue
                hmembers = bm[h]
                if all(len(pins.get(r, ())) <= 2 for r in hmembers):
                    continue  # don't merge into another appendage
                hnets = set().union(*(ref_nets[r] for r in hmembers)) if hmembers else set()
                score = len(gnets & hnets)
                if score > best_score:
                    best, best_score = h, score
            if best is not None and best_score > 0:
                for r in members:
                    out[r] = best
                    p = part_of.get(r)
                    if p is not None:
                        try:
                            p.layout_group = best
                            p.layout_group_invented = best in invented
                        except Exception:
                            pass
                if diag is not None:
                    diag.record(component="grouping", subject=g, decision="merged",
                                rule="support_block_into_neighbour",
                                rationale=f"support-only block {g!r} ({sorted(members)}) "
                                          f"merged into {best!r} ({best_score} shared nets)")
                merged_one = True
                break
        if not merged_one:
            break
    return out



# R13: center-to-center x floor between a net's driver and each consumer. 8 grid
# units — enough to force reading order without dictating spacing (springs set
# the ideal, non-overlap keeps bodies clear). Center-based because Layer 3 has
# no body geometry.
_FLOW_GAP_MM = 10.16


def derive_rail_bank_alignment(spec, diag=None) -> list:
    """SR-831 (opt-in, ``align_rail_banks``): same-net-signature 2-pin passives
    are an interchangeable BANK — draw them as one row.

    Signature = the frozenset of nets a part touches. Parts with exactly two
    connected pads, identical signatures, at least one non-ground supply net in
    the signature, and ≥2 members form a group that gets an
    ``AlignConstraint(axis=Y)`` (one row across the L→R flow axis).

    Deliberately NOT emitted by default: the hand corpus draws quad-decoupled
    ICs with per-pin caps on FOUR sides (mcu_quad_decoupling's hand
    ``rail_lines`` is 7, not 1), so "bank ⇒ row" is a per-design judgment —
    exactly what the lever machinery can now arbitrate using the regularity
    metrics this issue added.
    """
    from silkroute.core.authoring.sch.net_roles import is_ground_net, is_power_net

    def _is_rail(name: str) -> bool:
        if not name or is_ground_net(name):
            return False
        return is_power_net(name) or is_power_net(name.split("_")[0])

    nets = getattr(spec, "nets", None)
    if nets is None and isinstance(spec, dict):
        nets = spec.get("nets", [])
    nets_of: dict[str, set[str]] = {}
    pads_of: dict[str, set[str]] = {}
    for net in (nets or []):
        is_dict = isinstance(net, dict)
        name = (net.get("name") if is_dict else getattr(net, "name", "")) or ""
        node_list = (net.get("nodes") if is_dict else getattr(net, "nodes", [])) or []
        for node in node_list:
            ref = node[0] if isinstance(node, (list, tuple)) else getattr(node, "ref", None)
            pad = node[1] if isinstance(node, (list, tuple)) else getattr(node, "pad", None)
            if ref is None:
                continue
            nets_of.setdefault(ref, set()).add(name)
            pads_of.setdefault(ref, set()).add(str(pad))

    groups: dict[frozenset, list[str]] = {}
    for ref, sig in nets_of.items():
        if len(pads_of.get(ref, ())) != 2:
            continue
        if not any(_is_rail(n) for n in sig):
            continue
        groups.setdefault(frozenset(sig), []).append(ref)

    out = []
    for sig in sorted(groups, key=sorted):
        members = tuple(sorted(groups[sig]))
        if len(members) < 2:
            continue
        out.append(AlignConstraint(
            refs=members, axis=Axis.Y,
            reason=f"rail bank {sorted(sig)}: {len(members)} identical taps"))
        if diag is not None:
            diag.record(component="grouping", subject=",".join(members),
                        decision="align", rule="rail_bank_row",
                        rationale=f"bank row: {members} share signature "
                                  f"{sorted(sig)}")
    return out


def _flow_constraints(spec, diag) -> list:
    """R13 (part-level flow, SR-834): emit L→R x-separations from net ``driver``.

    R12 orders whole *blocks* source→sink, so a single-block design — most small
    boards — used to get zero directional intent: where the input connector, the
    IC, and the output connector land relative to each other was a spring
    accident. For each net carrying ``driver: "<ref>/<pad>"``, every other
    member part is constrained ``consumer.x - driver.x >= _FLOW_GAP_MM``, so the
    sheet reads source → transform → sink left-to-right (the hand-gold pattern).

    Same opt-in contract as R12: no ``driver`` annotations → no constraints →
    byte-identical output. Ground nets are skipped even if annotated (they span
    the sheet and carry no L→R intent), and a driver cycle (A drives B's net, B
    drives A's) drops ALL flow constraints deterministically rather than handing
    the solver an infeasible system.
    """
    from .._util import _is_ground

    parts = getattr(spec, "parts", None)
    if parts is None and isinstance(spec, dict):
        parts = spec.get("parts", [])
    known = {p["ref"] if isinstance(p, dict) else p.ref for p in (parts or [])}
    nets = getattr(spec, "nets", None)
    if nets is None and isinstance(spec, dict):
        nets = spec.get("nets", [])

    by_pair: dict[tuple[str, str], SepConstraint] = {}
    for net in (nets or []):
        is_dict = isinstance(net, dict)
        driver = net.get("driver") if is_dict else getattr(net, "driver", None)
        if not driver:
            continue
        name = net.get("name") if is_dict else getattr(net, "name", None)
        if _is_ground(name):
            continue
        dref = str(driver).split("/")[0]
        if dref not in known:
            continue
        node_list = net.get("nodes") if is_dict else getattr(net, "nodes", [])
        consumers = sorted({
            (node[0] if isinstance(node, (list, tuple)) else getattr(node, "ref", None))
            for node in (node_list or [])
        } - {dref, None})
        for cref in consumers:
            if cref not in known or (dref, cref) in by_pair:
                continue
            by_pair[(dref, cref)] = SepConstraint(
                a=dref, b=cref, axis=Axis.X, min_gap=_FLOW_GAP_MM,
                reason=f"R13 flow: {name} driver {dref} left of {cref}")

    if not by_pair:
        return []
    # Cycle safety (mirrors R12): an infeasible pair set would make the two
    # projections fight forever. Kahn over the ref digraph; on a cycle, emit
    # nothing and say so.
    refs = sorted({r for pair in by_pair for r in pair})
    if _has_cycle(refs, set(by_pair)):
        if diag is not None:
            diag.record(component="grouping", subject="(sheet)", decision="skipped",
                        rule="flow_lr_from_driver",
                        rationale="driver annotations form a cycle; no part-level "
                                  "flow constraints emitted (R13)")
        return []
    out = [by_pair[k] for k in sorted(by_pair)]
    if diag is not None:
        diag.record(component="grouping", subject="(sheet)", decision="flow",
                    rule="flow_lr_from_driver",
                    rationale=f"R13: {len(out)} part-level L→R separations from "
                              f"net driver annotations",
                    features={"pairs": [f"{c.a}<{c.b}" for c in out]})
    return out


def _has_cycle(refs: list, edges: set) -> bool:
    """True iff the driver→consumer digraph has a cycle. ``_topo_order`` falls
    back to alphabetical on a cycle (same length as input), so cycle detection
    needs its own pass: Kahn, counting emitted nodes."""
    succ: dict[str, set] = {r: set() for r in refs}
    indeg: dict[str, int] = dict.fromkeys(refs, 0)
    for a, b in edges:
        if b not in succ[a]:
            succ[a].add(b)
            indeg[b] += 1
    queue = [r for r in refs if indeg[r] == 0]
    seen = 0
    while queue:
        r = queue.pop()
        seen += 1
        for c in succ[r]:
            indeg[c] -= 1
            if indeg[c] == 0:
                queue.append(c)
    return seen != len(refs)


def _flow_ordered_blocks(spec, groups: dict, diag: Optional[Diagnostics]) -> list:
    """R12 (flow): order blocks source→sink (left→right) from net ``driver``
    direction; fall back to alphabetical when no direction is present.

    The hand gold lays subsystems out in signal-flow order (signal_bus: MCU
    source left → DAC sink right; dual_ldo: 3V3 regulator left → 1V8 right), but
    our default ``sorted(block ids)`` is alphabetical ("dac"<"mcu",
    "vdd_1v8"<"vdd_3v3") → reversed. Flow direction is read from the EXISTING
    ``NetSpec.driver`` ("<ref>/<pad>") field: the driver's block is upstream of
    every OTHER block on that net. We build a block DAG of those edges and
    topologically sort it, breaking ties alphabetically for determinism.

    OPT-IN + safe: a net with no ``driver`` contributes no edge, so a design that
    annotates nothing (solar_charger, every unannotated fixture) yields no edges
    and returns the byte-identical alphabetical order. Power rails (VCC/GND) are
    deliberately left undriven — they span all blocks and carry no L→R intent.
    A cycle (conflicting drivers) falls back to alphabetical rather than guess."""
    alpha = sorted(set(groups.values()))
    nets = getattr(spec, "nets", None)
    if nets is None and isinstance(spec, dict):
        nets = spec.get("nets", [])
    edges: set[tuple[str, str]] = set()
    for net in (nets or []):
        driver = getattr(net, "driver", None) if not isinstance(net, dict) else net.get("driver")
        if not driver:
            continue
        dref = str(driver).split("/")[0]
        ublock = groups.get(dref)
        if ublock is None:
            continue
        node_list = net.get("nodes") if isinstance(net, dict) else getattr(net, "nodes", [])
        for node in (node_list or []):
            ref = node[0] if isinstance(node, (list, tuple)) else getattr(node, "ref", None)
            dblock = groups.get(ref)
            if dblock is not None and dblock != ublock:
                edges.add((ublock, dblock))
    if not edges:
        return alpha
    ordered = _topo_order(alpha, edges)
    if diag is not None and ordered != alpha:
        diag.record(component="grouping", subject="(sheet)", decision="flow_order",
                    rule="block_order_source_to_sink",
                    rationale=f"driver-flow reordered blocks {alpha} -> {ordered}")
    return ordered


def _topo_order(blocks: list, edges: set[tuple[str, str]]) -> list:
    """Kahn topological sort of ``blocks`` under ``edges`` (upstream→downstream),
    alphabetical tie-break for determinism. Returns alphabetical on a cycle."""
    import heapq

    succ: dict[str, set] = {b: set() for b in blocks}
    indeg: dict[str, int] = {b: 0 for b in blocks}
    for a, b in edges:
        if a in indeg and b in indeg and b not in succ[a]:
            succ[a].add(b)
            indeg[b] += 1
    heap = [b for b in blocks if indeg[b] == 0]
    heapq.heapify(heap)
    order: list = []
    while heap:
        b = heapq.heappop(heap)
        order.append(b)
        for c in sorted(succ[b]):
            indeg[c] -= 1
            if indeg[c] == 0:
                heapq.heappush(heap, c)
    return order if len(order) == len(blocks) else sorted(blocks)
