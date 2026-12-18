"""#324 — a ground pour that is ASKED FOR on a 2-layer board connects pads solid.

#163 made the default pour of a 2-layer board solid and left a pour that was
asked for (``generate_pours=True``, ``board.ground_pour: true``) on thermal
spokes. Both are the same zone on B.Cu, a layer the router also uses, and the
spoked one had the same defect: a through-hole ground pad the router's tracks
fence in is KiCad's ``starved_thermal`` although a track reaches it (afe4ch
routed with an asked-for pour: 1 DRC error; the same copper refilled solid: 0).

What is pinned here:

* ``pour_thermal`` unset, an asked-for pour on a 2-layer board is solid by
  either way of asking, and is the board the default pour writes;
* ``pour_thermal=True`` still gives spokes, on an asked-for pour and a default one;
* a board with more layers keeps spokes on its asked-for pour (an inner plane
  the router does not route across);
* the afe4ch failure without a router: a fenced through-hole ground pad with
  its own ground track is no error on the asked-for pour, and still an error
  when the spokes are asked for.
"""
from __future__ import annotations

import pytest
from silkroute.authoring.authoring import ground_pour_default as gpd

from kicad_mcp.authoring.pcb_writer import parse_spec

from .test_default_ground_pour_163 import (
    _build,
    _fence_pad,
    _spec,
    _starved_thermals,
    needs_stock,
)

FOUR_LAYER = {"layers": 4, "fab_profile": "jlcpcb_4layer"}


def _thermal(spec: dict, **kw) -> bool:
    from silkroute.authoring.authoring.project_builder_options import _BuildOptions
    return gpd.resolve(_BuildOptions(**kw), parse_spec(spec))[0].pour_thermal


@needs_stock
@pytest.mark.parametrize("spec_kw, build_kw", [
    ({}, {"generate_pours": True}),
    ({"ground_pour": True}, {}),
    ({"ground_pour": False}, {"generate_pours": True}),     # the keyword wins
])
def test_an_asked_for_two_layer_pour_resolves_solid(spec_kw, build_kw):
    assert _thermal(_spec(**spec_kw), **build_kw) is False
    assert _thermal(_spec(**spec_kw), pour_thermal=True, **build_kw) is True


@needs_stock
def test_an_asked_for_pour_above_two_layers_keeps_spokes():
    assert _thermal(_spec(**FOUR_LAYER), generate_pours=True) is True
    assert _thermal(_spec(**FOUR_LAYER, ground_pour=True)) is True
    assert _thermal(_spec(**FOUR_LAYER), generate_pours=True, pour_thermal=False) is False


@needs_stock
def test_the_asked_for_board_is_the_default_pours_board(tmp_path):
    default_pcb = _build(tmp_path, "default", _spec())[1]
    asked, asked_pcb = _build(tmp_path, "asked", _spec(), generate_pours=True)
    by_spec, by_spec_pcb = _build(tmp_path, "by_spec", _spec(ground_pour=True))
    assert asked_pcb == by_spec_pcb == default_pcb
    assert "(connect_pads yes" in asked_pcb and "(thermal_gap" not in asked_pcb
    assert gpd.zones_on_board(tmp_path / "asked" / "b.kicad_pcb") == [("GND", "B.Cu")]
    for result, source in ((asked, "generate_pours"), (by_spec, "board.ground_pour")):
        block = result["ground_pour"]
        assert (block["added"], block["source"]) == (True, source)
        assert block["pad_connection"] == "solid"

    spokes, spokes_pcb = _build(tmp_path, "spokes", _spec(), generate_pours=True,
                                pour_thermal=True)
    assert "(connect_pads yes" not in spokes_pcb and "(thermal_gap" in spokes_pcb
    assert spokes["ground_pour"]["pad_connection"] == "thermal"


@needs_stock
def test_a_four_layer_asked_for_pour_is_written_with_spokes(tmp_path):
    result, pcb = _build(tmp_path, "four", _spec(**FOUR_LAYER), generate_pours=True)
    assert "(zone" in pcb
    assert "(connect_pads yes" not in pcb and "(thermal_gap" in pcb
    assert result["ground_pour"]["pad_connection"] == "thermal"


@needs_stock
def test_a_fenced_ground_pad_is_not_starved_on_an_asked_for_pour(tmp_path):
    """The afe4ch failure without a router (the #163 fixture's fence): the pad
    has its own ground track and bottom-layer tracks cut its fill off from the
    pour. On the asked-for pour that is no error; with the spokes asked for it
    is the ``starved_thermal`` it always was."""
    _build(tmp_path, "asked", _spec(), generate_pours=True)
    _fence_pad(tmp_path / "asked" / "b.kicad_pcb")
    assert _starved_thermals(tmp_path / "asked" / "b.kicad_pcb") == []

    _build(tmp_path, "spokes", _spec(), generate_pours=True, pour_thermal=True)
    _fence_pad(tmp_path / "spokes" / "b.kicad_pcb")
    assert len(_starved_thermals(tmp_path / "spokes" / "b.kicad_pcb")) == 1
