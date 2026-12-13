"""SR-2093: the emitted via floors must be satisfiable together.

The JLC profile declared ``min_via_diameter`` 0.45 with a 0.30 drill and a
0.13 annulus; a 0.45 / 0.30 via has a 0.075 ring, so the floors contradicted
each other and KRT's step-down via (sized from ``min_via_diameter``) was red
on ``annular_width``. ``board_design_rules`` now emits the smallest via the
drill and annulus floors allow."""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.board_spec import FAB_PROFILES, BoardSpec, board_design_rules
from kicad_mcp.authoring.board_spec_model import DesignRules

EPS = 1e-9


@pytest.mark.parametrize("key", sorted(FAB_PROFILES))
def test_emitted_min_via_satisfies_the_emitted_annulus(key):
    profile = FAB_PROFILES[key]
    rules = board_design_rules(
        BoardSpec(layers=profile.supported_layers[0], fab_profile=key))
    ring = (rules["min_via_diameter"] - rules["min_through_hole_diameter"]) / 2
    assert ring >= rules["min_via_annular_width"] - EPS, (key, rules)
    # never looser than the profile's own diameter floor
    assert rules["min_via_diameter"] >= profile.min_via_diameter_mm - EPS


def test_jlc_min_via_is_drill_plus_two_rings():
    rules = board_design_rules(BoardSpec(layers=2, fab_profile="jlcpcb_2layer"))
    assert rules["min_via_diameter"] == 0.56


def test_a_board_override_drill_feeds_the_derived_floor():
    board = BoardSpec(layers=2, fab_profile="jlcpcb_2layer",
                      design_rules=DesignRules(min_hole_mm=0.4))
    rules = board_design_rules(board)
    assert rules["min_via_diameter"] == pytest.approx(0.66)


def test_a_consistent_diameter_floor_is_kept_as_is():
    rules = board_design_rules(BoardSpec(layers=2, fab_profile="generic_2layer"))
    assert rules["min_via_diameter"] == 0.6      # 0.6 >= 0.30 + 2 x 0.13
