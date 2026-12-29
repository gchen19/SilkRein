#!/usr/bin/env python3
"""Give the fine-pitch edge pads of QFP and QFN parts a short way out before routing.

On a 0.5 mm pitch part the gap between two pads is about 0.2 mm. A track with its
clearances does not fit in it, so the router cannot turn an escaped pad toward its
destination. A track straight outward does fit, because those tracks are a whole
pitch apart. So each pad gets a **dogbone**: a short track outward to a via, and the
router goes on from the via on any layer.

Vias one pitch apart would touch, so every second one sits further out
(``--stagger``). A dogbone is laid only where it keeps clear of the copper on the
board, of the dogbones laid before it and of the board's edge, by the rule
``plane_escape.py`` goes by. Pads are checked by their real rounded
rectangle and per layer; a circle around a long power pad refuses good places. Nothing
is let go of a clearance: KiCad's DRC forgives nothing either. A pad on a net with no other
pad is left alone, and so is one that has no clean place: the router may still
reach it on the surface.

Runs BEFORE the router.

    python qfp_dogbone_fanout.py in.kicad_pcb out.kicad_pcb
        [--components U102 U301] [--nets ...] [--exclude-nets GND +3.3V ...]
        [--inner-layer In1.Cu] [--via-size 0.4] [--via-drill 0.2]
        [--stub-width 0.15] [--clearance 0.2] [--stagger 0.5] [--retry] [-v]

Needs the KiCadRoutingTools tree named by ``$KICAD_ROUTING_TOOLS_DIR``
(krt_adapter.py).
"""
from __future__ import annotations

import argparse
import math
import sys
import uuid
from collections import Counter, defaultdict
from typing import NamedTuple

import krt_adapter as krt
from copper_geometry import (
    BoardEdge,
    in_foreign_shape,
    pad_is_fine_pitch,
    point_segment_distance,
    point_to_rect_distance,
    segment_distance,
)
from plane_escape import board_edge

#: Boards of this file version and later name a track's net instead of numbering it.
NAMED_NETS_VERSION = 20250000

# KiCadRoutingTools' check_drc forgives 5 % of a clearance. That is for grading a
# finished board; copper is placed at the whole clearance (#937). This is only for the
# last digit of a sum, below KiCad's own unit of 1 nm.
_ROUNDING = 1e-7
# A track is measured at points this far apart (mm). Between two of them it can be nearer
# to a corner by less than 0.1 um.
_STEP = 0.01

# uuids are made from the pad's name, so that the same board gives the same file.
_UUID_NS = uuid.UUID("7d0f9e2a-3c4b-4a1d-8e6f-1a2b3c4d5e6f")


def _uid(seed: str) -> str:
    return str(uuid.uuid5(_UUID_NS, seed))


# --------------------------------------------------------------------------- #
# layers
# --------------------------------------------------------------------------- #
def _copper(pcb) -> list[str]:
    return pcb.board_info.copper_layers if pcb.board_info else []


def _resolve_inner_layer(pcb, requested: str, surface: str = "F.Cu") -> str:
    """``requested`` when the board has it, else its first copper layer that is not
    the surface (``B.Cu`` on a 2-layer board). A board that lists no layers takes
    the caller's word."""
    copper = _copper(pcb)
    if not copper or requested in copper:
        return requested
    return next((layer for layer in copper if layer != surface), requested)


def _through_via_bottom(pcb, surface: str = "F.Cu") -> str:
    """The far copper layer for a dogbone via.

    The via goes through the whole board, not only down to the inner layer: the
    router and the clearance check treat every via that way, and a via that stops
    at In1 is an open net as soon as the router leaves it on In2."""
    return next((layer for layer in reversed(_copper(pcb)) if layer != surface), "B.Cu")


# --------------------------------------------------------------------------- #
# parts and pads
# --------------------------------------------------------------------------- #
def detect_fine_pitch_components(pcb, min_pads: int = 8) -> list[str]:
    """The parts with at least ``min_pads`` fine-pitch SMD pads."""
    return [ref for ref, fp in pcb.footprints.items()
            if sum(1 for p in fp.pads if p.drill == 0 and pad_is_fine_pitch(p, pcb))
            >= min_pads]


_OUTWARD = {"top": (0.0, -1.0), "bottom": (0.0, 1.0),
            "left": (-1.0, 0.0), "right": (1.0, 0.0)}


def _pad_edge(pad, bbox, tol=0.4) -> str | None:
    """The side of the part the pad is on, or None for one further inside. ``bbox``
    goes around the pad centres: ``(min_x, min_y, max_x, max_y)``."""
    min_x, min_y, max_x, max_y = bbox
    x, y = pad.global_x, pad.global_y
    d = {"top": abs(y - min_y), "bottom": abs(y - max_y),
         "left": abs(x - min_x), "right": abs(x - max_x)}
    side = min(d, key=d.__getitem__)
    return side if d[side] <= tol else None


# --------------------------------------------------------------------------- #
# clearances
# --------------------------------------------------------------------------- #
class _Pad(NamedTuple):
    """A pad on the board, as an upright rounded rectangle."""
    x: float
    y: float
    half_x: float
    half_y: float
    corner: float           # radius of its corners
    drill: float            # radius of its hole, 0 without one
    net: int
    surface: bool           # it has copper on the surface layer


class _Via(NamedTuple):
    x: float
    y: float
    copper: float           # radius
    drill: float            # radius
    net: int


class _Track(NamedTuple):
    x1: float
    y1: float
    x2: float
    y2: float
    half: float             # half its width
    net: int
    layer: str


def _pad_corner_radius(pad) -> float:
    if pad.shape in ("circle", "oval"):
        return min(pad.size_x, pad.size_y) / 2.0
    if pad.shape == "roundrect":
        return pad.roundrect_rratio * min(pad.size_x, pad.size_y)
    return 0.0


class _Obstacles:
    """The copper and holes on the board, its edge, and the dogbones laid so far."""

    _CELL = 1.0             # side of a grid cell (mm)

    def __init__(self, pcb, surface="F.Cu", edge: BoardEdge | None = None):
        self.surface = surface
        self.edge = edge or BoardEdge([], None, [], 0.0)
        self.pads: dict[tuple[int, int], list[_Pad]] = defaultdict(list)
        self.vias: dict[tuple[int, int], list[_Via]] = defaultdict(list)
        self._max_half = 0.0        # half of the largest item, for the search reach
        for fp in pcb.footprints.values():
            for p in fp.pads:
                hx, hy = p.size_x / 2.0, p.size_y / 2.0
                self._max_half = max(self._max_half, hx, hy)
                on_surface = p.drill > 0 or surface in p.layers or "*.Cu" in p.layers
                self.pads[self._cell(p.global_x, p.global_y)].append(_Pad(
                    p.global_x, p.global_y, hx, hy, _pad_corner_radius(p),
                    p.drill / 2.0, p.net_id, on_surface))
        for v in pcb.vias:
            self._max_half = max(self._max_half, v.size / 2.0)
            self.vias[self._cell(v.x, v.y)].append(
                _Via(v.x, v.y, v.size / 2.0, v.drill / 2.0, v.net_id))
        self.tracks = [_Track(s.start_x, s.start_y, s.end_x, s.end_y, s.width / 2.0,
                              s.net_id, s.layer) for s in pcb.segments]
        self._drawn = [s for s in pcb.segments if getattr(s, "graphic_ring", None)]
        self.new_vias: list[_Via] = []
        self.new_stubs: list[_Track] = []

    def _cell(self, x, y) -> tuple[int, int]:
        return int(x / self._CELL), int(y / self._CELL)

    def _near(self, grid, x, y, reach):
        cx, cy = self._cell(x, y)
        span = int(reach / self._CELL) + 1
        for dx in range(-span, span + 1):
            for dy in range(-span, span + 1):
                yield from grid.get((cx + dx, cy + dy), ())

    def via_ok(self, via: _Via, clearance: float, hole_clear: float) -> bool:
        """Whether a through via here keeps clear of everything.

        A pad of its own net may touch it; a via of its own net may not, and no two
        holes may come too close."""
        x, y = via.x, via.y
        if not self.edge.clears(x, y, x, y, via.copper):
            return False
        gap, hole_gap = clearance - _ROUNDING, hole_clear - _ROUNDING
        reach = via.copper + self._max_half + clearance
        for p in self._near(self.pads, x, y, reach):
            if p.net != via.net and point_to_rect_distance(
                    x, y, p.x, p.y, p.half_x, p.half_y, p.corner) < via.copper + gap:
                return False
            if p.drill > 0 and math.hypot(x - p.x, y - p.y) < via.drill + p.drill + hole_gap:
                return False
        for v in (*self._near(self.vias, x, y, reach), *self.new_vias):
            d = math.hypot(x - v.x, y - v.y)
            if (d < via.copper + v.copper + gap
                    or (v.drill > 0 and d < via.drill + v.drill + hole_gap)):
                return False
        return not in_foreign_shape(x, y, via.net, self._drawn) and not any(
            t.net != via.net and t.layer.endswith(".Cu")
            and point_segment_distance(x, y, t.x1, t.y1, t.x2, t.y2) < via.copper + t.half + gap
            for t in (*self.tracks, *self.new_stubs))

    def _point_ok(self, x: float, y: float, half: float, net: int, gap: float,
                  reach: float) -> bool:
        """Whether a track of half-width ``half`` on the surface is clear at a point."""
        return not (
            any(p.net != net and p.surface and point_to_rect_distance(
                    x, y, p.x, p.y, p.half_x, p.half_y, p.corner) < half + gap
                for p in self._near(self.pads, x, y, reach))
            or any(v.net != net and math.hypot(x - v.x, y - v.y) < half + v.copper + gap
                   for v in self._near(self.vias, x, y, reach)))

    def stub_ok(self, stub: _Track, clearance: float) -> bool:
        """Whether a track on the surface keeps clear of the copper of other nets and
        of the board's edge."""
        x1, y1, x2, y2, half, net, _layer = stub
        if not self.edge.clears(x1, y1, x2, y2, half):
            return False
        gap = clearance - _ROUNDING
        reach = half + self._max_half + clearance
        steps = max(8, int(math.hypot(x2 - x1, y2 - y1) / _STEP))
        if not all(self._point_ok(x1 + i / steps * (x2 - x1), y1 + i / steps * (y2 - y1),
                                  half, net, gap, reach) for i in range(steps + 1)):
            return False
        if any(v.net != net
               and point_segment_distance(v.x, v.y, x1, y1, x2, y2) < half + v.copper + gap
               for v in self.new_vias):
            return False
        return not any(
            t.net != net and t.layer == self.surface
            and segment_distance(x1, y1, x2, y2, t.x1, t.y1, t.x2, t.y2) < half + t.half + gap
            for t in (*self.tracks, *self.new_stubs))


# --------------------------------------------------------------------------- #
# planning
# --------------------------------------------------------------------------- #
class _Job(NamedTuple):
    """One pad to escape."""
    ref: str
    side: str
    pad: object
    row: int                # 0 or 1: neighbours take turns, so their vias clear


# (extra depth in staggers, degrees off straight), tried in this order
_NOMINAL = ((0.0, 0.0),)
_RETRIES = tuple(
    (extra, deg) for extra in (0.0, 1.0, 2.0)
    for deg in (0.0, 6.0, -6.0, 12.0, -12.0, 18.0, -18.0)
    if (extra, deg) != (0.0, 0.0))


def _jobs(pcb, components, nets, exclude_nets, surface) -> list[_Job]:
    """The pads to escape: on an edge of a named part, on a net with somewhere to
    go. ``nets`` limits them to those names; empty or None takes every net."""
    pads_on_net = Counter(p.net_id for fp in pcb.footprints.values() for p in fp.pads)
    out = []
    for ref in components:
        fp = pcb.footprints.get(ref)
        smd = [p for p in fp.pads if p.drill == 0 and surface in p.layers] if fp else []
        if not smd:
            continue
        xs, ys = [p.global_x for p in smd], [p.global_y for p in smd]
        bbox = (min(xs), min(ys), max(xs), max(ys))
        by_side = defaultdict(list)
        for p in smd:
            side = _pad_edge(p, bbox)
            if (side is None or p.net_id == 0 or pads_on_net[p.net_id] < 2
                    or (nets and p.net_name not in nets) or p.net_name in exclude_nets):
                continue
            by_side[side].append(p)
        for side, pads in by_side.items():
            along = "global_x" if side in ("top", "bottom") else "global_y"
            pads.sort(key=lambda q, along=along: getattr(q, along))
            out += [_Job(ref, side, p, i % 2) for i, p in enumerate(pads)]
    return out


def plan_dogbones(pcb, components, nets, exclude_nets, *, via_size, via_drill,
                  stub_width, clearance, hole_clear, stagger, surface="F.Cu",
                  verbose=False, retry=False, edge: BoardEdge | None = None
                  ) -> tuple[list[dict], int]:
    """``(dogbones, pads left out)``. A dogbone is ``{ref, pad, net_id, pad_xy,
    via_xy}``. ``edge`` is the board's (:func:`plane_escape.board_edge`); without it
    the edge is not looked at.

    Every pad first gets the straight place. With ``retry`` the ones that did not
    fit are tried again further out and at a small angle. That second pass comes
    after all pads have had the first, so it only ever adds dogbones."""
    obst = _Obstacles(pcb, surface, edge)
    plan: list[dict] = []

    def attempt(job: _Job, places) -> bool:
        p, (ux, uy) = job.pad, _OUTWARD[job.side]
        half = (p.size_y if job.side in ("top", "bottom") else p.size_x) / 2.0
        base = half + clearance + via_size / 2.0
        for extra, deg in places:
            depth = base + job.row * stagger + extra * stagger
            ca, sa = math.cos(math.radians(deg)), math.sin(math.radians(deg))
            x = p.global_x + (ux * ca - uy * sa) * depth
            y = p.global_y + (ux * sa + uy * ca) * depth
            via = _Via(x, y, via_size / 2.0, via_drill / 2.0, p.net_id)
            stub = _Track(p.global_x, p.global_y, x, y, stub_width / 2.0, p.net_id, surface)
            if obst.via_ok(via, clearance, hole_clear) and obst.stub_ok(stub, clearance):
                obst.new_vias.append(via)
                obst.new_stubs.append(stub)
                plan.append({"ref": job.ref, "pad": p.pad_number, "net_id": p.net_id,
                             "pad_xy": (p.global_x, p.global_y), "via_xy": (x, y)})
                return True
        return False

    left = [job for job in _jobs(pcb, components, nets, exclude_nets, surface)
            if not attempt(job, _NOMINAL)]
    if retry:
        left = [job for job in left if not attempt(job, _RETRIES)]
    if verbose:
        for job in left:
            print(f"    skip {job.ref}.{job.pad.pad_number} ({job.pad.net_name})"
                  " — no clear place")
    return plan, len(left)


# --------------------------------------------------------------------------- #
# writing
# --------------------------------------------------------------------------- #
def _net_token(pcb, net_id) -> str:
    """``(net 7)`` or ``(net "GND")``, whichever this board's own tracks use."""
    if pcb.kicad_version >= NAMED_NETS_VERSION:
        return f'(net "{pcb.net_id_to_name.get(net_id, "")}")'
    return f"(net {net_id})"


def emit(pcb, in_text, plan, surface, via_size, via_drill, stub_width) -> str:
    """The board's text with the dogbones added at its end."""
    bottom = _through_via_bottom(pcb, surface)
    blocks = []
    for d in plan:
        (px, py), (vx, vy) = d["pad_xy"], d["via_xy"]
        net, name = _net_token(pcb, d["net_id"]), f"{d['ref']}.{d['pad']}"
        blocks.append(
            f"\t(segment (start {px:.6f} {py:.6f}) (end {vx:.6f} {vy:.6f}) "
            f'(width {stub_width}) (layer "{surface}") {net} '
            f'(uuid "{_uid(name + ":stub")}"))')
        blocks.append(
            f"\t(via (at {vx:.6f} {vy:.6f}) (size {via_size}) (drill {via_drill}) "
            f'(layers "{surface}" "{bottom}") {net} '
            f'(uuid "{_uid(name + ":via")}"))')
    idx = in_text.rstrip().rfind(")")
    return in_text[:idx] + "\n" + "\n".join(blocks) + "\n" + in_text[idx:]


# --------------------------------------------------------------------------- #
# command line
# --------------------------------------------------------------------------- #
def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--components", nargs="*", default=None,
                    help="component refs to fan out (default: auto-detect fine-pitch)")
    ap.add_argument("--nets", nargs="*", default=None,
                    help="only escape pads on these nets (default: all signal)")
    ap.add_argument("--nets-file", default=None,
                    help="file with one net name per line to escape, for example the "
                         "failed nets of an earlier route")
    ap.add_argument("--exclude-nets", nargs="*", default=["GND", "+3.3V", "GNDA"],
                    help="never escape pads on these (plane/power) nets")
    ap.add_argument("--inner-layer", default="In1.Cu",
                    help="checked against the board and named in the output; the via "
                         "goes through the whole board either way")
    ap.add_argument("--surface", default="F.Cu")
    ap.add_argument("--via-size", type=float, default=0.4)
    ap.add_argument("--via-drill", type=float, default=0.2)
    ap.add_argument("--stub-width", type=float, default=0.15)
    ap.add_argument("--clearance", type=float, default=0.2)
    ap.add_argument("--hole-to-hole-clearance", type=float, default=0.2)
    ap.add_argument("--stagger", type=float, default=0.5)
    ap.add_argument("--retry", action="store_true",
                    help="try the pads that did not fit again, further out and at a "
                         "small angle. More pads get out, into a denser field")
    ap.add_argument("--verbose", "-v", action="store_true")
    return ap


def main() -> int:
    args = _parser().parse_args()
    krt.need("parse_kicad_pcb", "board_edge_geometry")
    print(f"Loading {args.input}...")
    pcb = krt.parse_kicad_pcb(args.input)
    components = args.components or detect_fine_pitch_components(pcb)
    print(f"Fine-pitch components: {components}")

    inner = _resolve_inner_layer(pcb, args.inner_layer, args.surface)
    if inner != args.inner_layer:
        print(f"  inner layer {args.inner_layer!r} not on this board "
              f"({pcb.board_info.copper_layers}); dropping to {inner!r}")

    # Stripped as KRT's own scripts do: a name that starts with a dash is given as
    # " -SOLAR", or argparse takes it for an option.
    nets = {n.strip() for n in args.nets or ()}
    exclude = {n.strip() for n in args.exclude_nets}
    if args.nets_file:
        with open(args.nets_file, encoding="utf-8") as f:
            nets |= {ln.strip() for ln in f if ln.strip()}
    plan, skipped = plan_dogbones(
        pcb, components, nets, exclude, via_size=args.via_size,
        via_drill=args.via_drill, stub_width=args.stub_width, clearance=args.clearance,
        hole_clear=args.hole_to_hole_clearance, stagger=args.stagger,
        surface=args.surface, verbose=args.verbose, retry=args.retry,
        edge=board_edge(pcb, args.input))

    print("\nDogbone escape fanout:")
    print(f"  dogbones placed: {len(plan)}")
    print(f"  pads skipped (no clear place): {skipped}")
    for ref, n in sorted(Counter(d["ref"] for d in plan).items()):
        print(f"    {ref}: {n}")
    if not plan:
        print("\nNothing to fan out.")
        return 0

    with open(args.input, encoding="utf-8") as f:
        text = f.read()
    text = emit(pcb, text, plan, args.surface, args.via_size, args.via_drill,
                args.stub_width)
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"\nWrote {len(plan)} dogbones -> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(krt.run(main))
