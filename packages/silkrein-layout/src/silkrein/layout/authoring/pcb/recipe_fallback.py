"""#1169: what the board placer does when a layout recipe's placement is not legal.

A recipe's parts are frozen where the recipe seats them, so a fault among them (off the
board, on the regulator, on a connector) stays to the end, also on a board with room to
spare. :func:`place_with_recipe` then places the board again:

1. with the regulator and its frozen parts moved as one body to where they fit
   (:mod:`.recipe_group`);
2. the same, with the parts that are seated beside them but not frozen kept clear too;
3. without the recipe's seats, when they still do not fit. The result says so. Not when
   the caller asked for exact anchors (``layout_recipes_hard``).

The first legal board is kept. When none is, it is the one with the recipe that has the
fewest faults, and the verdict on it stands. A board that is legal with its recipe is
placed once and does not change.
"""
from __future__ import annotations

import warnings
from dataclasses import replace
from typing import NamedTuple

from silkrein.core.constraints import Constraints

from .outline_fit import placement_legality
from .placer_types import BoardPlacerConfig


class _Tried(NamedTuple):
    placement: object
    said: list          # the warnings it raised
    faults: list[str]


def place_with_recipe(place, circuit, constraints, recipe, *, config=None, refine=None,
                      nets=None, clearance=None):
    """``place`` (:func:`~.board_placer.place_board`) with the anchors of ``recipe`` in
    ``constraints``, and what to do when they do not fit (module docstring).

    ``recipe`` are the constraints the build adds to the sidecar's; its entries relative to
    another part are the recipe's. ``nets`` and ``clearance`` are what the board is judged
    by. Returns the placement; its report has ``recipe_dropped`` (``{"refs", "why"}``) when
    it was made without the recipe's seats."""
    seats = _recipe_seats(constraints, recipe)
    if not seats or circuit.placement is not None:      # none, or the block's own placer
        return place(circuit, config=config, refine=refine, constraints=constraints)

    def run(cfg, held) -> _Tried:
        with warnings.catch_warnings(record=True) as said:
            warnings.simplefilter("always")
            got = place(circuit, config=cfg, refine=refine, constraints=held)
        return _Tried(got, said, _faults(got, circuit, nets, clearance))

    best = run(config, constraints)
    for seated in (False, True):
        if best.faults:
            fit = replace(config or BoardPlacerConfig(), fit_recipe_groups=True,
                          fit_seated_parts=seated)
            best = min(best, run(fit, constraints), key=lambda t: len(t.faults))
    if best.faults and not any(c.lock for c in seats.values()):
        free = {r: c for r, c in constraints.fixed.items() if r not in seats}
        plain = run(config, Constraints(
            version=constraints.version, path=constraints.path, fixed=free))
        if not plain.faults:
            plain.placement.report["recipe_dropped"] = {
                "refs": sorted(seats), "why": "; ".join(best.faults)}
            best = plain
    for w in best.said:
        warnings.warn_explicit(w.message, w.category, w.filename, w.lineno)
    return best.placement


def dropped_warnings(placement_report: dict) -> list[str]:
    """The word that the placer did without a recipe, for the build's ``warnings``."""
    dropped = placement_report.get("recipe_dropped")
    if not dropped:
        return []
    refs = ", ".join(dropped["refs"])
    return [(f"LAYOUT RECIPE DROPPED: {refs} are placed without the seats the recipe gives them. "
             f"With them the board is not legal ({dropped['why']}); without them those are gone.")]


def _recipe_seats(constraints, recipe) -> dict:
    """The entries of ``constraints`` that a recipe made: the sidecar's stay."""
    if constraints is None or recipe is None:
        return {}
    return {r: c for r, c in constraints.fixed.items()
            if c.relative_to is not None and recipe.fixed.get(r) is c}


def _faults(placement, circuit, nets, clearance) -> list[str]:
    """What is wrong with the board, one text each; empty for one to keep. A part can be off
    a requested outline only: a derived one is fitted round the parts when it is drawn,
    after the last pass that moves one."""
    score = placement.score
    info, _said = placement_legality(
        score, outline_requested=False, parts=placement.apply_to(circuit).parts, nets=nets,
        outline=None, locked_refs=placement.report.get("locked_anchors") or (),
        clearance=clearance)
    pairs = [v.refs for v in score.courtyard_overlaps]
    pairs += [row["refs"] for key in ("locked_collisions", "contact_collisions")
              for row in info.get(key) or ()]
    out = [f"{'/'.join(refs)} overlap" for refs in pairs]
    board = circuit.board
    asked = board is not None and (board.size_mm is not None or board.outline_polygon is not None)
    if asked:
        out += [f"{r} is off the board" for v in score.off_board_parts for r in v.refs]
    near = (placement.report.get("edge_clearance") or {}).get("unresolved") or ()
    out += [f"{r['ref']} is too near the edge" for r in near
            if r["why"] != "locked" and f"{r['ref']} is off the board" not in out]
    out += [f"{r} is in a keepout" for v in score.footprints_in_keepout for r in v.refs[:1]]
    out += ["/".join(refs) + " could not be compared"
            for key in ("locked_unjudged", "contact_unjudged") for refs in info.get(key) or ()]
    return out
