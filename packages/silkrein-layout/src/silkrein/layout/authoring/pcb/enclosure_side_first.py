"""Decide an enclosure flip's side before the board is packed (SR-3519, option A).

The enclosure head-room flip is decided by the last guard, from the final XY
(``placer_global._resolve_enclosure_heights``), and ``settle_on_back`` turns
the part in place: its envelope stays, its pads are mirrored inside it — pins
1 and 4 of a SOIC-8 change places, 3.81 mm apart. Everything the cascade
chose for that part was chosen for the front-side part. A companion seated
2.0 mm from one of those pins ended 5.8 mm from it, with a
``relative_anchor_violation`` on a board that was clean before the flip.

The ruling on SR-3519: **decide the side first.** The height check needs an XY,
which a first pass gives. When that pass flips a part whose pads the flip
moves, the cascade runs again with every part it flipped on the back from the start
(``cfg.backside_relocate_refs``, packed by ``back_side_settle.pack_on_back``),
so the board is the one a spec declaring them on ``B.Cu`` gets: their
companions are seated, legalized and refined against the pads the file has.

:class:`SideFirst` is the loop's state; ``place_board`` asks
:meth:`SideFirst.settled` after each pass.

**A second pass happens only when it has to.** No enclosure, no flip, or a
flip that moves no pad (every chip passive is its own mirror image:
:func:`mirrored_by_flip`) and lands on no back-side part (#634) returns the
first pass untouched — byte-identical.

**Stability.** A re-run packs the board differently, and the enclosure's
height *zones* are XY-dependent, so the second pass can disagree with the
first: the part may no longer sit under the zone that flipped it, or another
part may now sit under one. Two rules make the result stable:

* *a decided side is kept.* A part a pass flipped stays on the back in every
  later pass, whether or not it still needs to be there. Un-flipping it is
  what can oscillate (on the back it packs clear of the zone, on the front it
  packs under it again), and a part on the back that fits the bottom head
  room is a legal board. The set of decided parts only grows.
* *iterate to a fixed point, bounded.* A pass that flips a further mirrored
  part decides it, with whatever else it flipped, and runs again, up to
  :data:`MAX_RERUNS` re-runs. The set grows by at least one part per re-run, so
  the bound is a cost cap, not what makes it terminate. If the last allowed
  pass still flips a mirrored part late, that board is returned as it is — the
  part is turned in place, as before SR-3519 — and
  ``report["enclosure"]["side_first"]["settled"]`` is ``False``.

Both cases are real on the SR-3513 fixture with a 0.9 mm top zone
(``tests/test_enclosure_side_first_3519.py``): a part the re-pack moves clear
of the zone (kept on the back), and a part only the second pass puts under it
(a third pass). Over 178 zone placements no case needed more than two re-runs.

A part the re-run leaves over its side's head room is reported by that pass
under ``unresolved``, as on any board.

Every pass runs the whole cascade, so a warning a stage raises is raised once
per pass.
"""
from __future__ import annotations

from dataclasses import replace

from . import footprint_geom as geom
from .back_side_settle import parts_as_placed

__all__ = ["MAX_RERUNS", "SideFirst", "as_placed", "mirrored_by_flip"]

#: Re-runs after the first pass. One is the common case (a global head-room
#: budget: the flip does not depend on XY); the rest are for height zones.
MAX_RERUNS = 3

_EPS = 1e-6


def mirrored_by_flip(part) -> bool:
    """Does turning front-side ``part`` onto the back in place
    (``back_pose_in_place``) move any of its pads? ``False`` for a part that
    is its own mirror image about the line the flip takes — every chip
    passive — whose companions therefore stay where they belong."""
    front = geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=0.0)
    at, rot = geom.back_pose_in_place(part, at=(0.0, 0.0), rot_deg=0.0)
    back = geom.pad_world_positions(replace(part, layer="B.Cu"), at=at, rot_deg=rot)
    return any(abs(back[n][0] - xy[0]) > _EPS or abs(back[n][1] - xy[1]) > _EPS
               for n, xy in front.items())


def as_placed(placement, by_ref: dict) -> dict:
    """``by_ref`` as ``placement`` holds its parts (``parts_as_placed``) — the
    reading the opt-in ``loop_orient_trial`` / ``cluster_rotation`` searches
    measure each trial board with (SR-3519 part 2). They read the circuit's own
    front-side parts, so on a board whose anchor IC is on the back they scored
    pads the file does not have and chose a different board (tps56a37, U1
    flipped: hot-loop area 5.56 mm² chosen where 1.49 mm² was on offer). The
    same dict when nothing was settled on the back."""
    if not getattr(placement, "back_posed_refs", None):
        return by_ref
    return {p.ref: p for p in parts_as_placed(placement, by_ref.values())}


class SideFirst:
    """The passes of one ``place_board`` call (module docstring).

    ``cfg`` is the config the next pass runs with: the caller's, plus every
    part decided so far in ``backside_relocate_refs``."""

    def __init__(self, cfg, circuit, enclosure):
        self.cfg = cfg
        self.decided: list[list[str]] = []      # per re-run, the parts it was run for
        self._passes = 0
        self._parts = ({p.ref: p for p in circuit.parts} if enclosure is not None else {})

    def _late(self, enclosure_report, placement) -> list[str]:
        """The parts this pass flipped after packing them front-side, when one of
        them cannot stay as it is: a mirrored one, or one now on top of another
        part. Back-side parts may lie under front-side ones (#634), so the place a
        part is turned over in is not always free; for that reason all of them are
        decided together, or the next pass turns the rest over onto the first."""
        hit = {r for v in placement.score.courtyard_overlaps for r in v.refs}
        flipped = sorted(r for r in enclosure_report.get("flipped_to_bottom", ())
                         if r in self._parts)
        return flipped if any(
            r in hit or mirrored_by_flip(self._parts[r]) for r in flipped) else []

    def settled(self, placement) -> bool:
        """Is ``placement`` (the pass that just ran) the board to return?
        ``False`` updates :attr:`cfg` for the next pass."""
        self._passes += 1
        report = placement.report.get("enclosure") if self._parts else None
        if not report:
            return True
        late = self._late(report, placement)
        if not late and not self.decided:
            return True                           # nothing to decide: untouched
        if late and len(self.decided) < MAX_RERUNS:
            self.decided.append(late)
            self.cfg = replace(self.cfg, backside_relocate_refs=frozenset(
                self.cfg.backside_relocate_refs or ()) | frozenset(late))
            return False
        decided = sorted(r for refs in self.decided for r in refs)
        # the parts this call moved to the back for head room, in whichever pass
        report["flipped_to_bottom"] = sorted({*report.get("flipped_to_bottom", ()), *decided})
        report["side_first"] = {
            "passes": self._passes, "decided": decided,
            "per_rerun": self.decided, "settled": not late, "late": late}
        return True
