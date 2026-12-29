"""One board of small nets, a rule of KiCad's connectivity on each, for ``test_copper_pieces_989``.

``CASES`` maps a net to ``(its items, the pieces it is in)``; ``None`` is a net nobody
should put a number on. A net is drawn round its own origin and laid out on a grid.
"""
from __future__ import annotations

import re
from itertools import count
from pathlib import Path

from silkrein.core import sexpr

_parts = count(1)
NET, OTHER = "@NET", "@OTHER"
#: A pad far from the rest: a piece of its own, so a net is never a pour alone.
STRANGER = "R99"


def track(x0, y0, x1, y1, w=0.2, layer="F.Cu", net=NET):
    return (f'(segment (start {x0} {y0}) (end {x1} {y1}) (width {w}) (layer "{layer}") '
            f'{net} (uuid @ID))')


def arc(a, m, b):
    return (f'(arc (start {a[0]} {a[1]}) (mid {m[0]} {m[1]}) (end {b[0]} {b[1]}) (width 0.2) '
            f'(layer "F.Cu") {NET} (uuid @ID))')


def via(x, y, size=0.6, *, span='"F.Cu" "B.Cu"', kind="", more="", net=NET):
    return (f'(via {kind} (at {x} {y}) (size {size}) (drill 0.3) (layers {span}) {more} '
            f'{net} (uuid @ID))')


def pad(x, y, w=1, h=1, shape="rect", *, number="1", kind="smd", layers='"F.Cu" "F.Mask"',
        more="", angle=0, net=NET):
    drill = "(drill 0.4)" if kind != "smd" and "(drill" not in more else ""
    return (f'(pad "{number}" {kind} {shape} (at {x} {y} {angle}) (size {w} {h}) {drill} '
            f'(layers {layers}) {more} {net} (uuid @ID))')


def part(*pads, more="", ref=None):
    return (f'(footprint "t:x" (layer "F.Cu") (uuid @ID) (at 0 0) (property "Reference" '
            f'"{ref or f"U{next(_parts)}"}" (at 0 0) (layer "F.SilkS") (uuid @ID)) {more} '
            f'{"".join(pads)})')


def ring(x0, y0, x1, y1):
    return f"(pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1}))"


def zone(*fills, layer="F.Cu", outline=(0, 0, 5, 5), net=NET,
         more="(filled_areas_thickness no)"):
    filled = "".join(f'(filled_polygon (layer "{layer}") {ring(*f)})' for f in fills)
    return (f'(zone {net} (layer "{layer}") (uuid @ID) (hatch edge 0.5) (connect_pads (clearance '
            f'0.2)) (min_thickness 0.2) {more} (fill yes (thermal_gap 0.3) '
            f'(thermal_bridge_width 0.3)) (polygon {ring(*outline)}) {filled})')


def drawing(shape, net=NET, *, fill="no", width=0.2):
    return (f'({shape} (stroke (width {width}) (type solid)) (fill {fill}) (layer "F.Cu") '
            f'{net} (uuid @ID))')


FAR = part(pad(12, 12), ref=STRANGER)
THT = {"kind": "thru_hole", "layers": '"*.Cu" "*.Mask"'}
UNUSED = "(remove_unused_layers yes) (keep_end_layers yes)"
FINGER = ("(options (clearance outline) (anchor rect)) (primitives (gr_poly "
          + ring(0, -0.1, 3, 0.1) + " (width 0) (fill yes)))")
HOOP = ("(options (clearance outline) (anchor rect)) (primitives "
        "(gr_circle (center 0 0) (end 2 0) (width 0.2) (fill no)))")
CHAMFER = "(roundrect_rratio 0) (chamfer_ratio 0.3) (chamfer top_left)"


def _two(a, b, **kw):
    return part(pad(*a, **kw)) + part(pad(*b, **kw))


CASES: dict[str, tuple[str, int | None]] = {
    # a track and a pad
    "track ends inside two pads, not at the middle": (
        _two((0, 0), (5, 0)) + track(0.4, 0.4, 4.6, 0.3), 1),
    "track runs through a pad": (part(pad(0, 0)) + track(-2, 0, 2, 0), 1),
    "track runs over the edge of a pad": (part(pad(0, 0)) + track(-2, 0.55, 2, 0.55), 1),
    "round end of a track on a pad": (part(pad(0, 0)) + track(0.55, 0, 3, 0), 1),
    "track stops short of a pad": (part(pad(0, 0)) + track(0.65, 0, 3, 0), 2),
    "track to the corner a round pad has not": (
        part(pad(0, 0, 2, 2, "circle")) + track(0.8, 0.8, 4, 4), 2),
    "track to a chamfer": (part(pad(0, 0, 2, 2, "roundrect", more=CHAMFER))
                           + track(-0.85, -0.85, -3, -3), 2),
    "track to the corner across from it": (part(pad(0, 0, 2, 2, "roundrect", more=CHAMFER))
                                           + track(0.95, 0.95, 3, 3), 1),
    "track to the wide side of a trapezoid": (
        part(pad(0, 0, 2, 2, "trapezoid", more="(rect_delta 0 1)"))
        + track(-1.15, 0.9, -4, 0.9), 1),
    "track to its narrow side": (
        part(pad(0, 0, 2, 2, "trapezoid", more="(rect_delta 0 1)"))
        + track(-0.95, -0.9, -4, -0.9), 2),
    "track to a pad off its hole": (
        part(pad(0, 0, 2, 1, more="(drill 0.4 (offset 0.8 0))", **THT)) + track(1.6, 0, 4, 0), 1),
    # custom pads
    "track to the far end of a custom pad": (
        part(pad(0, 0, 0.3, 0.3, "custom", more=FINGER)) + track(2.8, 0, 2.8, 3), 1),
    "track beside it": (
        part(pad(0, 0, 0.3, 0.3, "custom", more=FINGER)) + track(2.8, 0.5, 2.8, 3), 2),
    "track to a turned custom pad": (
        part(pad(0, 0, 0.3, 0.3, "custom", more=FINGER, angle=90)) + track(0, -2.8, 3, -2.8), 1),
    "track inside a hoop": (
        part(pad(0, 0, 0.3, 0.3, "custom", more=HOOP)) + track(1, 0, 1, 0.5), 2),
    # tracks
    "crossing tracks on one layer": (track(-2, 0, 2, 0) + track(0, -2, 0, 2), 1),
    "crossing tracks on two layers": (track(-2, 0, 2, 0) + track(0, -2, 0, 2, layer="B.Cu"), 2),
    "track ends beside the middle of another": (track(-2, 0, 2, 0, 0.4) + track(0, 0.25, 0, 2), 1),
    "track stops short of another": (track(-2, 0, 2, 0, 0.4) + track(0, 0.35, 0, 2), 2),
    "track on the bow of an arc": (arc((0, 0), (1, 1), (2, 0)) + track(1, 1.05, 1, 4), 1),
    "track on the chord of an arc": (arc((0, 0), (1, 1), (2, 0)) + track(1, 0, 1, -4), 2),
    "track on nothing": (part(pad(0, 0)) + track(5, 5, 6, 6), 2),
    "track that opens the mask": (part(pad(0, 0)) + track(0, 0, 3, 0).replace(
        '(layer "F.Cu")', '(layers "F.Cu" "F.Mask")') + track(3, 0, 6, 0), 1),
    # vias and holes
    "via off the middle of a pad": (part(pad(0, 0)) + via(0.3, 0.3) + track(
        0.3, 0.3, 3, 3, layer="B.Cu"), 1),
    "via beside a pad, its ring on it": (part(pad(0, 0)) + via(0.7, 0), 1),
    "blind via, track on a layer it has": (
        via(0, 0, span='"F.Cu" "In1.Cu"', kind="blind") + track(0, 0, 3, 0, layer="In1.Cu"), 1),
    "blind via, track on a layer it has not": (
        via(0, 0, span='"F.Cu" "In1.Cu"', kind="blind") + track(0, 0, 3, 0, layer="B.Cu"), 2),
    "plated pad joins the layers": (
        part(pad(0, 0, **THT)) + track(0, 0, 3, 0, layer="In1.Cu")
        + track(0, 0, 0, 3, layer="B.Cu"), 1),
    "track to a land that may be gone": (
        part(pad(0, 0, 2, 2, more=UNUSED, **THT)) + track(0.8, 0, 3, 0, layer="In1.Cu"), None),
    "track to the hole of such a pad": (
        part(pad(0, 0, 2, 2, more=UNUSED, **THT)) + track(0, 0, 3, 0, layer="In1.Cu"), 1),
    "bare hole and paste aperture on the net": (
        part(pad(0, 0)) + part(pad(5, 0, 1, 1, "circle", kind="np_thru_hole", more="(drill 1)",
                                   layers='"*.Cu" "*.Mask"')) + part(pad(8, 0, layers='"F.Paste"')),
        1),
    # pads
    "pads that overlap": (_two((0, 0), (0.8, 0)), 1),
    "pads apart": (_two((0, 0), (1.2, 0)), 2),
    "two pads of one number": (part(pad(0, 0), pad(5, 0)), 2),
    "two pads of one number, a jumper": (
        part(pad(0, 0), pad(5, 0), more="(duplicate_pad_numbers_are_jumpers yes)"), 1),
    "a jumper group": (part(pad(0, 0), pad(5, 0, number="2"),
                            more='(jumper_pad_groups ("1" "2"))'), 1),
    "a net tie": (part(pad(0, 0), pad(5, 0, number="2"), more='(net_tie_pad_groups "1,2")'), 2),
    # pours
    "zone joins two tracks": (track(-3, 2, 1, 2) + track(4, 2, 8, 2) + zone((0, 0, 5, 5)), 1),
    "zone in two islands does not": (
        track(-3, 2, 1, 2) + track(4, 2, 8, 2) + zone((0, 0, 2, 5), (3, 0, 5, 5)), 2),
    "zone island on nothing is not counted": (
        track(-3, 2, 1, 2) + zone((0, 0, 2, 5), (3, 0, 5, 5)), 1),
    "track through a zone, no end in it": (
        FAR + track(-3, 2, 8, 2) + zone((0, 0, 5, 5)) + part(pad(4, 4)), 2),
    "track along the edge of a zone": (
        FAR + track(-3, -0.05, 8, -0.05) + zone((0, 0, 5, 5)) + part(pad(4, 4)), 2),
    "via in the gap of a zone": (
        FAR + via(2, 2) + zone((0, 0, 5, 1), (0, 3, 5, 5)) + part(pad(4, 4)), 3),
    "via that a zone does not connect": (
        FAR + via(2, 2, more=UNUSED + " (zone_layer_connections)") + track(2, 2, 2, 7)
        + zone((0, 0, 5, 5), layer="In1.Cu") + track(4, 4, 9, 4, layer="In1.Cu"), 3),
    "via that it does": (
        FAR + via(2, 2, more=UNUSED + ' (zone_layer_connections "In1.Cu")') + track(2, 2, 2, 7)
        + zone((0, 0, 5, 5), layer="In1.Cu") + track(4, 4, 9, 4, layer="In1.Cu"), 2),
    "zones that overlap": (
        FAR + track(-3, 2, 1, 2) + track(7, 2, 12, 2) + zone((0, 0, 5, 5))
        + zone((4, 1, 9, 4), outline=(4, 1, 9, 4)), 2),
    "zones edge to edge": (
        FAR + track(-3, 2, 1, 2) + track(7, 2, 12, 2) + zone((0, 0, 5, 5))
        + zone((5, 0, 9, 5), outline=(5, 0, 9, 5)), 2),
    "zones that only cross": (
        FAR + track(-3, 2.5, 1, 2.5) + track(2.5, -3, 2.5, 1) + zone((0, 2, 5, 3))
        + zone((2, 0, 3, 5)), None),
    "zone with no fill": (_two((1, 1), (4, 4)) + zone(), None),
    "zone with no fill beside a whole track": (
        _two((1, 1), (4, 1)) + track(1, 1, 4, 1) + zone(), None),
    "zone filled by KiCad 6": (_two((1, 1), (4, 4)) + zone((0, 0, 5, 5), more=""), None),
    "stale: another net's track through the fill": (
        _two((1, 1), (4, 4)) + zone((0, 0, 5, 5)) + track(-1, 2.5, 6, 2.5, net=OTHER), None),
    "stale: another net's pad in the fill": (
        _two((1, 1), (4, 4)) + zone((0, 0, 5, 5)) + part(pad(2.5, 2.5, 0.5, 0.5, net=OTHER)), None),
    "stale: another net's zone across the fill": (
        _two((1, 1), (4, 4)) + zone((0, 0, 5, 5)) + zone((2, 0, 3, 5), net=OTHER), None),
    "stale: the outline was drawn smaller": (
        _two((1, 1), (4, 4)) + zone((0, 0, 5, 5), outline=(0, 0, 5, 3)), None),
    # drawings
    "drawing on the net joins": (
        _two((0, 0), (5, 0)) + drawing("gr_line (start 0 0) (end 5 0)"), 1),
    "drawing on no net may join": (
        _two((0, 0), (5, 0)) + drawing("gr_line (start 0 0) (end 5 0)", net=""), None),
    "drawing on no net that joins nothing": (
        _two((0, 0), (5, 0)) + drawing("gr_line (start 0 0) (end 2 0)", net=""), 2),
    "pad in the middle of a drawn ring": (
        part(pad(0, 0)) + drawing("gr_circle (center 0 0) (end 3 0)"), 2),
    "pad on a drawn disc": (
        part(pad(0, 0)) + drawing("gr_circle (center 0 0) (end 3 0)", fill="yes"), 1),
    # another net's copper, and too close to tell
    "another net's track joins two pads": (
        _two((0, 0), (5, 0)) + track(0, 0, 5, 0, net=OTHER), None),
    "track to a pad, edge to edge": (part(pad(0, 0)) + track(0.6, 0, 3, 0), None),
}

HEAD = """(kicad_pcb (version 20241229) (generator "test") (general (thickness 1.6)) (paper "A2")
(layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) (2 "B.Cu" signal)
(13 "F.Paste" user) (5 "F.SilkS" user) (1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user))
(setup) (net 0 "") (net 1 "other")
"""


def _moved(item: str, dx: float, dy: float) -> str:
    """A footprint by its own position; anything else point by point."""
    if item.startswith("(footprint"):
        return item.replace("(at 0 0)", f"(at {dx} {dy})", 1)
    return re.sub(r"\((start|mid|end|xy|at|center) (-?[\d.]+) (-?[\d.]+)",
                  lambda m: f"({m[1]} {float(m[2]) + dx:.6f} {float(m[3]) + dy:.6f}", item)


def _items(text: str) -> list[str]:
    out, depth, start = [], 0, 0
    for i, c in enumerate(text):
        if c == "(":
            start, depth = (i if not depth else start), depth + 1
        elif c == ")":
            depth -= 1
            if not depth:
                out.append(text[start:i + 1])
    return out


def write(path: Path) -> Path:
    """The board of all ``CASES``, a net each."""
    ids, nets, body = count(1), [], []
    for n, (name, (text, _want)) in enumerate(CASES.items()):
        quoted = sexpr.quote(name)
        nets.append(f"(net {n + 2} {quoted})")
        for item in _items(text):
            both = f"(net {n + 2}) (net_name {quoted})" if item.startswith("(zone") else (
                f"(net {n + 2} {quoted})" if item.startswith("(footprint") else f"(net {n + 2})")
            other = both.replace(f"(net {n + 2}", "(net 1").replace(quoted, '"other"')
            placed = _moved(item, 20 + n % 12 * 30, 20 + n // 12 * 30)
            body.append(re.sub("@ID", lambda _m: f'"{next(ids):08d}-0000-0000-0000-000000000000"',
                               placed)
                        .replace(NET, both).replace(OTHER, other))
    path.write_text(HEAD + "\n".join([*nets, *body]) + "\n)\n")
    path.with_suffix(".kicad_pro").write_text("{}")
    return path
