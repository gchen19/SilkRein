"""#162: which placer a build uses when nobody chose one.

The floorplan (:mod:`.floorplan`) is the default. It was measured against the cascade on circuits it
had not been tuned on: ``experiments/placement_default_162``. The cascade still places

* a board that asks for what only the cascade has (:func:`why_cascade`), a layout recipe among them;
* a board the floorplan refuses, or leaves illegal or with something asked of it not met.

``report["placer"]`` says which one placed the board and why; the second case is a build warning
too. A spec with a ``placement`` block has asked for the floorplan: it is placed by it or refused,
never by the cascade.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from functools import partial

from silkrein.core.authoring.silk_references import LIBRARY

from .placer_types import CASCADE, BoardPlacement

#: The largest circuit it was compared on has about this many parts.
MAX_PARTS = 100
#: For a build with a time budget: what one search of the floorplan takes at most (measured: 0.9 to
#: 2.0), and the share of the budget all its searches may have. Some boards are searched again
#: (#1271): one whose mounting holes do not work out in the corners, or that breaks a wide
#: clearance of a hole. That goes as far as the share does; then the cascade places the board.
SECONDS_PER_PART = 2.0
#: The solver makes no fewer moves for fewer parts than this.
FEWEST_PARTS = 10
BUDGET_SHARE = 0.25
_BUDGET: ContextVar[float | None] = ContextVar("floorplan_budget", default=None)


@contextmanager
def within_budget(seconds: float | None):
    """For the length of a build: its ``build_budget_seconds``, if it has one."""
    token = _BUDGET.set(seconds)
    try:
        yield
    finally:
        _BUDGET.reset(token)


def _floorplans(parts: int) -> int | None:
    """How many searches of a floorplan the build's budget covers; ``None`` without a budget."""
    budget = _BUDGET.get()
    if budget is None:
        return None
    return int(BUDGET_SHARE * budget / (max(parts, FEWEST_PARTS) * SECONDS_PER_PART))


def why_cascade(circuit, config, constraints, others) -> str | None:
    """What this build has that the floorplan has no use for, or ``None``."""
    prefs, board, budget = circuit.placement_prefs, circuit.board, _BUDGET.get()
    back = sorted({p.ref for p in circuit.parts if str(p.layer).startswith("B.")})
    fixed = constraints.fixed if constraints is not None else {}
    anchors, refs = fixed.values(), {p.ref for p in circuit.parts}
    count = len(refs)
    placed = {r for r, c in fixed.items() if c.x_mm is not None and c.y_mm is not None}
    options = [k for k, v in others.items() if v]
    asked = [k for k in ("group_by", "silk_room", "reseat_decouplers") if getattr(prefs, k, None)]
    if prefs is not None and prefs.density == "spaced":
        asked.append("density")
    for held, why in (
        (config is CASCADE, "it was asked for"),
        (config is not None, "a layout recipe or the caller set options of the cascade"),
        (options, f"options of the cascade were set: {', '.join(options)}"),
        (asked, f"placement_prefs of the cascade were set: {', '.join(asked)}"),
        (
            any((c.reason or "").startswith(("recipe: ", "datasheet: ")) for c in anchors),
            "a layout recipe says where parts go",
        ),
        (
            board is None or (board.size_mm is None and board.outline_polygon is None),
            "the spec gives no board size (board.size_mm or board.outline_polygon)",
        ),
        (back, f"parts are on the back: {', '.join(back)}"),
        (board is not None and board.backside_decouplers, "board.backside_decouplers is set"),
        (
            board is not None and board.silk_references == LIBRARY,
            'board.silk_references is "library", and the floorplan keeps no room for that text',
        ),
        (refs <= placed, "every part has its position already"),
        (count > MAX_PARTS, f"{count} parts; the floorplan is the default up to {MAX_PARTS}"),
        (
            _floorplans(count) == 0,
            f"build_budget_seconds={budget or 0:g} is short for a floorplan of {count} parts",
        ),
    ):
        if held:
            return why
    return None


def _fault(got, circuit, clearance, no_connect_nets) -> str | None:
    """What is wrong with a floorplan nobody asked for, judged as the build will judge it."""
    from .floorplan.verdict import by_shape
    from .outline_fit import placement_legality, with_no_connect_nets
    from .placer_keepouts import placement_keepout_verdict

    if got.report["off_board"]:
        return f"it found no room for {', '.join(got.report['off_board'])}"
    if broken := [r["constraint"] for r in got.report["constraints"] if not r["met"]]:
        return f"it did not meet: {'; '.join(broken)}"
    placed, board = got.apply_to(circuit), circuit.board
    shapes = by_shape(placed, clearance)
    verdict, said = placement_legality(
        got.score,
        outline_requested=True,
        parts=placed.parts,
        nets=with_no_connect_nets(placed.nets, no_connect_nets),
        outline=(got.outline_bbox, board.outline_polygon, [c.polygon for c in board.cutouts]),
        locked_refs=got.report["locked_anchors"],
        clearance=clearance,
        shapes=shapes,
    )
    said = [*said, *placement_keepout_verdict(verdict, placed, shapes)]
    return None if verdict["legal"] else f"its board was not legal ({'; '.join(said)})"


def _floorplan(
    circuit, constraints, clearance, no_connect_nets
) -> tuple[BoardPlacement | None, str, list[str]]:
    """The floorplan, or why there is none and what the build should be told."""
    from silkrein.core.unrun_check import mark

    from .floorplan.from_circuit import NoTimeError, place_by_brief, unheld

    told: list[str] = []
    count = len({p.ref for p in circuit.parts})
    try:
        if left := unheld(circuit, constraints):
            return None, f"the floorplan cannot hold: {'; '.join(left)}", told
        got = place_by_brief(circuit, constraints, floorplans=_floorplans(count))
        why = _fault(got, circuit, clearance, no_connect_nets)
        if why is None:
            return got, "", told
    except NoTimeError:
        why = (
            f"the board has to be searched again, and build_budget_seconds={_BUDGET.get():g} "
            f"leaves no time for another floorplan of {count} parts"
        )
    except Exception as exc:  # a board the cascade can place must not end here
        why = f"{'it refused the board' if isinstance(exc, ValueError) else 'it failed'}: {exc}"
        told = mark({}, exc, expected=(ValueError,), what="floorplan placer")
    told.append(f"the default placer (floorplan) was not used: {why}. The cascade placed the board")
    return None, why, told


def place_default(
    circuit,
    *,
    config=None,
    constraints=None,
    clearance=None,
    no_connect_nets=None,
    refine=None,
    recipe=None,
    **others,
):
    """``(circuit, placement, warnings)``: the board by the floorplan where it is the default, else
    by the cascade, which has a second and third try where the anchors of ``recipe`` do not fit
    (:mod:`.recipe_fallback`, #1169). ``others`` are :func:`~.placer_cascade.place_board`'s other
    options. The circuit comes back as the one that was placed: use
    :meth:`BoardPlacement.apply_to` on it."""
    from .board_placer import place_board
    from .outline_fit import with_no_connect_nets
    from .recipe_fallback import place_with_recipe

    if config is not None and config is not CASCADE:  # that says itself whether to refine
        refine = None
    used, told = "cascade", []
    if circuit.placement is not None:
        used, why = "floorplan", "the spec has a placement block"
    elif (why := why_cascade(circuit, config, constraints, {"refine": refine, **others})) is None:
        asked = replace(circuit, placement={})
        got, why, told = _floorplan(asked, constraints, clearance, no_connect_nets)
        if got is not None:
            got.report["placer"] = {"used": "floorplan", "why": "it is the default"}
            return asked, got, told
    placement = place_with_recipe(
        partial(place_board, **others),
        circuit,
        constraints,
        recipe,
        config=config,
        refine=refine,
        nets=with_no_connect_nets(circuit.nets, no_connect_nets),
        clearance=clearance,
    )
    placement.report["placer"] = {"used": used, "why": why}
    return circuit, placement, told
