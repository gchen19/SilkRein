"""Filter-placement metrics — the SR-94 measurement contract.

These metrics are defined **before any filter-placement lever exists** (the
placer track's core lesson: define the measurable rule first, then ratchet
levers against it — never judge a lever by eyeball+DRC). Future SR-94 sessions
ratchet on these numbers, so the definitions below are the contract; changing
one invalidates every recorded baseline
(``design/filter_placement_baseline_2026-07-03.md``) and must re-baseline.

All metrics are computed from **placed, unrouted geometry**: pad world
coordinates parsed from the emitted ``.kicad_pcb`` (same
``analysis.pdn._parse_pads`` path the M7 loop metric uses — footprint
``(at fx fy frot)`` applied to pad-local coords) plus net membership from the
fixture's ``circuit_spec`` dict. Distances are Euclidean pad-center-to-pad-
center, in mm. No routing, no plane, no via model — these are *placement*
proxies, deliberately router-independent so a placement lever can be judged
before Freerouting enters the loop.

Net-role conventions (the synthesized corpus uses exactly these names):
``GND_NETS`` are ground, ``RAIL_NETS`` are op-amp supply rails; both are
excluded from "signal" nets. The input **port** net is ``SRC`` when present
(doubly-terminated passive ladders) else ``IN`` (actives / untermimated) else
``OUT`` (degenerate shunt-only ladder); the output net is ``OUT``.

The five metrics
================

**FM1 — reactive loop proxy** (:func:`reactive_loops`; lower = tighter)
    Mirror of M7 (``recipes.placement_suite.m7_loop``): a loop is measured as
    a **sum of leg lengths**, not an enclosed area. For every unordered pair
    of *reactive* parts (symbol ``Device:L`` / ``Device:C``; 2-pin) that
    share a non-ground, non-rail net ``n``::

        loop_mm = dist(pad_X_on_n, pad_Y_on_n) + dist(far_pad_X, far_pad_Y)

    where ``far_pad`` is the part's other pad (2-pin parts). The first term
    is the shared-node leg; the second closes the loop on the far side
    (GND / adjacent ladder node), exactly how M7 sums the power leg + the
    device-GND return leg. Every **L↔C and C↔C** shared-node pair counts —
    in an LP ladder this is each series-L↔shunt-C section; in an MFB BP
    stage it is the C1↔C2 pair on the summing side. L↔L pairs (two series
    inductors meeting at a ladder node) are NOT sections and are excluded —
    the section's energy loop always closes through a capacitor. Reported:
    per-pair map
    (``"X-Y@net"``), ``mean_mm``, ``max_mm``, ``n``. Fixtures with no
    reactive pair (first-order RC) report ``n=0, mean=None``.

**FM2 — in→out monotonicity** (:func:`chain_monotonicity`; −1…1, higher =
    better; 1.0 = the signal chain progresses strictly from input to output)
    Stage depth: BFS over the bipartite part↔net graph restricted to signal
    nets (GND/rails removed), from the input port net; a part's ``depth`` is
    the BFS layer where it is first reached (parts on the input net = 1).
    Spatial axis: unit vector from the centroid of the input-port net's pads
    to the centroid of the output net's pads. Each reached part is projected
    onto that axis at ``t = mean(part pad coords) · axis``. Score = Kendall
    tau over all part pairs with **different** depth::

        score = (concordant − discordant) / pairs_with_distinct_depth

    concordant ⇔ ``sign(t_j − t_i) == sign(depth_j − depth_i)`` (ties in
    ``t`` count as neither). Degenerate cases: no distinct-depth pair ⇒ 1.0
    (vacuous); in/out centroids coincide (< 1e-6 mm) ⇒ 0.0 with a note.

**FM3 — input↔output isolation** (:func:`io_isolation`; larger separation =
    better; ``shared_return`` should be ``False``)
    * ``io_min_mm`` — min pad distance between any input-port-net pad and
      any output-net pad. Pairs on the *same* part are included (a
      first-order RC's series R legitimately bridges in→out; the number is
      then its body span — honest, not an artifact).
    * ``io_gnd_separation_mm`` — the return-path proxy: min distance between
      the GND pads of *input-side* parts and the GND pads of *output-side*
      parts. Input-side = parts touching the input port net **or** the first
      ladder node (``IN``) when the port is ``SRC`` — so a terminated
      ladder's first shunt element counts. Output-side = parts touching
      ``OUT``. ``None`` when either side has no GND pad (e.g. a series-only
      input); that absence is reported, not defaulted.
    * ``shared_return`` — ``True`` iff one part with a GND pad sits on both
      sides (its single GND attachment serves input and output — the
      coupling path a filter layout must avoid), evaluated only when the
      in/out nets differ. Degenerate in==out nets set ``degenerate: true``.

**FM4 — summing-node budget** (:func:`summing_node_budget`; lower = better)
    For active fixtures: the high-impedance nets are those attached to an
    op-amp *input* pin — pads whose role in the part's ``spice.pins`` map
    (``"3=in+ 2=in-"``) is ``in+`` or ``in-`` — minus GND/rails (the MFB
    ``+in`` sits on GND and is excluded). Per net, the budget is the length
    of the **minimum spanning tree** over the net's pad coordinates (Prim),
    i.e. the lower bound on the etch that must exist to connect the node.
    Reported per-net + ``total_mm``. Passive fixtures report ``n=0,
    total=None``.

**FM5 — star-ground convergence** (:func:`star_ground`; smaller radius =
    the returns converge to a star point)
    Over every pad on a ``GND_NETS`` net (the fixture's ground attachments):

    * ``star_xy`` — the GND-pad **centroid**, the deterministic star-point
      proxy (the true geometric median moves the point but not the ranking
      between a clustered and a strung-out layout; the centroid keeps the
      metric closed-form and stable).
    * ``radius_mean_mm`` / ``radius_max_mm`` (+ ``radius_max_pad``) — mean /
      worst return distance to the star point. A genuine star ground has a
      small worst radius; a daisy-chain strings returns along the board, so
      its worst radius grows with the chain even when consecutive hops are
      short.
    * ``mst_mm`` — MST length over the GND pads (Prim, shared with FM4):
      the etch lower bound to tie the returns together at all. Read the
      pair: small ``mst`` + large ``radius_max`` ⇒ a chain; both small ⇒ a
      star; both large ⇒ scattered returns.

    Relation to FM3: ``io_gnd_separation_mm`` guards the in/out *coupling*
    path; FM5 measures the *convergence* of all returns. A multi-stage
    filter may deliberately section its grounds — FM5 is a report for the
    considerations lever to weigh per topology, not a universal
    lower-is-better ratchet. Degenerate: fewer than 2 GND pads ⇒ radii /
    mst ``None`` with ``n`` reported (a series-only network has no return
    to converge).

Entry point: :func:`filter_metrics` (pcb path + spec dict → all five blocks).
Pure geometry — deterministic for a given board file + spec.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

__all__ = [
    "GND_NETS",
    "RAIL_NETS",
    "board_pads",
    "reactive_loops",
    "chain_monotonicity",
    "io_isolation",
    "summing_node_budget",
    "star_ground",
    "filter_metrics",
]

GND_NETS = {"GND", "PGND", "AGND", "DGND", "VSS"}
RAIL_NETS = {"VCC", "VEE", "VDD", "V+", "V-"}

_REACTIVE_SYMBOLS = {"Device:L", "Device:C"}


# --- shared plumbing -----------------------------------------------------------


def board_pads(pcb_path: "str | Path") -> dict[tuple[str, str], tuple[float, float]]:
    """``(ref, pad_number) → (x, y)`` world coordinates from the board file."""
    from silkroute.analysis.analysis.pdn import _parse_pads
    from silkroute.core import sexpr

    doc = sexpr.load(Path(pcb_path))
    return {key: pad.world_at for key, pad in _parse_pads(doc).items()}


def _net_nodes(spec: dict) -> dict[str, list[tuple[str, str]]]:
    return {n["name"]: [(str(r), str(p)) for r, p in n.get("nodes", [])]
            for n in spec.get("nets", [])}


def _is_signal(net: str) -> bool:
    return net not in GND_NETS and net not in RAIL_NETS


def _input_port_net(nets: dict) -> str:
    for cand in ("SRC", "IN", "OUT"):
        if cand in nets:
            return cand
    raise ValueError("spec has no SRC/IN/OUT net — not a filter circuit_spec")


def _part_pads(spec: dict) -> dict[str, dict[str, str]]:
    """ref → {pad_number: net_name} from the spec netlist."""
    out: dict[str, dict[str, str]] = {}
    for n in spec.get("nets", []):
        for r, p in n.get("nodes", []):
            out.setdefault(str(r), {})[str(p)] = n["name"]
    return out


def _centroid(points: list[tuple[float, float]]) -> tuple[float, float]:
    return (sum(p[0] for p in points) / len(points),
            sum(p[1] for p in points) / len(points))


def _mst_length(points: list[tuple[float, float]]) -> float:
    """Prim's MST total edge length over 2D points (O(n²), n is tiny)."""
    if len(points) < 2:
        return 0.0
    in_tree = [points[0]]
    rest = list(points[1:])
    total = 0.0
    while rest:
        best_d, best_i = None, 0
        for i, q in enumerate(rest):
            d = min(math.dist(q, t) for t in in_tree)
            if best_d is None or d < best_d:
                best_d, best_i = d, i
        total += best_d
        in_tree.append(rest.pop(best_i))
    return total


# --- FM1: reactive loop proxy ----------------------------------------------------


def reactive_loops(spec: dict, pads: dict) -> dict:
    """FM1 — see the module docstring for the exact definition."""
    symbol_of = {p["ref"]: p.get("symbol") for p in spec.get("parts", [])}
    reactive = {r for r, s in symbol_of.items() if s in _REACTIVE_SYMBOLS}
    part_pads = _part_pads(spec)
    loops: dict[str, float] = {}
    for net, nodes in _net_nodes(spec).items():
        if not _is_signal(net):
            continue
        rp = [(r, p) for r, p in nodes if r in reactive and (r, p) in pads]
        for i in range(len(rp)):
            for j in range(i + 1, len(rp)):
                (ra, pa), (rb, pb) = rp[i], rp[j]
                if ra == rb:
                    continue
                # L↔L is not a filter section (see module docstring)
                if symbol_of[ra] == symbol_of[rb] == "Device:L":
                    continue
                if rb < ra:  # deterministic, netlist-order-independent key
                    (ra, pa), (rb, pb) = (rb, pb), (ra, pa)
                far_a = next((p for p in part_pads.get(ra, {}) if p != pa), None)
                far_b = next((p for p in part_pads.get(rb, {}) if p != pb), None)
                if far_a is None or far_b is None:
                    continue
                if (ra, far_a) not in pads or (rb, far_b) not in pads:
                    continue
                shared_leg = math.dist(pads[(ra, pa)], pads[(rb, pb)])
                far_leg = math.dist(pads[(ra, far_a)], pads[(rb, far_b)])
                loops[f"{ra}-{rb}@{net}"] = shared_leg + far_leg
    if not loops:
        return {"mean_mm": None, "max_mm": None, "n": 0, "loops": {}}
    vals = list(loops.values())
    return {"mean_mm": round(sum(vals) / len(vals), 3),
            "max_mm": round(max(vals), 3),
            "n": len(loops),
            "loops": {k: round(v, 3) for k, v in sorted(loops.items())}}


# --- FM2: in→out monotonicity ----------------------------------------------------


def _part_depths(spec: dict, start_net: str) -> dict[str, int]:
    """BFS layer (1-based for parts on ``start_net``) over signal nets."""
    nets = _net_nodes(spec)
    part_pads = _part_pads(spec)
    depths: dict[str, int] = {}
    seen_nets = {start_net}
    frontier_nets = [start_net]
    depth = 0
    while frontier_nets:
        depth += 1
        frontier_parts = []
        for net in frontier_nets:
            for r, _p in nets.get(net, []):
                if r not in depths:
                    depths[r] = depth
                    frontier_parts.append(r)
        frontier_nets = []
        for r in frontier_parts:
            for _pad, net in part_pads.get(r, {}).items():
                if _is_signal(net) and net not in seen_nets:
                    seen_nets.add(net)
                    frontier_nets.append(net)
    return depths


def chain_monotonicity(spec: dict, pads: dict) -> dict:
    """FM2 — see the module docstring for the exact definition."""
    nets = _net_nodes(spec)
    in_net = _input_port_net(nets)
    out_net = "OUT"
    in_pads = [pads[k] for k in nets.get(in_net, []) if k in pads]
    out_pads = [pads[k] for k in nets.get(out_net, []) if k in pads]
    if not in_pads or not out_pads:
        return {"score": 0.0, "note": "missing in/out pads", "parts": {}}
    ci, co = _centroid(in_pads), _centroid(out_pads)
    ax, ay = co[0] - ci[0], co[1] - ci[1]
    norm = math.hypot(ax, ay)
    if norm < 1e-6:
        return {"score": 0.0, "note": "in/out centroids coincide", "parts": {}}
    ax, ay = ax / norm, ay / norm

    depths = _part_depths(spec, in_net)
    parts: dict[str, dict] = {}
    for ref, depth in depths.items():
        coords = [pads[(ref, p)] for p in _part_pads(spec).get(ref, {})
                  if (ref, p) in pads]
        if not coords:
            continue
        c = _centroid(coords)
        parts[ref] = {"depth": depth,
                      "t_mm": round((c[0] - ci[0]) * ax + (c[1] - ci[1]) * ay, 3)}

    refs = sorted(parts)
    concordant = discordant = total = 0
    for i in range(len(refs)):
        for j in range(i + 1, len(refs)):
            a, b = parts[refs[i]], parts[refs[j]]
            dd = b["depth"] - a["depth"]
            if dd == 0:
                continue
            total += 1
            dt = b["t_mm"] - a["t_mm"]
            if dt == 0:
                continue
            if (dt > 0) == (dd > 0):
                concordant += 1
            else:
                discordant += 1
    score = 1.0 if total == 0 else (concordant - discordant) / total
    return {"score": round(score, 3), "n_pairs": total,
            "concordant": concordant, "discordant": discordant,
            "in_net": in_net, "out_net": out_net, "parts": parts}


# --- FM3: input↔output isolation --------------------------------------------------


def io_isolation(spec: dict, pads: dict) -> dict:
    """FM3 — see the module docstring for the exact definition."""
    nets = _net_nodes(spec)
    in_net = _input_port_net(nets)
    out_net = "OUT"
    part_pads = _part_pads(spec)

    in_port_pads = [k for k in nets.get(in_net, []) if k in pads]
    out_pads = [k for k in nets.get(out_net, []) if k in pads]
    result: dict = {"in_net": in_net, "out_net": out_net,
                    "degenerate": in_net == out_net}
    if result["degenerate"]:
        result.update({"io_min_mm": 0.0, "io_gnd_separation_mm": None,
                       "shared_return": None})
        return result

    if in_port_pads and out_pads:
        best = min((math.dist(pads[a], pads[b]), a, b)
                   for a in in_port_pads for b in out_pads)
        result["io_min_mm"] = round(best[0], 3)
        result["io_min_pair"] = [list(best[1]), list(best[2])]
    else:
        result["io_min_mm"] = None

    # input side: parts on the port net, plus the first ladder node when the
    # port is the source-resistor net (SRC) — see module docstring.
    in_side_nets = {in_net}
    if in_net == "SRC" and "IN" in nets:
        in_side_nets.add("IN")
    in_side = {r for net in in_side_nets for r, _p in nets.get(net, [])}
    out_side = {r for r, _p in nets.get(out_net, [])}

    def _gnd_pads(refs: set) -> list:
        out = []
        for r in refs:
            for p, net in part_pads.get(r, {}).items():
                if net in GND_NETS and (r, p) in pads:
                    out.append((r, p))
        return out

    in_gnd, out_gnd = _gnd_pads(in_side), _gnd_pads(out_side)
    if in_gnd and out_gnd:
        pairs = [(math.dist(pads[a], pads[b]), a, b)
                 for a in in_gnd for b in out_gnd if a[0] != b[0]]
        shared = sorted(r for r in in_side & out_side
                        if any(k[0] == r for k in in_gnd))
        if pairs:
            best = min(pairs)
            result["io_gnd_separation_mm"] = round(best[0], 3)
            result["io_gnd_pair"] = [list(best[1]), list(best[2])]
        else:
            result["io_gnd_separation_mm"] = 0.0
        result["shared_return"] = bool(shared)
        if shared:
            result["shared_return_parts"] = shared
    else:
        result["io_gnd_separation_mm"] = None
        result["shared_return"] = False
    return result


# --- FM4: summing-node budget -----------------------------------------------------


def _opamp_input_nets(spec: dict) -> list[str]:
    part_pads = _part_pads(spec)
    nets = []
    for part in spec.get("parts", []):
        pins = (part.get("spice") or {}).get("pins")
        if not pins:
            continue
        ref = part["ref"]
        for tok in str(pins).split():
            pad, _, role = tok.partition("=")
            if role in ("in+", "in-"):
                net = part_pads.get(ref, {}).get(pad)
                if net and _is_signal(net) and net not in nets:
                    nets.append(net)
    return nets


def summing_node_budget(spec: dict, pads: dict) -> dict:
    """FM4 — see the module docstring for the exact definition."""
    hiz = _opamp_input_nets(spec)
    nets = _net_nodes(spec)
    per_net: dict[str, float] = {}
    for net in hiz:
        pts = [pads[k] for k in nets.get(net, []) if k in pads]
        per_net[net] = round(_mst_length(pts), 3)
    if not per_net:
        return {"total_mm": None, "n": 0, "nets": {}}
    return {"total_mm": round(sum(per_net.values()), 3),
            "n": len(per_net), "nets": per_net}


# --- entry point -------------------------------------------------------------------


def star_ground(spec: dict, pads: dict) -> dict:
    """FM5 — see the module docstring for the exact definition."""
    part_pads = _part_pads(spec)
    gnd_keys = [(r, p) for r, pmap in part_pads.items()
                for p, net in pmap.items()
                if net in GND_NETS and (r, p) in pads]
    gnd_keys.sort()
    result: dict = {"n": len(gnd_keys)}
    if len(gnd_keys) < 2:
        result.update({"star_xy": None, "radius_mean_mm": None,
                       "radius_max_mm": None, "mst_mm": None})
        return result

    points = [pads[k] for k in gnd_keys]
    star = _centroid(points)
    radii = [math.dist(pt, star) for pt in points]
    worst = max(range(len(radii)), key=radii.__getitem__)
    result.update({
        "star_xy": [round(star[0], 3), round(star[1], 3)],
        "radius_mean_mm": round(sum(radii) / len(radii), 3),
        "radius_max_mm": round(radii[worst], 3),
        "radius_max_pad": list(gnd_keys[worst]),
        "mst_mm": round(_mst_length(points), 3),
    })
    return result


def filter_metrics(pcb_path: "str | Path", spec: dict) -> dict:
    """All five FM blocks for a placed board + its circuit spec."""
    pads = board_pads(pcb_path)
    return {
        "pcb": str(pcb_path),
        "n_parts": len(spec.get("parts", [])),
        "reactive_loop": reactive_loops(spec, pads),
        "monotonicity": chain_monotonicity(spec, pads),
        "io_isolation": io_isolation(spec, pads),
        "summing_node": summing_node_budget(spec, pads),
        "star_ground": star_ground(spec, pads),
    }
