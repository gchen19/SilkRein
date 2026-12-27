"""#839, #965 — the search does not move a pinned part, and scores the sheet that ships.

``sch_at_mm`` is a pin (``sch/sch_pins.py``). The placer, the Layer-2 templates and the
cap spread leave a pinned part alone; the later movers did not, because each was
written for parts the placer had put somewhere. The worst three:

* ``lane_arbiter`` re-places every group of a multi-group IC;
* ``pin_pose`` hangs two-pin parts on an IC's pins (what ``side_comb``, ``pin_pose``
  and ``cap_bridge`` search for);
* ``open_lanes`` shifts a two-pin part off a wire's way.

The selector, the rescue and the ship guard all score the pipeline's own sheet, with
those parts moved. The bridge then put each back on its pin and dragged its wires along,
after the last score had been taken. So the search preferred a sheet nobody receives:
the lmr33630 fixture was picked with 0 LETHAL and shipped with 15.

Three things hold now:

1. **Every mover asks** :func:`held`. The three above and ``stat_fanout``, the comb
   planner's pull-up lift, the declash nudge, the pierced-host nudge, the divider
   restack and the motif cluster shift work on the parts the author did not pin. The
   generated poses are filtered where they enter the build (:func:`without_held`), so
   a recorded combo and a caller's ``sch_gd_levers`` are held to it as well as the
   search.
2. **The pipeline puts a pinned part back itself** (:func:`settle`), after the last
   mover and before the terminal gates and every score. Nothing in (1) needs it. It is
   for what is left: an author's ``draw`` chain through a pinned part, or a mover
   added later that does not ask. Such a sheet is scored as it ships.
3. **With every part pinned** the three options have no room to work in, so
   :func:`hold` builds such a sheet without them and ``open_lanes.search`` does not
   look for them.

A spec with no ``sch_*`` key gets the very options, parts and geometry it came with.
"""
from __future__ import annotations

from dataclasses import replace

_LANES = "lane_arbiter"


def held(parts) -> frozenset:
    """The refs of ``parts`` (``{ref: part}``) the author pinned, by position
    (``sch_at_mm``) or by rotation (``sch_rotation_deg``)."""
    return frozenset(r for r, p in parts.items()
                     if getattr(p, "sch_at_mm", None) is not None
                     or getattr(p, "sch_rotation_keyed", False))


def without_held(entries: list, spec: dict) -> list:
    """``entries`` (``draw`` chains the pipeline wrote, ``pin_pose.entries``) less every
    one that would pose a part ``spec`` pins. A chain is dropped whole: its later parts
    are measured from the earlier ones."""
    pinned = {p.get("ref") for p in spec.get("parts") or () if isinstance(p, dict)
              and (p.get("sch_at_mm") is not None or p.get("sch_rotation_deg") is not None)}
    if not pinned:
        return entries
    return [e for e in entries
            if not any(pinned.intersection(v for v in step.values() if isinstance(v, str))
                       for step in e.get("chain") or ())]


def settle(geometry, parts: dict, catalog, circuit, *, pin_tips=None, ref_bboxes=None,
           diag=None) -> None:
    """Put every pinned part that is off its pin back on it, in place, the way the bridge
    would after the last score (``gd_bridge``: the drag, then its wire repairs). Nothing
    is touched when they all stand on their pins, in the pins' own frame. A free part
    whose pin lies under a pinned one's steps off it; a pinned part never does."""
    from types import SimpleNamespace

    from ..sch import sch_pins

    pins = {r: sch_pins.Pin(
        r, None if parts[r].sch_at_mm is None else tuple(map(float, parts[r].sch_at_mm)),
        float(parts[r].sch_rotation_deg) % 360.0 if parts[r].sch_rotation_keyed else None)
        for r in sorted(held(parts))}
    if not pins:
        return
    res = SimpleNamespace(geometry=geometry, parts=parts, catalog=catalog)
    now, _frame, drift = sch_pins.enforce(res, circuit, pins, {}, None)
    off = {r: d for r, d in drift.items() if d["mm"] or d["turned"]}
    if not off:
        return
    from ..sch import gd_bridge as bridge
    ends, on_wire = bridge.wire_ends(res), bridge.labels_on_copper(res)
    stacked = bridge.stacked_pins(res, circuit, now)
    moved = bridge._gd_apply_lock_pins(res, circuit, now)
    stepped, restacked = bridge.nudge_off_foreign_stacks(res, circuit, sorted(pins))
    bridge._square_and_repair(res, circuit, [*moved, *stepped], ends, on_wire,
                              [*stacked, *restacked])
    _measure_again([*moved, *stepped], parts, catalog, pin_tips, ref_bboxes)
    geometry.pins_settled = off
    for r in moved if diag is not None else ():
        diag.record(component="placement", subject=r, decision="settled", rule="sch_pin",
                    rationale=f"a pass left it {off[r]['mm']:g} mm off its pin"
                              + (", turned" if off[r]["turned"] else "")
                              + "; back on the pin before the sheet is scored")


def _measure_again(refs, parts, catalog, pin_tips, ref_bboxes) -> None:
    """The boxes and pin tips of ``refs`` at their settled poses, for the stages after."""
    from ..sch.geometry import body_world_bbox, pin_world_position
    from ._util import _lib_id
    moved = set(refs)
    for r in moved & set(ref_bboxes or ()):
        ref_bboxes[r] = body_world_bbox(parts[r], _lib_id(parts[r]), catalog)
    for r, pad in [k for k in pin_tips or () if k[0] in moved]:
        pin_tips[r, pad] = pin_world_position(parts[r], pad, catalog)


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
