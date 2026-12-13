"""SR-2522 — a straight wire whose flag has no clear place is drawn as a label pair.

``one_global_label`` gives a net drawn entirely as wire one NEW global label, at the
first place that costs nothing, else the cheapest. Inside a parallel bus there is no
place that costs nothing, whatever the candidates (SR-2244 offered every grid point of the
run): a flag standing off its run is its text plus the 5 mm arrow long and lies across
the neighbouring wires, and a flag along the run points back down its own wire (SR-2177).
The pins at either end are rows at the same pitch, so the tips are no better. The
cheapest place then ships — a staircase of flags across the bus, which round 6's judges
named and four of its arms gave up straight buses to avoid.

What those arms drew by hand instead is the lever, and it is what the wire drawer itself
emits for the bus nets it does not wire: per-pin labels. A straight wire between two pin
tips says nothing its two ends do not say, so the wire comes out and each tip takes a
label reading away from its pin — the global flag on one, a plain label on the other.
KiCad joins the two by name, exactly as it joins every promoted net's other labels to
its flag, and the caller's netlist guard holds the sheet to that.

Narrow by construction — the pair is offered only when ALL of these hold:

* the net is getting a NEW flag, its cheapest place raises the lex, and at that place
  the flag lies ACROSS another net's wire (``wire_across_flag``) — the caller checks;
* it has exactly two pin tips and its wires are one straight axis-aligned run from one
  tip to the other, at least :data:`MIN_RUN_MM` long, each tip's pin pointing down the
  run at the other.

and taken only when it is FREE — the summed lex does not rise. Both ways round are
scored (flag at either tip), the first free one winning.

Free, not merely cheaper than the flag (SR-2249 found the same of a new flag). Measured
on the round-6 rp2040_min E_opus sheet with "strictly cheaper than the cheapest place":
five GPIO wires became pairs at +2 SOFT each where their flags cost +3 or +4, and the
flags of the eight wires left then had less room — the pass ended (2, 26, 133, 145)
against (2, 18, 148, 201) without the lever, 8 HARDs worse. A pair that costs is a
trade this greedy pass cannot see the end of; one that is free leaves the sheet no
worse at its step by construction.

:data:`BUS_LABEL_PAIR` ``False`` reproduces the pass without this module byte for byte.

SR-2849 — any shape. The straight run left out every net with a corner, a tee or a third
pin, and their flags stayed across their neighbours' wires (SR-2522's remaining-work
list). :func:`tip_label_variants` is the same redraw for those: all the net's wires
out, a label on EVERY pin tip reading the way its pin points, the flag on one of them
(each tip is tried). Same trigger, same free-only rule, and no two tips closer than
:data:`MIN_RUN_MM`. Measured on main 4db96042 (120 builds: 103 references + 17 arm-E
specs): three sheets move, none gains anything in either lens — r7 daq_node E_sonnet
GPIO18 + GPIO27 (flags across wires 8 -> 6), r7 daq_node E_fable GPIO18 (11 -> 9),
bq25622_charger SCL. It does NOT reach the sheet the issue was filed on:
solar_charger_full's J8 feeders are a nested staircase where a label on each tip costs
too (``Net-(J8-Pad5)`` +4 SOFT, ``Net-(J8-Pad7)`` +8 HARD), so those keep what main
draws. :data:`TIP_LABELS_ANY_SHAPE` ``False`` is the pass as SR-2522 left it.
"""
from __future__ import annotations

import re

from .emit import emit_global_label, emit_label
from .uuids import deterministic_uuid

#: The lever. OFF = the flag ships at its cheapest place on the wire, as before SR-2522.
BUS_LABEL_PAIR = True
#: A run shorter than this stays a wire whatever its flag costs: two labels 10 mm apart
#: say less than the wire between them did. Four grid pitches.
MIN_RUN_MM = 10.16

#: SR-2849 lever. The same redraw for a net that is NOT one straight run — a corner, a
#: tee, a third pin (:func:`tip_label_variants`). OFF = only the straight run of SR-2522.
TIP_LABELS_ANY_SHAPE = True

_EPS = 0.01
_JUNCTION_BLOCK = re.compile(
    r"\t\(junction\n\t\t\(at ([-\d.]+) ([-\d.]+)\)\n(?:\t\t[^\n]*\n)*?\t\)\n")
_WIRE_BLOCK = re.compile(
    r"\t\(wire\n\t\t\(pts \(xy ([-\d.]+) ([-\d.]+)\) \(xy ([-\d.]+) ([-\d.]+)\)\)\n"
    r"(?:\t\t[^\n]*\n)*?\t\)\n")
# (rotation, justify) as the emitter writes each text direction (one_global_label's own).
_POSE = {(1, 0): (0, "left"), (0, -1): (90, "left"), (-1, 0): (180, "right"),
         (0, 1): (270, "right")}


def _segments(text: str) -> list[tuple]:
    """``(a, b, match)`` for every wire block of ``text``."""
    return [((float(m.group(1)), float(m.group(2))), (float(m.group(3)), float(m.group(4))), m)
            for m in _WIRE_BLOCK.finditer(text)]


def _same(p, q) -> bool:
    return abs(p[0] - q[0]) < _EPS and abs(p[1] - q[1]) < _EPS


def _axis(a, b) -> int | None:
    """0 for a horizontal segment, 1 for a vertical one, ``None`` otherwise."""
    if abs(a[1] - b[1]) < _EPS and abs(a[0] - b[0]) > _EPS:
        return 0
    if abs(a[0] - b[0]) < _EPS and abs(a[1] - b[1]) > _EPS:
        return 1
    return None


def _spans_end_to_end(own: list, a, b, axis: int) -> bool:
    """``own`` lies on the line ``a``-``b`` and covers it end to end, nothing beyond."""
    lo, hi = sorted((a[axis], b[axis]))
    covered = []
    for p, q in own:
        if _axis(p, q) != axis or abs(p[1 - axis] - a[1 - axis]) > _EPS:
            return False
        covered.append(tuple(sorted((p[axis], q[axis]))))
    at = lo
    for s, e in sorted(covered):
        if abs(s - at) > _EPS:
            return False
        at = e
    return abs(at - hi) <= _EPS


def straight_run(own: list, tips: list) -> tuple | None:
    """``(a, b)`` — the two tips — when ``own`` (the net's wires) is one straight
    axis-aligned run from one pin tip to the other and each pin points down it; else
    ``None``. ``tips`` are ``(x, y, ox, oy)``. Shorter than :data:`MIN_RUN_MM`: ``None``."""
    if len(tips) != 2 or not own:
        return None
    a, b = (tips[0][0], tips[0][1]), (tips[1][0], tips[1][1])
    axis = _axis(a, b)
    if (axis is None or abs(a[axis] - b[axis]) < MIN_RUN_MM - _EPS
            or not _spans_end_to_end(own, a, b, axis)):
        return None
    for tip, other in ((tips[0], b), (tips[1], a)):
        if (other[0] - tip[0]) * tip[2] + (other[1] - tip[1]) * tip[3] <= _EPS:
            return None
    return a, b


def _without(text: str, own: list, dots: bool = False) -> str | None:
    """``text`` with the wires ``own`` taken out — and, with ``dots``, the junction dots
    that stood on them and on no wire that stays. ``None`` when ``own`` is not exactly
    wire blocks of ``text``."""
    def is_own(p, q):
        return any((_same(p, o[0]) and _same(q, o[1])) or (_same(p, o[1]) and _same(q, o[0]))
                   for o in own)
    segs = _segments(text)
    cut = [m for p, q, m in segs if is_own(p, q)]
    if len(cut) != len(own):
        return None
    if dots:
        stay = [(p, q) for p, q, _ in segs if not is_own(p, q)]
        for m in _JUNCTION_BLOCK.finditer(text):
            d = (float(m.group(1)), float(m.group(2)))
            if (any(_on(d, p, q) for p, q in own) and not any(_on(d, p, q) for p, q in stay)):
                cut.append(m)
    for m in sorted(cut, key=lambda m: m.start(), reverse=True):
        text = text[:m.start()] + text[m.end():]
    return text


def _on(p, a, b) -> bool:
    """``p`` lies on the axis-aligned segment ``a``-``b``, ends included."""
    return (min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
            and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS
            and (abs(a[0] - b[0]) < _EPS or abs(a[1] - b[1]) < _EPS))


def _unit(tip, other) -> tuple[int, int]:
    dx, dy = other[0] - tip[0], other[1] - tip[1]
    return ((1 if dx > 0 else -1), 0) if abs(dx) >= abs(dy) else (0, (1 if dy > 0 else -1))


def pair_variants(text: str, name: str, shape: str, own: list, tips: list,
                  insert_at) -> list[str]:
    """``text`` with the net's straight run taken out and a label on each pin tip — the
    global flag on one, a plain label on the other — both ways round; ``[]`` when the
    net is not such a run (:func:`straight_run`). ``own`` is the net's wires in
    ``text``, ``insert_at(text)`` where a new label block goes."""
    run = straight_run(own, tips)
    if run is None:
        return []
    bare = _without(text, own)
    if bare is None:
        return []
    at = insert_at(bare)
    out = []
    for i, (flag, plain) in enumerate(((run[0], run[1]), (run[1], run[0]))):
        frot, fjust = _POSE[_unit(flag, plain)]
        prot, pjust = _POSE[_unit(plain, flag)]
        blocks = (
            emit_global_label(name, flag, deterministic_uuid(f"bus_pair/{name}/{i}/global"),
                              shape=shape, rotation_deg=frot, justify=fjust) + "\n"
            + emit_label(name, plain, deterministic_uuid(f"bus_pair/{name}/{i}/label"),
                         justify=pjust, rotation_deg=prot) + "\n")
        out.append(bare[:at] + blocks + bare[at:])
    return out


def _outward(tip) -> tuple[int, int]:
    return ((1 if tip[2] > 0 else -1), 0) if abs(tip[2]) >= abs(tip[3]) else (
        0, (1 if tip[3] > 0 else -1))


def tip_label_variants(text: str, name: str, shape: str, own: list, tips: list,
                       insert_at) -> list[str]:
    """SR-2849: :func:`pair_variants` for a net of any shape. ``text`` with ALL the net's
    wires (and the junction dots only they carried) taken out and a label on every pin
    tip reading the way its pin points — the global flag on one tip, plain labels on
    the rest — one variant per tip that could carry the flag, in ``tips`` order.

    ``[]`` unless :data:`TIP_LABELS_ANY_SHAPE`, every tip stands on one of the net's
    axis-aligned wires (a pin the wires do not reach would be cut off the net), and no
    two tips are closer than :data:`MIN_RUN_MM` (Manhattan) — labels a few millimetres
    apart say less than the wire between them did."""
    if not TIP_LABELS_ANY_SHAPE or len(tips) < 2 or not own:
        return []
    if any(_axis(a, b) is None for a, b in own):
        return []
    pts = [(t[0], t[1]) for t in tips]
    if not all(any(_on(p, a, b) for a, b in own) for p in pts):
        return []
    if any(abs(p[0] - q[0]) + abs(p[1] - q[1]) < MIN_RUN_MM - _EPS
           for i, p in enumerate(pts) for q in pts[i + 1:]):
        return []
    bare = _without(text, own, dots=True)
    if bare is None:
        return []
    at = insert_at(bare)
    out = []
    for i in range(len(tips)):
        blocks = ""
        for j, tip in enumerate(tips):
            rot, just = _POSE[_outward(tip)]
            if j == i:
                blocks += emit_global_label(
                    name, pts[j], deterministic_uuid(f"tip_labels/{name}/{i}/global"),
                    shape=shape, rotation_deg=rot, justify=just) + "\n"
            else:
                blocks += emit_label(
                    name, pts[j], deterministic_uuid(f"tip_labels/{name}/{i}/label/{j}"),
                    justify=just, rotation_deg=rot) + "\n"
        out.append(bare[:at] + blocks + bare[at:])
    return out
