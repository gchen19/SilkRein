"""SR-3663: step a part the user did not move off a hand-moved part's pin of another net.

A hand move can set a part's pin exactly on another part's pin of a different net:
on ams1117, U1 moved 10.16 mm left and 5.08 mm down lands its GND pin on C1's VIN
pin, and the user's own file already netlists the two into one net. Every part of a
lock rebuild is pinned — the hand-moved one where the user put it, the rest at
their locked spots — so ``gd_bridge._gd_apply_lock_pins`` reproduces the stack, and
no wire can part two coincident pins: GND and VIN one net, refused under
``strict_net_merge`` (4 of the 8 SR-3663 census merges).

The part the user did NOT move is pinned only so a placer retune does not drift a
settled layout; the hand move is the one edit the lock exists to keep. So
:func:`nudge_off_foreign_stacks` moves the other part, rigidly and on the 2.54 mm
grid, to the nearest spot where its body meets no other body, no other part's pin
lies in it or within a pitch of its pins, and no wire it does not own runs through
it or within a pitch of its pins — dragging its wires, labels and power glyphs with
it (``_remap_part_rigid``). ``gd_bridge`` then squares and repairs its wires with the
re-posed parts'. A part with no such spot within :data:`_RINGS` pitches stays, and
the net-merge check still refuses the build.
"""

from __future__ import annotations

from contextlib import suppress
from itertools import pairwise

from .lock_wire_square import _EPS, _GRID, _UNRESOLVED, _seg_dist

_PITCH = 2.54
_RINGS = 6
_NEAR = 0.4                 # the drag's own "anchored on this tip" tolerance


def _tips(part, catalog) -> dict:
    from .lock_pin_stitch import _safe_tips

    return {pad: (xy[0], xy[1]) for pad, xy in _safe_tips(part, catalog).items()}


def _near(a, b, tol=_NEAR) -> bool:
    return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol


def _victims(res, moved, pad_net) -> list[str]:
    """The parts outside ``moved`` with a pin on a ``moved`` part's pin of another
    spec net."""
    tips = {ref: _tips(part, res.catalog) for ref, part in res.parts.items()}
    out = set()
    for ref in moved:
        for pad, xy in tips.get(ref, {}).items():
            net = pad_net.get((ref, pad))
            if net is None:
                continue
            out.update(other for other, pads in tips.items() if other not in moved
                       for opad, oxy in pads.items()
                       if _near(xy, oxy) and pad_net.get((other, opad)) not in (None, net))
    return sorted(out)


def _offsets():
    ring = range(-_RINGS, _RINGS + 1)
    steps = [(i, j) for i in ring for j in ring if (i, j) != (0, 0)]
    steps.sort(key=lambda s: (abs(s[0]) + abs(s[1]), max(abs(s[0]), abs(s[1])), s))
    return [(i * _PITCH, j * _PITCH) for i, j in steps]


def _inside(p, box) -> bool:
    return box[0] - _EPS <= p[0] <= box[2] + _EPS and box[1] - _EPS <= p[1] <= box[3] + _EPS


def _crosses(a, b, box) -> bool:
    """True when the segment ``a``-``b`` (orthogonal or not) enters ``box``."""
    steps = max(2, int(max(abs(b[0] - a[0]), abs(b[1] - a[1])) / 0.25) + 1)
    return any(_inside((a[0] + (b[0] - a[0]) * k / steps, a[1] + (b[1] - a[1]) * k / steps),
                       box) for k in range(steps + 1))


def _fits(box, tips, others, other_tips, wires) -> bool:
    x0, y0, x1, y1 = box
    for ox0, oy0, ox1, oy1 in others:
        if x0 < ox1 - _EPS and x1 > ox0 + _EPS and y0 < oy1 - _EPS and y1 > oy0 + _EPS:
            return False
    for k in other_tips:
        if _inside(k, box) or any(max(abs(k[0] - t[0]), abs(k[1] - t[1])) < _GRID - _EPS
                                  for t in tips):
            return False
    for a, b in wires:
        if _crosses(a, b, box) or any(_seg_dist(t, a, b) < _GRID - _EPS for t in tips):
            return False
    return True


def _extent(part, catalog):
    """The body box grown to every pin tip — the pin stubs are the part too: a
    pin landing on another part's stub is as stacked as one landing on its body."""
    from ..sch_gd._util import _lib_id
    from .geometry import body_world_bbox

    x0, y0, x1, y1 = body_world_bbox(part, _lib_id(part), catalog)
    for x, y in _tips(part, catalog).values():
        x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
    return x0, y0, x1, y1


def _spot(res, ref, catalog, pads, spec):
    """The nearest grid offset at which ``ref`` fits (see the module docstring)."""
    part = res.parts[ref]
    try:
        box = _extent(part, catalog)
    except _UNRESOLVED:
        return None
    mine = _tips(part, catalog)
    others, other_tips = [], []
    for r, p in res.parts.items():
        if r == ref:
            continue
        with suppress(*_UNRESOLVED):
            others.append(_extent(p, catalog))
        other_tips.extend(_tips(p, catalog).values())

    # A wire of a pin's net with an end on that pin is dragged with it (the drag's
    # own per-pad test); every other wire stays and must clear the new spot.
    def dragged(w) -> bool:
        return any((_near(w.a, t) or _near(w.b, t))
                   and (w.net == pads.get(pad) or w.net not in spec)
                   for pad, t in mine.items())

    wires = [(w.a, w.b) for w in res.geometry.wires if not dragged(w)]
    # A power glyph's stub is copper too (lm2662: C3 stepped onto C2's VOUT stub).
    for ps in getattr(res.geometry, "power_symbols", ()):
        if any(_near(ps.at, t) and ps.net == pads.get(pad) for pad, t in mine.items()):
            continue                          # it rides on one of ref's pins
        for line in (ps.stub or [], ps.flag_stub or []):
            wires.extend(pairwise(line))
        other_tips.extend(xy for xy in (ps.at, ps.sym_at, ps.flag_at) if xy is not None)
    for dx, dy in _offsets():
        moved_box = (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)
        tips = [(x + dx, y + dy) for x, y in mine.values()]
        if _fits(moved_box, tips, others, other_tips, wires):
            return dx, dy
    return None


def nudge_off_foreign_stacks(res, circuit, moved) -> tuple[list[str], list]:
    """Step each part outside ``moved`` whose pin a ``moved`` part's pin of another
    net landed on to the nearest clear grid spot (see the module docstring).

    Returns ``(nudged refs, stacked)``: ``stacked`` is
    :func:`lock_pin_stitch.stacked_pins` for the nudged parts, read before each
    step — a hand move that lands a part squarely on another stacks a pin of the
    SAME net too (lm2662: C2 on C3, GND on GND), and the step carries that net's
    wires away from the pin that stays, so ``stitch_stacked_pins`` must wire it
    back."""
    moved = set(moved or ())
    if not moved:
        return [], []
    from ..sch_gd.glue import _remap_part_rigid
    from .lock_pin_stitch import stacked_pins

    pad_net = {(str(r), str(p)): n.name for n in circuit.nets for r, p in n.nodes}
    spec = {n.name for n in circuit.nets}
    nudged, stacked = [], []
    for ref in _victims(res, moved, pad_net):
        pads = {p: n for (r, p), n in pad_net.items() if r == ref}
        step = _spot(res, ref, res.catalog, pads, spec)
        if step is None:
            continue
        part = res.parts[ref]
        before = stacked_pins(res, circuit, [ref])
        try:
            _remap_part_rigid(res.geometry, res.parts, ref,
                              (round(part.at_mm[0] + step[0], 4),
                               round(part.at_mm[1] + step[1], 4)),
                              part.rotation_deg, res.catalog, own_nets=set(pads.values()),
                              pad_nets=pads, spec_net_names=spec)
        except Exception:                 # never fail a build on a nudge
            continue
        nudged.append(ref)
        stacked.extend(before)
    return nudged, stacked
