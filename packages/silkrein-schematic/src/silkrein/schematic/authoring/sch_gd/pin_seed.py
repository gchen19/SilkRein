"""#405 — authored schematic pins inside the pipeline (the seeding layer).

``sch/sch_pins.py`` is the contract (and its module docstring the design);
this is the part that makes the layout plan AROUND a pin instead of only
putting the part back at the end. A part with ``sch_at_mm`` is a position pin.

* **Seed** — every pinned part starts at its pin, on every sheet. A
  multi-block sheet's band seeds are moved, as one, into the pins' frame (the
  mean of ``pin - band seed`` over the pinned parts), so the blocks start next
  to their pinned members rather than at the band seeder's origin.
* **Solve** — the pinned parts are ONE rigid body: the first pinned ref (by
  name) is the leader, every other pin rides on it at its authored offset,
  through ``solve_layout(rigid=...)`` (SR-1556, the ``draw`` ``place``
  machinery). Not ``PlaceNode.fixed``: a fixed follower discards its spring
  reaction and the sheet drifts (SR-720, SR-1556).
* **Pack** — block packing shifts each block by its own amount, so it is
  skipped when the pins sit in more than one block.
* **Re-assert** — after the page centring and the grid snap, every pin is put
  back at the leader's final position plus its authored offset, and the
  SR-951 overlap repair runs with the pins authoritative.
* **Posed** — Layer-2 counts the pins as posed (``_user_posed``) for the movers
  that already leave a ``draw`` pose alone.

Everything here is a no-op on a sheet with no ``sch_at_mm``: the functions
return their input (or an empty rule list) before reading anything else.
"""
from __future__ import annotations

from dataclasses import replace

_GRID = 1.27


def position_pins(parts: dict, *, exclude=()) -> dict[str, tuple[float, float]]:
    """``{ref: (x, y)}`` — the parts pinned by ``sch_at_mm``."""
    out = {}
    for ref in sorted(parts):
        at = getattr(parts[ref], "sch_at_mm", None)
        if at is not None and ref not in exclude:
            out[ref] = (float(at[0]), float(at[1]))
    return out


def rotation_pinned(parts: dict) -> frozenset[str]:
    """The refs whose rotation ``sch_rotation_deg`` fixes."""
    return frozenset(r for r, p in parts.items() if getattr(p, "sch_rotation_keyed", False))


def seed(seeds: dict, parts: dict) -> dict:
    """The solve's seeds with the pins in (module docstring). ``seeds`` itself
    when nothing is pinned."""
    pins = position_pins(parts)
    if not pins:
        return seeds
    have = [r for r in pins if r in seeds]
    if have:
        dx = sum(pins[r][0] - seeds[r][0] for r in have) / len(have)
        dy = sum(pins[r][1] - seeds[r][1] for r in have) / len(have)
    else:
        dx = dy = 0.0
    out = {r: (xy[0] + dx, xy[1] + dy) for r, xy in seeds.items()}
    out.update({r: xy for r, xy in pins.items() if r in seeds})
    return out


def rigid_rules(parts: dict, *, exclude=()) -> list[tuple]:
    """``solve_layout(rigid=...)`` rules holding every position pin at its
    authored offset from the leader (the first pinned ref). ``[]`` with fewer
    than two pins: one pin is the frame, and the frame is free."""
    pins = position_pins(parts, exclude=exclude)
    if len(pins) < 2:
        return []
    lead = next(iter(pins))
    lx, ly = pins[lead]
    return [(r, lead, (x - lx, y - ly)) for r, (x, y) in pins.items() if r != lead]


def spans_blocks(parts: dict, plan) -> bool:
    """Do the pins sit in more than one of ``plan``'s blocks?"""
    pins = position_pins(parts)
    if not pins or plan is None:
        return False
    seen = {blk.id for blk in plan.blocks for r in blk.member_refs if r in pins}
    return len(seen) > 1


def _snap(v: float) -> float:
    return round(v / _GRID) * _GRID


def restore_rotations(parts: dict, *, exclude=()) -> None:
    """Turn every rotation-pinned part back to its ``sch_rotation_deg``: the pair motifs
    and the connector compaction, which run before :func:`reassert`, pose a part at the
    rotation their drawing wants (#965)."""
    for r in rotation_pinned(parts) - set(exclude):
        want = float(parts[r].sch_rotation_deg)
        if float(parts[r].rotation_deg) % 360.0 != want % 360.0:
            parts[r] = replace(parts[r], rotation_deg=want)


def reassert(parts: dict, *, exclude=()) -> set[str]:
    """Put every position pin at the leader's (snapped) position plus its
    authored offset. Returns the pinned refs."""
    pins = position_pins(parts, exclude=exclude)
    if not pins:
        return set()
    lead = next(iter(pins))
    lx, ly = _snap(parts[lead].at_mm[0]), _snap(parts[lead].at_mm[1])
    px, py = pins[lead]
    for r, (x, y) in pins.items():
        parts[r] = replace(parts[r], at_mm=(round(lx + x - px, 4), round(ly + y - py, 4)))
    return set(pins)
