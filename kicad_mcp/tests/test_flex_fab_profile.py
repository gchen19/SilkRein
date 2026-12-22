"""The polyimide preset and the flex fab profile: a 0.06 mm board is a board."""
from __future__ import annotations

import pytest
from silkroute.core.authoring.board_spec import parse_board_spec
from silkroute.core.authoring.board_spec_fabs import get_fab_profile
from silkroute.core.authoring.board_spec_model import StackupLayer, resolve_material
from silkroute.core.authoring.fab_profile_name import resolve_fab_profile_name


def test_polyimide_is_filled_from_its_name():
    ply = StackupLayer("dielectric 1", "dielectric", 0.025, material="Polyimide")
    assert (ply.epsilon_r, ply.loss_tangent) == (3.3, 0.003)
    assert resolve_material("Polyimide")["epsilon_r"] == 3.3


def test_flex_profile_builds_its_own_thin_stack():
    p = get_fab_profile("flex_2layer")
    stack = p.default_stackups[2]
    total = sum(ly.thickness_mm for ly in stack)
    assert total == pytest.approx(0.018 + 0.025 + 0.018)
    assert p.min_board_thickness_mm <= total < 0.1
    assert [ly.material for ly in stack if ly.kind == "dielectric"] == ["Polyimide"]
    assert p.default_via_diameter_mm - p.default_via_drill_mm >= 2 * p.min_annular_ring_mm


def test_a_flex_board_parses_and_a_rigid_profile_still_refuses_it():
    thin = [{"name": "F.Cu", "kind": "copper", "thickness_mm": 0.018},
            {"name": "dielectric 1", "kind": "dielectric", "thickness_mm": 0.05,
             "material": "Polyimide"},
            {"name": "B.Cu", "kind": "copper", "thickness_mm": 0.018}]
    raw = {"layers": 2, "size_mm": [40, 10], "stackup": thin}
    assert parse_board_spec({**raw, "fab_profile": "flex_2layer"}).fab_profile == "flex_2layer"
    with pytest.raises(ValueError, match="board thickness"):
        parse_board_spec({**raw, "fab_profile": "jlcpcb_2layer"})


def test_the_vendor_name_still_means_its_rigid_board():
    assert resolve_fab_profile_name("jlcpcb", 2).key == "jlcpcb_2layer"
