"""#839 — a sheet whose every part is pinned has nothing left to place.

``sch_at_mm`` is a pin (``sch/sch_pins.py``). The placer, the Layer-2 templates and
the cap spread leave a pinned part alone; three late movers do not, because each was
written for parts the placer had put somewhere:

* ``lane_arbiter`` re-places every group of a multi-group IC;
* ``pin_pose`` hangs two-pin parts on an IC's pins (what ``side_comb``, ``pin_pose``
  and ``cap_bridge`` search for);
* ``open_lanes`` shifts a two-pin part off a wire's way.

The selector, the rescue and the ship guard all score the pipeline's own sheet, with
those parts moved. The bridge then puts each back on its pin and drags its wires along,
after the last score has been taken. So the search preferred a sheet nobody receives:
the lmr33630 fixture was picked with 0 LETHAL and shipped with 15.

With every part pinned these options have no room to work in, so :func:`hold` builds
such a sheet without them, whoever asked, and ``open_lanes.search`` does not look for
them. Every candidate then stands where it ships. A spec with even one part without
``sch_at_mm`` gets the very options it came with.
"""
from __future__ import annotations

from dataclasses import replace

_LANES = "lane_arbiter"


def all_pinned(spec) -> bool:
    """Does every part of the spec dict (every unit, for a part listed per unit) carry
    ``sch_at_mm``?"""
    parts = spec.get("parts") if isinstance(spec, dict) else None
    return bool(parts) and all(
        isinstance(p, dict) and p.get("sch_at_mm") is not None for p in parts)


def _declares_lanes(spec) -> bool:
    """A cluster that declares the arbiter's motif: the steer refuses a build without
    it, so the declaration keeps deciding."""
    return any(isinstance(c, dict) and c.get("motif") == _LANES
               for c in spec.get("clusters") or ())


def hold(spec, opts):
    """``opts`` (a ``_RunOptions``) without the options that move a placed part, when
    every part of ``spec`` is pinned; ``opts`` itself otherwise. An ``open_lanes``
    value becomes "searched, nothing kept", which moves nothing."""
    if not all_pinned(spec):
        return opts
    from .open_lanes import NONE_KEPT
    return replace(
        opts, pin_pose=None,
        lane_arbiter=opts.lane_arbiter and _declares_lanes(spec),
        open_lanes=None if opts.open_lanes is None else NONE_KEPT)
