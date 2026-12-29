#!/usr/bin/env python3
"""Remove dead-end tracks from a routed board without cutting any connection.

A rip-up leaves tracks behind that lead nowhere. Removing "every end that no pad
sits on" breaks boards: a track may end on the edge of a large pad, inside a pour
of its own net, or a hair away from the track it joins. So this tool:

* picks dead ends with those three cases counted as connected, and
* checks the pick with KiCadRoutingTools' own ``check_net_connectivity``. A net is
  pruned only when exactly the same pads are still connected to each other, and no
  new loose end appears.

A locked track stays, with the tracks that lead to it, and is counted (#1057).

Tracks and arcs are removed from the file as text, by their uuid; the rest of the file stays
byte for byte what it was.

    python prune_orphan_stubs.py in.kicad_pcb [out.kicad_pcb] [--overwrite]
                                 [--net NET] [--dry-run] [--verbose]

Needs the KiCadRoutingTools tree named by ``$KICAD_ROUTING_TOOLS_DIR``
(krt_adapter.py). :func:`_copper_layers` follows KiCadRoutingTools (MIT License,
Copyright (c) 2026 drandyhaas; the text is in THIRD_PARTY_NOTICES.md).
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from collections import defaultdict

import krt_adapter as krt
from copper_geometry import DisjointSets, expand_pad_layers, point_in_polygon
from orphan_model import find_net_orphans

TOL = 0.02  # two track ends this close are joined (mm); KRT's own value


# --------------------------------------------------------------------------- #
# picking the dead ends
# --------------------------------------------------------------------------- #
def _layer_order(layer: str) -> tuple[int, int]:
    """Top to bottom: F.Cu, the inner layers by number, B.Cu, anything else."""
    if layer == "F.Cu":
        return (0, 0)
    if layer == "B.Cu":
        return (2, 0)
    if layer.startswith("In"):
        number = layer[2:-3]
        return (1, int(number) if number.isdecimal() else 999)
    return (3, 0)


def _copper_layers(segments, vias, pads, zones) -> list[str]:
    """The copper layers this net uses; four when it has none."""
    used = {seg.layer for seg in segments} | {zone.layer for zone in zones}
    used.update(layer for via in vias for layer in (via.layers or ()))
    used.update(layer for pad in pads for layer in pad.layers if not layer.startswith("*"))
    return (sorted((x for x in used if x.endswith(".Cu")), key=_layer_order)
            or ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])


class _Anchors:
    """Where a track of one net may end: on a pad, at a via, in a pour."""

    def __init__(self, segments, vias, pads, zones) -> None:
        copper = _copper_layers(segments, vias, pads, zones)
        # (x, y, radius, layers). A pad counts as a disk that covers its corners.
        self.disks = []
        for pad in pads:
            layers = expand_pad_layers(pad.layers, copper) & set(copper)
            if layers:
                r = max(math.hypot(pad.size_x or 0.0, pad.size_y or 0.0) / 2.0, 0.25)
                self.disks.append((pad.global_x, pad.global_y, r, layers))
        for via in vias:
            through = via.layers and "F.Cu" in via.layers and "B.Cu" in via.layers
            layers = set(copper if through else via.layers or copper)
            self.disks.append((via.x, via.y, max(via.size / 2.0, TOL), layers))
        self.zones = zones

    def holds(self, x: float, y: float, layer: str) -> bool:
        """Whether a track may end at this point."""
        return (any(layer in layers and (x - cx) ** 2 + (y - cy) ** 2 <= r * r
                    for cx, cy, r, layers in self.disks)
                or any(zone.layer == layer and point_in_polygon(x, y, zone.polygon)
                       for zone in self.zones))


def _joined_ends(segments) -> DisjointSets:
    """Track ends ``(segment index, 0 or 1)``, grouped where they meet.

    Two ends on a layer meet within half the track's width, since KRT writes some
    junctions with slightly different coordinates."""
    joined = DisjointSets()
    cells: dict[tuple[int, int, str], list] = defaultdict(list)
    for i, seg in enumerate(segments):
        tol = max(seg.width / 2.0, TOL)
        for end, x, y in ((0, seg.start_x, seg.start_y), (1, seg.end_x, seg.end_y)):
            joined.find((i, end))
            gx, gy = round(x / tol), round(y / tol)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for ox, oy, other in cells.get((gx + dx, gy + dy, seg.layer), ()):
                        if abs(x - ox) <= tol and abs(y - oy) <= tol:
                            joined.union((i, end), other)
            cells[(gx, gy, seg.layer)].append((x, y, (i, end)))
    return joined


def _trim_leaves(tracks: dict, held, locked=frozenset()) -> set:
    """Take off loose tracks, then those that become loose, until none is left.

    ``tracks`` gives the junctions of each track in order: two for a straight one, more
    for an arc, which is one track of many short pieces. ``held`` has the junctions
    where a track may end. Returns the tracks taken off; one in ``locked`` never is.

    A piece shorter than the reach of its own ends has one junction only. It has no
    loose end to start from, so it goes when nothing else is left at that junction."""
    at_node: dict = defaultdict(set)
    short: dict = defaultdict(set)
    for track, nodes in tracks.items():
        if len(set(nodes)) == 1:
            short[nodes[0]].add(track)
            if track in locked:                 # what leads to it stays as well
                held = held | {nodes[0]}
        else:
            for node in nodes:
                at_node[node].add(track)

    def loose_end(track) -> bool:
        """Whether the track ends on nothing, and joins no two things on its way."""
        nodes = tracks[track]
        live = {n for n in nodes if n in held or len(at_node[n]) > 1}
        return nodes[0] != nodes[-1] and len(live) < 2

    removed: set = set()
    work = [track for on in at_node.values() if len(on) == 1 for track in on]
    while work:
        track = work.pop()
        if track in removed or track in locked or not loose_end(track):
            continue
        removed.add(track)
        for node in set(tracks[track]):
            at_node[node].discard(track)
            work.extend(at_node[node])
    for node, pieces in short.items():
        if node not in held and not at_node[node]:
            removed |= pieces
    return removed


def _track_of(i: int, seg):
    """What names the track a piece belongs to. KRT reads an arc as many straight pieces
    with one uuid; they stay or go together."""
    return ("arc", seg.arc) if getattr(seg, "arc", 0) else i


def _tracks_and_holds(segments, vias, pads, zones) -> tuple[dict, set]:
    """``(tracks, held)`` of one net for :func:`_trim_leaves`."""
    joined = _joined_ends(segments)
    anchors = _Anchors(segments, vias, pads, zones)
    held = {joined.find((i, end)) for i, seg in enumerate(segments)
            for end, x, y in ((0, seg.start_x, seg.start_y), (1, seg.end_x, seg.end_y))
            if anchors.holds(x, y, seg.layer)}
    tracks: dict = defaultdict(list)
    for i, seg in enumerate(segments):
        tracks[_track_of(i, seg)] += (joined.find((i, 0)), joined.find((i, 1)))
    return tracks, held


def _locked_tracks(segments) -> set:
    return {_track_of(i, seg) for i, seg in enumerate(segments)
            if getattr(seg, "locked", False)}


def count_locked_dead_ends(segments, vias, pads, zones) -> int:
    """How many locked tracks of one net lead nowhere, and would go if not locked."""
    if not (locked := _locked_tracks(segments)):
        return 0
    return len(locked & _trim_leaves(*_tracks_and_holds(segments, vias, pads, zones)))


def select_candidate_stubs(net_id, segments, vias, pads, zones,
                           verbose=False) -> set[str]:
    """The uuids of the tracks and arcs of one net that lead nowhere.

    It leaves a doubtful one in place, and a locked one; :func:`prune_safe_for_net` is
    what makes removing the others safe."""
    tracks, held = _tracks_and_holds(segments, vias, pads, zones)
    removed = _trim_leaves(tracks, held, _locked_tracks(segments))
    if verbose and removed:
        print(f"    net {net_id}: {len(removed)} candidate stub segment(s)")
    return {seg.uuid for i, seg in enumerate(segments) if seg.uuid
            and _track_of(i, seg) in removed}


# --------------------------------------------------------------------------- #
# proving the pick safe
# --------------------------------------------------------------------------- #
def _net_orphan_count(pads, vias, segments, zones) -> int:
    return sum(map(len, find_net_orphans(pads, vias, segments, zones).values()))


def _partition(result) -> set[frozenset]:
    """Which pads are connected to each other. Group numbers differ from run to
    run, so the groups themselves are compared."""
    groups = defaultdict(set)
    for loc, root in result["pad_components"].items():
        # loc is (x, y, layer, component_ref); the layer does not name the pad
        groups[root].add((round(loc[0], 4), round(loc[1], 4), loc[3]))
    return {frozenset(v) for v in groups.values()}


def prune_safe_for_net(net_id, segments, vias, pads, zones,
                       verbose=False) -> tuple[set[str], bool]:
    """``(uuids to remove, passed)`` for one net. Nothing to remove when the pick
    would change which pads are connected, or would leave more loose ends."""
    cand = select_candidate_stubs(net_id, segments, vias, pads, zones, verbose)
    if not cand:
        return set(), True

    kept = [s for s in segments if s.uuid not in cand]
    before = krt.check_net_connectivity(net_id, segments, vias, pads, zones, TOL)
    after = krt.check_net_connectivity(net_id, kept, vias, pads, zones, TOL)
    orphans_before = _net_orphan_count(pads, vias, segments, zones)
    orphans_after = _net_orphan_count(pads, vias, kept, zones)

    reach_ok = (before["connected"] == after["connected"]
                and _partition(before) == _partition(after))
    # A ground track doubled by a pour can go without cutting anything and still
    # leave new loose ends behind.
    if reach_ok and orphans_after <= orphans_before:
        return cand, True
    if verbose:
        why = f"orphans {orphans_before}->{orphans_after}" if reach_ok else "reachability"
        print(f"    net {net_id}: REJECTED ({len(cand)} cand) — {why} would worsen")
    return set(), False


# --------------------------------------------------------------------------- #
# removing them from the file
# --------------------------------------------------------------------------- #
# A quoted text is one token: a bracket in a net name is no bracket of the file.
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]')
_TRACK = re.compile(r'"(?:[^"\\]|\\.)*"|\((?:segment|arc)\b')


def _block_end(text: str, start: int) -> int:
    """The index just after the ``(...)`` block that starts at ``start``."""
    depth = 0
    for m in _TOKEN.finditer(text, start):
        depth += {"(": 1, ")": -1}.get(m.group(), 0)
        if depth == 0:
            return m.end()
    message = f"the block at character {start} of the board is never closed"
    raise ValueError(message)


def _block_uuid(block: str) -> str | None:
    at = block.find("(uuid")
    parts = block[at:].split('"', 2) if at != -1 else []
    return parts[1] if len(parts) == 3 else None


def remove_segments_by_uuid(text: str, uuids: set[str]) -> tuple[str, int]:
    """``(text, count)`` without the ``(segment ...)`` and ``(arc ...)`` blocks whose
    uuid is in ``uuids``. Everything else stays as it is."""
    if not uuids:
        return text, 0
    out: list[str] = []
    i = removed = 0
    for m in _TRACK.finditer(text):
        if m.group()[0] != "(":
            continue
        j = m.start()
        end = _block_end(text, j)
        if _block_uuid(text[j:end]) in uuids:
            removed += 1
            out.append(text[i:j].rstrip("\t "))         # the line's indentation
            if text[end:end + 1] == "\n":
                end += 1
        else:
            out.append(text[i:end])
        i = end
    out.append(text[i:])
    return "".join(out), removed


# --------------------------------------------------------------------------- #
# command line
# --------------------------------------------------------------------------- #
def _by_net(items) -> dict:
    out = defaultdict(list)
    for item in items:
        out[item.net_id].append(item)
    return out


def prune_board(in_path: str, net_filter: str | None = None,
                verbose: bool = False) -> tuple[set[str], dict]:
    """``(uuids that can go, counts)`` for a board."""
    pcb = krt.parse_kicad_pcb(in_path)
    vias, zones = _by_net(pcb.vias), _by_net(pcb.zones)
    accept: set[str] = set()
    nets_pruned = nets_rejected = locked_kept = 0
    for net_id, segments in _by_net(pcb.segments).items():
        name = pcb.nets[net_id].name if net_id in pcb.nets else ""
        if net_filter and name != net_filter:
            continue
        others = (vias.get(net_id, []), pcb.pads_by_net.get(net_id, []),
                  zones.get(net_id, []))
        locked_kept += count_locked_dead_ends(segments, *others)
        uuids, ok = prune_safe_for_net(net_id, segments, *others, verbose)
        if uuids:
            accept |= uuids
            nets_pruned += 1
        elif not ok:
            nets_rejected += 1
    return accept, {"nets_pruned": nets_pruned, "nets_rejected": nets_rejected,
                    "locked_kept": locked_kept,
                    "segments_total": len(pcb.segments)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="input .kicad_pcb")
    ap.add_argument("output", nargs="?", help="output path (default: <input>_pruned.kicad_pcb)")
    ap.add_argument("--overwrite", action="store_true", help="write back to input in place")
    ap.add_argument("--net", help="only prune this net")
    ap.add_argument("--dry-run", action="store_true", help="report only; write nothing")
    ap.add_argument("--verbose", "-v", action="store_true")
    args = ap.parse_args()
    krt.need("parse_kicad_pcb", "check_net_connectivity")

    print(f"Loading {args.input}...")
    accept, stats = prune_board(args.input, args.net, args.verbose)

    print("\nSafe orphan-stub prune:")
    print(f"  segments on board:   {stats['segments_total']}")
    print(f"  removable stubs:     {len(accept)}  "
          f"(across {stats['nets_pruned']} net(s))")
    print(f"  kept, locked:        {stats['locked_kept']}")
    if stats["nets_rejected"]:
        print(f"  nets rejected by gate: {stats['nets_rejected']} "
              f"(prune would have changed reachability)")
    if not accept:
        print("\nNothing to prune.")
    if args.dry_run or not accept:
        return 0

    with open(args.input, encoding="utf-8") as f:
        text = f.read()
    new_text, removed = remove_segments_by_uuid(text, accept)
    out = args.input if args.overwrite else (
        args.output or args.input.rsplit(".kicad_pcb", 1)[0] + "_pruned.kicad_pcb")
    with open(out, "w", encoding="utf-8") as f:
        f.write(new_text)
    print(f"\nRemoved {removed} segment(s) -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(krt.run(main))
