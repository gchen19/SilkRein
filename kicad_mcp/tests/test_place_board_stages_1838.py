"""SR-1838 — what the ``place_board`` stage extraction must keep that no byte gate records.

A warning's SOURCE LOCATION is part of its behaviour: Python's default filter
de-duplicates on it, and it is what an agent reading stderr is pointed at. The SR-890
decline warning is raised with ``stacklevel=2`` so it names ``place_board``'s CALLER.
Moving that statement one frame deeper (into a stage method) would silently re-point it
at ``placer_cascade.py``. The corpus harness scrubs line numbers but not file names, so
it would catch this too — but only on a board whose bridge declines, and its corpus has
none. Pinned here directly, and passing on the unmodified function.
"""
from __future__ import annotations

import warnings

import pytest

from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import compile_recipes
from tests.conftest import seeded_footprints

from .test_between_pins import _recipe
from .test_sw_inner_layer import _register, _spec


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """Restore the RWL0009A catalog entry ``_register()`` seeds once this
    module is done, so it cannot leak into later tests in the same worker
    (#445: it moved the switcher keep-out corpus hash)."""
    with seeded_footprints("RWL0009A"):
        yield


def test_the_declined_bridge_warning_names_place_boards_caller():
    _register()
    circ = parse_spec(_spec(), strict=True)
    comp = compile_recipes(circ, [_recipe(between=True)], hard_anchors=True)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        placement = place_board(circ, constraints=comp.constraints)
    assert placement.report["between_pins_notes"]           # the decline happened
    hits = [w for w in caught if str(w.message).startswith("between_pins: ")]
    assert len(hits) == 1
    assert hits[0].filename == __file__, hits[0].filename


def test_refine_keeps_an_explicit_outline_verbatim_when_the_user_pinned_board_coords():
    """The one ``place_board`` branch neither gate reaches: refine ON, a part pinned in board
    coordinates, an explicit outline. The outline is re-fitted after the refine, and with
    board coords pinned it must stay the explicit rect — never shift-to-fit, which would drag
    the pinned part off its absolute coordinate. (Today that re-fit re-assigns the rect it
    already held, so only a change that re-fits DIFFERENTLY can fail this.)"""
    from .test_board_constraints import _boarded, _cons

    spec = _boarded({"size_mm": [100.0, 80.0]})
    pinned = place_board(spec, refine=True, constraints=_cons({"U1": {"x_mm": 30.0,
                                                                      "y_mm": 30.0}}))
    assert pinned.report["refine"]["enabled"] is True
    assert pinned.positions["U1"] == (30.0, 30.0)
    assert list(pinned.outline_bbox) == [0.0, 0.0, 100.0, 80.0]
    assert "U1" not in pinned.report["refine"]["movable"]   # the pin held through refine
