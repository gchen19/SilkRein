"""SR-2375: vet a wire run where the serializer will WRITE it, not where it lies.

``serialize`` snaps every free wire corner to the 1.27 mm grid after
``center_on_page`` has shifted the sheet by a whole number of grid steps. A
corner exactly half a step off the grid therefore lands on one side or the other
depending on the parity of that shift — which nothing upstream of serialize can
know. The hygiene passes in :mod:`.wire_cleanup` used to vet such a run only
where it lay, so a channel clear at y = 125.095 could ship at 125.73 on a
foreign pin row (tps59124, TRIP1 shorted into V5FILT).
"""
from __future__ import annotations

import functools
import math
from itertools import product

from ..serialize_grid import _GRID_MM

_XY = tuple[float, float]


def _ship_variants(points: list[_XY]) -> list[list[_XY]]:
    """SR-2375: ``points`` plus every polyline the serializer may WRITE for it.

    ``serialize`` snaps free corners to the 1.27 mm grid (pin-tip ends stay
    exact) AFTER ``center_on_page`` shifts the sheet by whole grid steps, so an
    exact half-grid coordinate rounds half-to-even either way depending on that
    shift, which no pass before serialize knows. tps59124 under ``pin_anchor``:
    the uncross pass took V5FILT's channel y = (123.19 + 127.0) / 2 = 125.095,
    clear of R1; it shipped at 125.73, R1's pin row (through R1.1's tip, along
    its TRIP1 stub) and KiCad merged TRIP1 into V5FILT. On-grid: ``[points]``."""
    def options(v: float) -> tuple[float, ...]:
        k = v / _GRID_MM
        if abs(k - round(k)) < 1e-6:
            return (v,)
        if abs(abs(k - int(k)) - 0.5) < 1e-6:          # exact half step: either way
            lo = math.floor(k)
            return (round(lo * _GRID_MM, 3), round((lo + 1) * _GRID_MM, 3))
        return (round(round(k) * _GRID_MM, 3),)

    # One choice per distinct (axis, value): corners that share a coordinate
    # snap together (one shift per axis), so a channel stays orthogonal.
    inner = points[1:-1]
    keys = sorted({(ax, round(p[ax], 6)) for p in inner for ax in (0, 1)
                   if options(p[ax]) != (p[ax],)})
    if not keys:
        return [points]
    out = [points]
    for pick in list(product(*(options(v) for _ax, v in keys)))[:16]:
        m = dict(zip(keys, pick, strict=True))
        snapped = [tuple(m.get((ax, round(p[ax], 6)), p[ax]) for ax in (0, 1)) for p in inner]
        out.append([points[0], *snapped, points[-1]])
    return out


def _vets_ship_variants(check):
    """SR-2375: ``check(points, ...)`` holds only if it holds on every ship variant."""
    @functools.wraps(check)
    def vetted(points, *args, **kw):
        return all(check(p, *args, **kw) for p in _ship_variants(points))
    return vetted



def _is_half_step(v: float) -> bool:
    k = v / _GRID_MM
    return abs(abs(k - math.floor(k)) - 0.5) < 1e-6


def _with_half_grid_twins(candidates):
    """SR-2420: ``candidates``, each followed by its on-grid TWINS when one of its
    corners sits exactly half a grid step off — the two polylines serialize may
    write for it, each offered as a candidate in its own right.

    :func:`_vets_ship_variants` refuses such a candidate when EITHER rounding
    ships dirty (SR-2375), but the fans offered no on-grid copy of the clean
    rounding, so the pass fell through to a worse shape. to_gate_unit_pin_1861:
    ``reroute_dirty_hops`` used to take OUTA's channel at y = 92.075; vetoed (the
    91.44 rounding rides U1A's body edge), it took the 15 mm escape at 71.36
    instead, the uncross pass then pushed INPA into J1's pin-stub band, and the
    sheet shipped a LETHAL rake of J1.1 that ``strict_wire_on_pin`` refuses. The
    92.71 twin is clean, sits where the vetoed candidate sat in the fan, and —
    every corner on-grid — has one ship variant, itself, so the vetting holds.
    A candidate with no half-step corner gets no twins: a deterministic snap
    is already what the vetting tested."""
    seen: set = set()
    for cand in candidates:
        key = tuple(cand)
        if key in seen:
            continue
        seen.add(key)
        yield cand
        if not any(_is_half_step(c) for p in cand[1:-1] for c in p):
            continue
        for twin in _ship_variants(cand)[1:]:
            tk = tuple(twin)
            if tk not in seen:
                seen.add(tk)
                yield twin


def _twinned(gen):
    """SR-2420: decorate a candidate generator with :func:`_with_half_grid_twins`.

    Only ``reroute_dirty_hops`` takes the twins. The uncross pass's
    ``_crossing_candidates`` shares ``_escape_candidates``; twinned there, it put
    three channels across foreign wires on tps56a37 under ``decap_anchor`` (3
    ``inter_net_wire_crossing``), and the registry pick of tps56a37 and
    i2c_pullup_pair fell to ``{}``."""
    @functools.wraps(gen)
    def twinned(*args, **kw):
        yield from _with_half_grid_twins(gen(*args, **kw))
    return twinned
