"""#617: a wide-net escape is clear of other nets' copper, or it is not placed.

Solver- and router-free: a hand-written board, one obstacle at a time.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from silkrein.core import sexpr
from silkrein.layout.authoring.recipes.escape_clearance import (
    EscapeGuard,
    ordinate_offsets,
)

_KO = """(zone (net 0) (net_name "") (layers {layers}) (name "ko")
  (keepout (tracks {tracks}) (vias allowed) (pads allowed) (copperpour allowed)
           (footprints allowed))
  (polygon (pts (xy 4 -5) (xy 6 -5) (xy 6 5) (xy 4 5))))"""


def _guard(pads="", zones="", nets=None):
    doc = sexpr.loads(f"""(kicad_pcb (layers (0 "F.Cu" signal) (2 "B.Cu" signal))
      (footprint "X" (layer "F.Cu") (at 5 0) (property "Reference" "U1") {pads}) {zones})""")
    circuit = SimpleNamespace(nets=[SimpleNamespace(name=n, nodes=v)
                                    for n, v in (nets or {}).items()])
    return EscapeGuard(doc, circuit, layer="F.Cu", clearance_mm=0.15)


def _pad(num, x, y, layers='"F.Cu"'):
    return f'(pad "{num}" smd rect (at {x} {y}) (size 1 1) (layers {layers}))'


_RUN = [(0.0, 0.0), (10.0, 0.0), (10.0, 1.0)]


@pytest.mark.parametrize("y,hit", [(0.0, True), (0.84, True), (0.86, False)])
def test_a_foreign_pad_blocks_up_to_the_clearance(y, hit):
    # the pad's edge is 0.5 from its centre, the 0.4 mm run's 0.2 from its own
    got = _guard(_pad("1", 0, y), nets={"VOUT": [("U1", "1")]}).blocker(_RUN, "SW", 0.4)
    assert got == ("U1 pad 1 [VOUT]" if hit else None)


def test_the_runs_own_net_does_not_block_and_an_unnetted_pad_does():
    assert _guard(_pad("1", 0, 0), nets={"SW": [("U1", "1")]}).blocker(_RUN, "SW", 0.4) is None
    assert _guard(_pad("1", 0, 0)).blocker(_RUN, "SW", 0.4) == "U1 pad 1 [no net]"


def test_every_rectangle_of_a_pad_number_counts():
    pads = _pad("1", 0, 0) + _pad("1", 0, 4)     # the last in the file is clear
    assert _guard(pads, nets={"VOUT": [("U1", "1")]}).blocker(_RUN, "SW", 0.4)


def test_a_pad_on_the_other_side_does_not_block():
    assert _guard(_pad("1", 0, 0, '"B.Cu"')).blocker(_RUN, "SW", 0.4) is None


@pytest.mark.parametrize("layers,tracks,hit", [
    ('"F.Cu"', "not_allowed", True), ('"F.Cu"', "allowed", False),
    ('"B.Cu"', "not_allowed", False)])
def test_a_rule_area_blocks_only_where_it_bars_tracks(layers, tracks, hit):
    zone = _KO.format(layers=layers, tracks=tracks)
    got = _guard(zones=zone).blocker(_RUN, "SW", 0.4)
    assert got == ("rule area ko" if hit else None)
    assert _guard(zones=zone).blocker([(0.0, 0.0), (3.7, 0.0)], "SW", 0.4) is None


def test_an_escape_already_placed_blocks_the_next_net_but_not_its_own():
    guard = _guard()
    guard.add(_RUN, "VOUT", 0.6)
    cross = [(5.0, -3.0), (5.0, 3.0)]
    assert guard.blocker(cross, "SW", 0.4) == "the VOUT escape [VOUT]"
    assert guard.blocker(cross, "VOUT", 0.4) is None


def test_the_first_ordinate_is_the_old_one_and_all_stay_on_the_pad():
    offs = ordinate_offsets(0.5, 0.18, -1.0)
    assert offs[0] == pytest.approx(-0.32)
    assert all(abs(o) <= 0.5 for o in offs) and len(set(offs)) == len(offs)
