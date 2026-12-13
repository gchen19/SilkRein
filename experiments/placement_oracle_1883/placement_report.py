"""SR-1883 — the report an agent in the ``oracle`` arm iterated against.

usage: placement_report.py <board.kicad_pcb> [spec.json] [--probe] [--stability] [--json out.json]

This file was the SR-1883 prototype. What it measured sent four tools into the
MCP (SR-1892); since SR-2081 it is a thin front for them plus the two functions
the round harness still imports. In the order an agent should act:

1. LEGALITY      ``check_placement``: courtyard overlaps, pad shorts and
                 clearances, pads / courtyards past the outline, drilled pads
                 in a courtyard, placement-owned DRC — refs and coordinates.
2. CHANNELS      ``report_placement_channels``: tracks that must pass a gap
                 against tracks that fit, fans, via room, power pins, and the
                 pin-order check between an IC and its neighbour.
3. GROSS QUALITY ``check_placement``'s ratsnest advisory, and only that: one
                 flag for "as tangled as a placement nobody reviewed". It does
                 not rank reasonable placements (RESULTS_CROSSINGS_2081.md).
4. ROUTER PROBE  (--probe) ``diagnose_routability``, located (SR-2041): per
                 failed net the pads left open, where the search died, the
                 objects in the way with coordinates and whose copper they
                 are, and whether the failure is the placement's.
                 ``--stability`` re-probes under a second net order.

Removed, because RESULTS.md §3 found them unused or misleading: scalar totals
(ratsnest mm, crossings, pad gap, escape occupancy) offered as targets; the
longest / most-crossed net lists; ``blocked_escape_rings`` (named the IC, not
the pad or the blocker); and every geometry-only what-if — the top suggestion
on nearly every run swapped capacitors across rails. The one what-if that paid,
turning an IC to its neighbour's pin order, is ``channels.pin_order``.

``load`` and ``analyse`` are the prototype's own reader and crossings counter,
kept unchanged: ``step1_route_free.py`` imports them, and the crossings figures
printed in RESULTS.md and RESULTS_ROUND3_1915.md are theirs. ``load`` keeps one
pad per pad NUMBER, so a part with two pads of one number (a switch, a shield)
loses a ratsnest link; ``check_placement`` reads every pad and counts 2–27 %
more crossings on the five boards compared. ``crossings_collect.py`` uses these
two to prove a rebuilt board is the one a round routed.

Nothing here routes the board with the production router.
"""
from __future__ import annotations

import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn_parse import _footprint_ref, _parse_at, _parse_pads

EXCLUDE = {"GND", "/GND"}
LEGALITY_KEYS = ("legal", "errors", "warnings", "counts", "outline_mm", "courtyard_overlaps",
                 "pad_conflicts", "outside_outline", "pth_in_courtyard", "drc", "unchecked",
                 "truncated")
# The located failure fields of SR-2041. ``blockers`` / ``blocker_kind`` / ``hint``
# — what this file forwarded before — are a flat net list, KRT's own word and a
# sentence: "placement_bound: true, blockers: []" was every late failure in SR-1883.
PROBE_FAILED_KEYS = ("net", "failed_pads", "stuck_at", "blocking_objects", "placement_bound",
                     "placement_bound_reason", "boxed_by", "stable")
PROBE_TOP_KEYS = ("placement_bound", "undetermined", "stability")


def load(pcb: Path):
    doc = sexpr.load(pcb)
    root = doc[0] if sexpr.tag_of(doc[0]) == "kicad_pcb" else doc
    id_to_name = {int(n[1]): str(n[2]).strip('"') for n in root
                  if isinstance(n, list) and sexpr.tag_of(n) == "net" and len(n) >= 3}
    name_to_id = {v: k for k, v in id_to_name.items()}
    origin, fpname = {}, {}
    for fp in sexpr.find_all(doc, "footprint"):
        ref = _footprint_ref(fp)
        if ref:
            origin[ref] = _parse_at(fp)[:2]
            fpname[ref] = str(fp[1])
    # A board KiCad 10 has saved carries no net table: pads name their net
    # directly, ``(net "+3V3")``. Read the name off the pad in that case (SR-1885).
    by_key = {}
    for fp in sexpr.find_all(doc, "footprint"):
        ref = _footprint_ref(fp)
        for pad in fp:
            if isinstance(pad, list) and sexpr.tag_of(pad) == "pad" and len(pad) >= 2:
                n = sexpr.first(pad, "net")
                if n is not None and len(n) >= 2:
                    v = n[-1] if len(n) >= 3 else n[1]
                    by_key[(ref, str(pad[1]))] = (id_to_name.get(int(v), "") if isinstance(v, (int, float))
                                                  else str(v).strip('"'))
    pads = []      # (ref, x, y, net)
    for key, p in _parse_pads(doc, name_to_id).items():
        pads.append((p.ref, p.world_at[0], p.world_at[1], by_key.get(key, "")))
    return pads, origin, fpname


def mst(points):
    pts = sorted(set(points))
    if len(pts) < 2:
        return []
    inside, rest, edges = {pts[0]}, set(pts[1:]), []
    while rest:
        u, v = min(((u, v) for u in inside for v in rest),
                   key=lambda uv: (uv[0][0] - uv[1][0]) ** 2 + (uv[0][1] - uv[1][1]) ** 2)
        edges.append((u, v))
        inside.add(v)
        rest.discard(v)
    return edges


def cross(a, b, c, d):
    def o(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (v > 1e-9) - (v < -1e-9)
    return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0


def analyse(pads):
    """-> (total_len, crossings, per-net len, per-net crossings, crossing pairs)"""
    nets = defaultdict(list)
    for _ref, x, y, net in pads:
        if net and net not in EXCLUDE:
            nets[net].append((x, y))
    edges = [(u, v, n) for n, pts in nets.items() for u, v in mst(pts)]
    nlen = defaultdict(float)
    for u, v, n in edges:
        nlen[n] += math.dist(u, v)
    ncross, pairs = defaultdict(int), defaultdict(int)
    total = 0
    for i, (a, b, na) in enumerate(edges):
        for c, d, nb in edges[i + 1:]:
            if na != nb and cross(a, b, c, d):
                total += 1
                ncross[na] += 1
                ncross[nb] += 1
                pairs[tuple(sorted((na, nb)))] += 1
    return sum(nlen.values()), total, nlen, ncross, pairs


def probe(pcb: Path, check_stability: bool = False) -> dict:
    """``diagnose_routability`` reduced to what an agent can act on."""
    from kicad_mcp.autorouter import diagnose_routability
    d = diagnose_routability(str(pcb), route_nets=["*", "!GND"], timeout_s=300,
                             check_stability=check_stability)
    if not d.get("ok"):
        return {"ok": False, "reason": d.get("reason")}
    s = d["summary"]
    out = {"ok": True, "router": d.get("router"), "nets_routed": s.get("nets_routed"),
           "nets_failed": s.get("nets_failed"),
           "failed": [{k: f.get(k) for k in PROBE_FAILED_KEYS} for f in d.get("failed", [])][:20]}
    out.update({k: d[k] for k in PROBE_TOP_KEYS if k in d})
    if len(d.get("failed", [])) > 20:
        out["failed_truncated"] = len(d["failed"])
    return out


def report(pcb: Path, probe_board: bool = False, spec: dict | None = None,
           check_stability: bool = False) -> dict:
    from kicad_mcp.authoring.pcb.placement_channels import report_placement_channels
    from kicad_mcp.authoring.pcb.placement_check import check_placement
    t0 = time.time()
    check = check_placement(pcb, spec=spec)
    if not check.get("ok"):
        return {"ok": False, "reason": check.get("reason")}
    out = {"ok": True,
           "legality": {k: check[k] for k in LEGALITY_KEYS if k in check},
           "channels": report_placement_channels(pcb),
           "gross_quality": check["ratsnest"]["advisory"]}
    if probe_board:
        out["router_probe"] = probe(pcb, check_stability)
    out["secs"] = round(time.time() - t0, 1)
    return out


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--json" in sys.argv:
        args.remove(sys.argv[sys.argv.index("--json") + 1])
    if not args:
        sys.exit(__doc__)
    r = report(Path(args[0]), "--probe" in sys.argv,
               spec=json.loads(Path(args[1]).read_text()) if len(args) > 1 else None,
               check_stability="--stability" in sys.argv)
    if "--json" in sys.argv:
        Path(sys.argv[sys.argv.index("--json") + 1]).write_text(json.dumps(r, indent=1))
    for k, v in r.items():      # one line per section: cheap for an agent to read
        print(f"{k}: {json.dumps(v)}")
