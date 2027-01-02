"""#1169: what the board placer does when a layout recipe's placement is not legal.

A recipe's parts are frozen where the recipe seats them, so a fault among them (off the
board, on the regulator, on a connector) stays to the end, also on a board with room to
spare. :func:`place_with_recipe` then places the board again:

1. with each regulator and its frozen parts moved as one body to where they fit
   (:mod:`.recipe_group`);
2. the same, with the parts that are seated beside them but not frozen kept clear too;
3. without the recipe's seats of the regulator at fault, when they still do not fit; the
   others keep theirs (#1261, :func:`_drop_at_fault`). The result says so. Not when the
   caller asked for exact anchors (``layout_recipes_hard``).

The first legal board is kept. When none is, it is the one with every recipe that has the
fewest faults, and the verdict on it stands. A board that is legal with its recipes is
placed once and does not change.

The board is placed at most :data:`TRIES_PER_REGULATOR` times for each regulator (each chip
a recipe seats parts round), so ``4 n`` times with ``n`` of them.
"""
from __future__ import annotations

import math
import warnings
from dataclasses import replace
from typing import NamedTuple

from silkrein.core.constraints import Constraints

from .outline_fit import placement_legality
from .placer_types import BoardPlacerConfig

#: The bound on the placements, for each of the ``n`` regulators of a board. Three with every
#: recipe; then at most ``n`` recipes go, two tries each and one when none is left, ``2n - 1``;
#: then those that went before the last are tried again, two tries each, ``2n - 2``: ``4n``.
TRIES_PER_REGULATOR = 4


class Fault(NamedTuple):
    refs: tuple         # the parts it is about
    text: str


class _Tried(NamedTuple):
    placement: object
    said: list          # the warnings it raised
    faults: list[Fault]


def place_with_recipe(place, circuit, constraints, recipe, *, config=None, refine=None,
                      nets=None, clearance=None):
    """``place`` (:func:`~.board_placer.place_board`) with the anchors of ``recipe`` in
    ``constraints``, and what to do when they do not fit (module docstring).

    ``recipe`` are the constraints the build adds to the sidecar's; its entries relative to
    another part are the recipe's. ``nets`` and ``clearance`` are what the board is judged
    by. Returns the placement; its report has ``recipe_dropped`` when it was made without
    the seats of some: ``{"refs", "why", "ics", "kept"}``, the parts that lost their seat,
    the faults, whose recipe it was and which chips kept theirs."""
    seats = _recipe_seats(constraints, recipe)
    if not seats or circuit.placement is not None:      # none, or the block's own placer
        return place(circuit, config=config, refine=refine, constraints=constraints)
    fits = [replace(config or BoardPlacerConfig(), fit_recipe_groups=True, fit_seated_parts=seated)
            for seated in (False, True)]

    def run(without, configs) -> _Tried:
        """The first legal board of ``configs``, else the one with the fewest faults, with the
        recipes of all regulators but those of ``without``."""
        held = constraints if not without else Constraints(
            version=constraints.version, path=constraints.path,
            fixed={r: c for r, c in constraints.fixed.items()
                   if r not in seats or c.relative_to not in without})
        best = None
        for cfg in configs:
            with warnings.catch_warnings(record=True) as said:
                warnings.simplefilter("always")
                got = place(circuit, config=cfg, refine=refine, constraints=held)
            one = _Tried(got, said, _faults(got, circuit, nets, clearance))
            best = one if best is None or len(one.faults) < len(best.faults) else best
            if not best.faults:
                break
        return best

    best = run((), [config, *fits])
    if best.faults and not any(c.lock for c in seats.values()):
        kept, out = _drop_at_fault(run, best, seats, config, fits)
        if kept is not None:
            kept.placement.report["recipe_dropped"] = {
                "refs": sorted(r for r, c in seats.items() if c.relative_to in out),
                "why": "; ".join(f.text for f in best.faults), "ics": sorted(out),
                "kept": sorted({c.relative_to for c in seats.values()} - out)}
            best = kept
    for w in best.said:
        warnings.warn_explicit(w.message, w.category, w.filename, w.lineno)
    return best.placement


def _drop_at_fault(run, tried: _Tried, seats, config, fits) -> tuple[_Tried | None, set]:
    """``(board, regulators)``: a legal board without the recipes of as few regulators as were
    found, or ``None`` when it is not legal without any of them either.

    The one the faults speak of most goes first, until the board is legal. A fault can name
    one that only stands in the way of another, so each that went before the last is then
    tried again with its recipe."""
    left = list(dict.fromkeys(c.relative_to for c in seats.values()))
    out: list[str] = []
    while tried.faults:
        if not left:
            return None, set()
        blame = _blame(tried, seats, left)
        out.append(max(left, key=blame.__getitem__))
        left.remove(out[-1])
        tried = run(set(out), fits if left else [config])
    gone = set(out)
    for ic in out[:-1]:
        again = run(gone - {ic}, fits)
        if not again.faults:
            tried, gone = again, gone - {ic}
    return tried, gone


def _blame(tried: _Tried, seats, ics) -> dict[str, int]:
    """How many faults of a board speak of each regulator of ``ics``: of the chip or a part its
    recipe seats, else of the one whose group is nearest to the part (an output capacitor)."""
    owner = {ic: ic for ic in ics} | {r: c.relative_to for r, c in seats.items()
                                      if c.relative_to in ics}
    at = tried.placement.positions
    placed = [r for r in owner if r in at]
    count = dict.fromkeys(ics, 0)
    for fault in tried.faults:
        whose = {owner[r] for r in fault.refs if r in owner}
        if not whose and placed:
            whose = {owner[min(placed, key=lambda o, r=r: math.dist(at[o], at[r]))]
                     for r in fault.refs if r in at}
        for ic in whose:
            count[ic] += 1
    return count


def dropped_warnings(placement_report: dict) -> list[str]:
    """The word that the placer did without a recipe, for the build's ``warnings``."""
    dropped = placement_report.get("recipe_dropped")
    if not dropped:
        return []
    refs, ics, kept = (", ".join(dropped[k]) for k in ("refs", "ics", "kept"))
    stay = f" The recipe seats round {kept} are kept." if kept else ""
    return [(f"LAYOUT RECIPE DROPPED: {refs} are placed without the seats the recipe of {ics} "
             f"gives them. With them the board is not legal ({dropped['why']}); without them those "
             f"are gone.{stay}")]


def _recipe_seats(constraints, recipe) -> dict:
    """The entries of ``constraints`` that a recipe made: the sidecar's stay."""
    if constraints is None or recipe is None:
        return {}
    return {r: c for r, c in constraints.fixed.items()
            if c.relative_to is not None and recipe.fixed.get(r) is c}


def _faults(placement, circuit, nets, clearance) -> list[Fault]:
    """What is wrong with the board; empty for one to keep. A part can be off a requested
    outline only: a derived one is fitted round the parts when it is drawn, after the last
    pass that moves one."""
    score = placement.score
    info, _said = placement_legality(
        score, outline_requested=False, parts=placement.apply_to(circuit).parts, nets=nets,
        outline=None, locked_refs=placement.report.get("locked_anchors") or (),
        clearance=clearance)
    pairs = [v.refs for v in score.courtyard_overlaps]
    pairs += [row["refs"] for key in ("locked_collisions", "contact_collisions")
              for row in info.get(key) or ()]
    out = [Fault(tuple(refs), f"{'/'.join(refs)} overlap") for refs in pairs]
    board = circuit.board
    asked = board is not None and (board.size_mm is not None or board.outline_polygon is not None)
    if asked:
        out += [Fault((r,), f"{r} is off the board")
                for v in score.off_board_parts for r in v.refs]
    off = {f.refs for f in out}
    near = (placement.report.get("edge_clearance") or {}).get("unresolved") or ()
    out += [Fault((r["ref"],), f"{r['ref']} is too near the edge") for r in near
            if r["why"] != "locked" and (r["ref"],) not in off]
    out += [Fault((r,), f"{r} is in a keepout")
            for v in score.footprints_in_keepout for r in v.refs[:1]]
    out += [Fault(tuple(refs), "/".join(refs) + " could not be compared")
            for key in ("locked_unjudged", "contact_unjudged") for refs in info.get(key) or ()]
    return out
