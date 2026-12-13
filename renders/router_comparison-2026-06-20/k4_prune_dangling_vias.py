#!/usr/bin/env python3
"""Connectivity-model-aware dangling-via prune (K4).

A via that connects net copper on **<= 1 layer** is a dead end — an unused
fanout escape, or a layer transition the router never completed. KiCad flags it
``via_dangling`` ("not connected or connected on only one layer"). The companion
``prune_orphan_stubs`` deliberately *protects* vias (it treats a via as a valid
anchor for a track endpoint), so it never removes these — leaving the dominant
post-route DRC class on fanout-then-route boards.

This pass removes a dangling via **together with the stub(s) feeding it**, gated
on net connectivity being preserved — the same one-model gate the orphan prune
uses: the pad-reachability partition must be unchanged AND the published orphan
count must not get worse. So it can only delete copper that was doing nothing.

    python3 prune_dangling_vias.py in.kicad_pcb [out.kicad_pcb] [--overwrite]

Lossless: accepted vias/segments are removed by uuid via balanced-paren text
deletion; everything else is byte-for-byte intact.
"""
import argparse
import math
import sys
from collections import defaultdict
from typing import Dict, List, Optional, Set, Tuple

sys.path.insert(0, '.')

from kicad_parser import parse_kicad_pcb                              # noqa: E402
from check_connected import check_net_connectivity                   # noqa: E402
from prune_orphan_stubs import (TOL, _partition, _net_orphan_count,  # noqa: E402
                                remove_segments_by_uuid)


def _via_connection(via, segments, pads, zones, tol) -> Tuple[Set[str], Set[str]]:
    """``(copper_layers, attached_segment_uuids)`` for one via.

    A layer "connects" to the via if a net segment endpoint lands on it, a net
    pad covering the via sits on it, or a same-net zone is present on it. Pads and
    zones are counted so a via dropped onto a pad (a real escape) is *not* judged
    dangling; segments are returned separately because they are the stub copper
    that must be removed alongside a truly dangling via."""
    layers: Set[str] = set()
    seg_uuids: Set[str] = set()
    for s in segments:
        if (math.hypot(s.start_x - via.x, s.start_y - via.y) <= tol
                or math.hypot(s.end_x - via.x, s.end_y - via.y) <= tol):
            layers.add(s.layer)
            seg_uuids.add(s.uuid)
    for p in pads:
        r = max(math.hypot(p.size_x, p.size_y) / 2.0, tol)
        if math.hypot(p.global_x - via.x, p.global_y - via.y) <= r:
            for ly in (p.layers or ()):
                layers.add(ly)
    for z in zones:
        layers.add(z.layer)  # same-net zone: conservative (counts as connected)
    return layers, seg_uuids


def prune_safe_vias_for_net(net_id, segments, vias, pads, zones, verbose=False
                            ) -> Tuple[Set[str], Set[str], bool]:
    """``(via_uuids, segment_uuids, gate_passed)`` removable for this net.

    Candidates are vias touching net copper on <= 1 layer. Each is tried atomically
    with the stub segments feeding it; the removal is accepted only if the
    reachability partition is unchanged and the orphan count does not worsen."""
    candidates = []
    for v in vias:
        layers, seg_uuids = _via_connection(v, segments, pads, zones, TOL)
        if len(layers) <= 1:
            candidates.append((v, seg_uuids))
    if not candidates:
        return set(), set(), True

    before = check_net_connectivity(net_id, segments, vias, pads, zones, TOL)
    before_orphans = _net_orphan_count(pads, vias, segments, zones)

    accept_vias: Set[str] = set()
    accept_segs: Set[str] = set()
    # Re-evaluate against the running accepted set so cascaded removals stay safe.
    for v, seg_uuids in candidates:
        trial_vias = [x for x in vias
                      if x.uuid not in accept_vias and x.uuid != v.uuid]
        drop_segs = accept_segs | seg_uuids
        trial_segs = [s for s in segments if s.uuid not in drop_segs]
        after = check_net_connectivity(net_id, trial_segs, trial_vias, pads, zones, TOL)
        after_orphans = _net_orphan_count(pads, trial_vias, trial_segs, zones)
        if (before['connected'] == after['connected']
                and _partition(before) == _partition(after)
                and after_orphans <= before_orphans):
            accept_vias.add(v.uuid)
            accept_segs |= seg_uuids
        elif verbose:
            print(f"    net {net_id}: kept via ({v.x:.2f},{v.y:.2f}) — removal "
                  f"would change reachability/orphans")
    return accept_vias, accept_segs, True


def remove_vias_by_uuid(text: str, uuids: Set[str]) -> Tuple[str, int]:
    """Delete each ``(via ... (uuid "X"))`` block whose uuid is in ``uuids`` by
    balanced-paren scanning. Mirrors ``remove_segments_by_uuid``."""
    if not uuids:
        return text, 0
    out, i, n, removed = [], 0, len(text), 0
    token = '(via'
    while i < n:
        j = text.find(token, i)
        if j == -1:
            out.append(text[i:]); break
        out.append(text[i:j])
        depth, k = 0, j
        while k < n:
            c = text[k]
            if c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if depth == 0:
                    k += 1; break
            k += 1
        block = text[j:k]
        uid = None
        u = block.find('(uuid')
        if u != -1:
            q1 = block.find('"', u); q2 = block.find('"', q1 + 1)
            if q1 != -1 and q2 != -1:
                uid = block[q1 + 1:q2]
        if uid in uuids:
            removed += 1
            if k < n and text[k] == '\n':
                k += 1
            if out and out[-1].endswith(('\t', ' ')):
                out[-1] = out[-1].rstrip('\t ')
        else:
            out.append(block)
        i = k
    return ''.join(out), removed


def prune_board(in_path: str, net_filter: Optional[str] = None,
                verbose: bool = False) -> Tuple[Set[str], Set[str], Dict]:
    pcb = parse_kicad_pcb(in_path)
    segs_by_net = defaultdict(list)
    for s in pcb.segments:
        segs_by_net[s.net_id].append(s)
    vias_by_net = defaultdict(list)
    for v in pcb.vias:
        vias_by_net[v.net_id].append(v)
    zones_by_net = defaultdict(list)
    for z in pcb.zones:
        zones_by_net[z.net_id].append(z)

    via_acc: Set[str] = set()
    seg_acc: Set[str] = set()
    nets_pruned = 0
    for net_id, vias in vias_by_net.items():
        if net_filter:
            name = pcb.nets[net_id].name if net_id in pcb.nets else ''
            if name != net_filter:
                continue
        vu, su, _ = prune_safe_vias_for_net(
            net_id, segs_by_net.get(net_id, []), vias,
            pcb.pads_by_net.get(net_id, []), zones_by_net.get(net_id, []), verbose)
        if vu:
            via_acc |= vu
            seg_acc |= su
            nets_pruned += 1
    return via_acc, seg_acc, {
        'vias_total': len(pcb.vias), 'segments_total': len(pcb.segments),
        'nets_pruned': nets_pruned}


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('input')
    ap.add_argument('output', nargs='?')
    ap.add_argument('--overwrite', action='store_true')
    ap.add_argument('--net')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--verbose', '-v', action='store_true')
    args = ap.parse_args()

    print(f"Loading {args.input}...")
    via_acc, seg_acc, stats = prune_board(args.input, args.net, args.verbose)
    print("\nSafe dangling-via prune:")
    print(f"  vias on board:        {stats['vias_total']}")
    print(f"  removable vias:       {len(via_acc)}  "
          f"(+ {len(seg_acc)} feeding stub segment(s), across "
          f"{stats['nets_pruned']} net(s))")
    if args.dry_run or not via_acc:
        if not via_acc:
            print("\nNothing to prune.")
        return
    with open(args.input) as f:
        text = f.read()
    text, n_seg = remove_segments_by_uuid(text, seg_acc)
    text, n_via = remove_vias_by_uuid(text, via_acc)
    out = args.input if args.overwrite else (
        args.output or args.input.rsplit('.kicad_pcb', 1)[0] + '_devia.kicad_pcb')
    with open(out, 'w') as f:
        f.write(text)
    print(f"\nRemoved {n_via} via(s) + {n_seg} stub segment(s) -> {out}")


if __name__ == '__main__':
    main()
