"""Advanced-technology / HDI fab profiles (issue SR-371).

The standard roster tops out at a 0.127 mm clearance floor (JLCPCB standard),
so fine-pitch parts — notably 01005 passives, whose inherent inter-pad copper
gap is 0.10 mm — have no manufacturable target. This adds sub-0.127 mm HDI
profiles (``jlcpcb_hdi_6layer`` 0.0889 mm, ``pcbway_hdi_multilayer`` 0.075 mm)
with laser-microvia + via-in-pad capability and an assembly-capability axis
(``min_component_size_metric``) distinct from the copper floor.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.board_spec import (
    BoardSpec,
    FAB_PROFILES,
    can_assemble_package,
    get_fab_profile,
    list_fab_profiles,
    parse_board_spec,
    validate_against_fab,
)

# 01005's inherent inter-pad copper gap (KiCad stock R_01005 land); the number
# SR-352/SR-363 surfaces as ``min_pad_gap_mm``.
_GAP_01005_MM = 0.10

HDI_KEYS = ("jlcpcb_hdi_6layer", "pcbway_hdi_multilayer")


# --- the profiles exist and are genuinely sub-standard -----------------------

@pytest.mark.parametrize("key", HDI_KEYS)
def test_hdi_profile_beats_standard_clearance(key):
    p = FAB_PROFILES[key]
    # tighter than the finest standard floor (JLCPCB standard = 0.127 mm)
    assert p.min_clearance_mm < 0.127
    assert p.min_track_width_mm < 0.127


@pytest.mark.parametrize("key", HDI_KEYS)
def test_hdi_profile_is_full_hdi(key):
    p = FAB_PROFILES[key]
    assert p.supports_via_in_pad is True
    assert p.min_microvia_diameter_mm is not None
    assert p.min_microvia_drill_mm is not None
    # advanced SMT lines place 01005
    assert p.min_component_size_metric == "01005"


def test_at_least_one_profile_can_etch_01005_gap():
    """The whole point of SR-371: 01005 (0.10 mm inter-pad gap) must clear at
    least one profile's clearance floor. Before, none did."""
    capable = [k for k, p in FAB_PROFILES.items()
               if p.min_clearance_mm <= _GAP_01005_MM + 1e-9]
    assert set(capable) == set(HDI_KEYS), capable


# --- assembly-capability axis ------------------------------------------------

def test_can_assemble_package_ordering():
    std = FAB_PROFILES["jlcpcb_2layer"]
    hdi = FAB_PROFILES["pcbway_hdi_multilayer"]
    # #748: JLCPCB's Standard PCBA places 01005 (page read 2026-12-24)
    assert can_assemble_package(std, "0402") is True
    assert can_assemble_package(std, "0201") is True
    assert can_assemble_package(std, "01005") is True
    assert can_assemble_package(std, "008004") is False
    # HDI line places 01005 (and everything larger); 008004 is beyond it
    assert can_assemble_package(hdi, "01005") is True
    assert can_assemble_package(hdi, "0201") is True
    assert can_assemble_package(hdi, "008004") is False


def test_can_assemble_package_unknowns_are_none():
    # a profile that makes no assembly claim
    assert can_assemble_package(FAB_PROFILES["generic_2layer"], "0402") is None
    # an unrecognized package size
    assert can_assemble_package(FAB_PROFILES["pcbway_hdi_multilayer"], "0347") is None


def test_standard_jlc_declares_0201_assembly():
    for key in ("jlcpcb_2layer", "jlcpcb_4layer", "jlcpcb_6layer"):
        assert FAB_PROFILES[key].min_component_size_metric == "0201"
    # via-in-pad only on the microvia-capable (4L+) standard profiles
    assert FAB_PROFILES["jlcpcb_2layer"].supports_via_in_pad is False
    assert FAB_PROFILES["jlcpcb_4layer"].supports_via_in_pad is True


# --- surface + validation ----------------------------------------------------

def test_list_fab_profiles_surfaces_hdi_fields():
    rows = {r["key"]: r for r in list_fab_profiles()}
    for key in HDI_KEYS:
        assert key in rows
    row = rows["pcbway_hdi_multilayer"]
    assert row["supports_via_in_pad"] is True
    assert row["min_component_size_metric"] == "01005"
    assert row["min_microvia_drill_mm"] == 0.10
    # every profile now carries the new keys (even non-HDI ones)
    for r in rows.values():
        assert "supports_via_in_pad" in r
        assert "min_component_size_metric" in r


def test_hdi_default_geometry_validates_clean():
    for key in HDI_KEYS:
        board = parse_board_spec({"layers": 4, "fab_profile": key})
        report = validate_against_fab(board)
        assert report["ok"], report["violations"]


def test_fine_geometry_fails_standard_passes_hdi():
    """A 0.08 mm clearance board — feasible only on HDI — is rejected by the
    standard profile (0.09 mm published) and accepted by the HDI one."""
    rules = {"default_track_width_mm": 0.10, "default_clearance_mm": 0.08,
             "min_clearance_mm": 0.08}

    std = BoardSpec(layers=4, fab_profile="jlcpcb_4layer",
                    design_rules=parse_board_spec(
                        {"layers": 4, "fab_profile": "jlcpcb_4layer",
                         "design_rules": rules},
                        validate_fab=False).design_rules)
    assert not validate_against_fab(std)["ok"]

    hdi = parse_board_spec({"layers": 4, "fab_profile": "pcbway_hdi_multilayer",
                            "design_rules": rules})
    assert validate_against_fab(hdi)["ok"], \
        validate_against_fab(hdi)["violations"]


def test_get_fab_profile_resolves_hdi_keys():
    for key in HDI_KEYS:
        assert get_fab_profile(key).key == key
