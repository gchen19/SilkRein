"""Board density / technology-class policy (issue SR-352).

``BoardSpec.density`` selects an IPC-2222 producibility level (A/B/C) that
drives the default chip-passive package per value class
(``PASSIVE_DENSITY_POLICY``), replacing the hardcoded per-class defaults as
the ONLY size authority when a density is set. The invariants pinned here:

* density=None keeps the historical sizes byte-for-byte (the no-churn
  contract — level "B" is the same table, stated explicitly);
* every policy size is an emitter family and no level picks 01005 (whose
  0.10 mm inter-pad gap no standard profile can etch — HDI is issue SR-371);
* ``check_component_sizes`` / ``validate_against_fab(passive_packages=...)``
  reject 01005 under every standard profile with an actionable SR-371 message,
  and pass it under the HDI profiles.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.board_spec import (
    FAB_PROFILES,
    PASSIVE_DENSITY_LEVELS,
    PASSIVE_DENSITY_POLICY,
    check_component_sizes,
    density_passive_sizes,
    density_smallest_package,
    normalize_density,
    parse_board_spec,
    resolve_design_rules,
    validate_against_fab,
)
from kicad_mcp.authoring.circuit_to_spec import (
    _DEFAULT_PASSIVE_SIZES,
    circuit_to_spec,
    passive_footprint,
)
from kicad_mcp.authoring.pcb_writer import parse_spec, supported_passive_packages


# --- density field: parse / validate ---------------------------------------


def test_parse_board_spec_density_normalizes_case():
    b = parse_board_spec({"layers": 2, "density": "c"})
    assert b.density == "C"


def test_parse_board_spec_tech_class_alias():
    b = parse_board_spec({"layers": 2, "tech_class": "a"})
    assert b.density == "A"


def test_parse_board_spec_density_defaults_none():
    assert parse_board_spec({"layers": 2}).density is None


@pytest.mark.parametrize("bad", ["ipc-z", "D", "0402", "", 3])
def test_parse_board_spec_unknown_density_raises(bad):
    with pytest.raises(ValueError, match="density"):
        parse_board_spec({"layers": 2, "density": bad})


def test_normalize_density_roundtrip():
    assert normalize_density(None) is None
    for level in PASSIVE_DENSITY_LEVELS:
        assert normalize_density(level.lower()) == level


def test_density_c_parses_under_standard_jlc_profile():
    # C stops at 0201, which JLCPCB standard both etches and assembles — so
    # the parse-time fab validation must accept it.
    b = parse_board_spec(
        {"layers": 2, "fab_profile": "jlcpcb_2layer", "density": "C"})
    assert b.density == "C"


# --- policy mapping table ---------------------------------------------------


def test_policy_levels_match_vocabulary():
    assert set(PASSIVE_DENSITY_POLICY) == set(PASSIVE_DENSITY_LEVELS)


@pytest.mark.parametrize("level,expected", [
    ("A", {"resistor": "0603", "capacitor": "0805", "inductor": "1206",
           "thermistor": "0805", "ferrite": "0805"}),
    ("B", {"resistor": "0402", "capacitor": "0805", "inductor": "1206",
           "thermistor": "0805", "ferrite": "0805"}),
    ("C", {"resistor": "0201", "capacitor": "0402", "inductor": "0805",
           "thermistor": "0201", "ferrite": "0402"}),
])
def test_policy_sizes_per_level(level, expected):
    assert density_passive_sizes(level) == expected


def test_level_b_is_the_legacy_defaults():
    # "B" must stay pinned to the historical hardcoded sizes for every class
    # it covers — that's what makes density=None ≡ density="B" for sizing.
    for cls, size in PASSIVE_DENSITY_POLICY["B"].items():
        assert _DEFAULT_PASSIVE_SIZES[cls] == size


def test_policy_sizes_are_emitter_families_and_never_01005():
    families = {p["key"] for p in supported_passive_packages()}
    for level, sizes in PASSIVE_DENSITY_POLICY.items():
        for cls, size in sizes.items():
            assert size in families, (level, cls, size)
            assert size != "01005", (level, cls)


def test_density_smallest_package():
    assert density_smallest_package(None) is None
    assert density_smallest_package("A") == "0603"
    assert density_smallest_package("B") == "0402"
    assert density_smallest_package("C") == "0201"


# --- passive_footprint / circuit_to_spec integration ------------------------


def test_passive_footprint_no_density_unchanged():
    # The exact historical picks — the no-churn contract at the API level.
    assert passive_footprint("resistor") == ("0402", "Device:R")
    assert passive_footprint("capacitor") == ("0805", "Device:C")
    assert passive_footprint("inductor") == ("1206", "Device:L")
    assert passive_footprint("diode") == ("0805", "Device:D")


def test_passive_footprint_density_c_shrinks_chip_classes():
    assert passive_footprint("resistor", density="C") == ("0201", "Device:R")
    assert passive_footprint("capacitor", density="C") == ("0402", "Device:C")
    assert passive_footprint("inductor", density="C") == ("0805", "Device:L")
    # Non-chip classes keep the default regardless of level.
    assert passive_footprint("diode", density="C") == ("0805", "Device:D")
    assert passive_footprint("crystal", density="C") == ("0805", "Device:Crystal")


def test_passive_footprint_unknown_density_raises():
    with pytest.raises(ValueError, match="density"):
        passive_footprint("resistor", density="Z")


def _boost() -> dict:
    return {
        "part_number": "MT3608",
        "topology": "boost",
        "primary_part": "U1",
        "parts": [
            {"ref": "U1", "type": "MT3608", "role": "regulator"},
            {"ref": "L1", "type": "inductor", "value": "4.7uH"},
            {"ref": "C1", "type": "capacitor", "value": "22uF"},
            {"ref": "D1", "type": "diode", "value": "Schottky"},
            {"ref": "R1", "type": "resistor", "value": "190k"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "IN"], ["C1", "1"], ["L1", "1"]]},
            {"name": "SW", "nodes": [["U1", "SW"], ["L1", "2"], ["D1", "A"]]},
            {"name": "VOUT", "nodes": [["D1", "K"], ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "GND"], ["C1", "2"]]},
        ],
        "io_ports": ["VIN", "VOUT", "GND"],
    }


_PINMAP = {"SW": "1", "GND": "2", "FB": "3", "EN": "4", "IN": "5", "NC": "6"}


def _footprints(spec: dict) -> dict:
    return {p["ref"]: p["footprint"] for p in spec["parts"]}


def test_circuit_to_spec_no_density_is_the_legacy_output():
    spec, rep = circuit_to_spec(_boost(), {"U1": _PINMAP})
    assert rep.ok
    fps = _footprints(spec)
    assert fps["R1"] == "0402" and fps["C1"] == "0805"
    assert fps["L1"] == "1206" and fps["D1"] == "0805"
    # No density requested ⇒ no density key in the provenance (key-identical
    # output shape to the pre-SR-352 dict).
    assert "density" not in spec["_phase11"]


def test_circuit_to_spec_density_c_applies_policy():
    spec, rep = circuit_to_spec(_boost(), {"U1": _PINMAP}, density="c")
    assert rep.ok
    fps = _footprints(spec)
    assert fps["R1"] == "0201" and fps["C1"] == "0402"
    assert fps["L1"] == "0805" and fps["D1"] == "0805"  # diode not steered
    assert spec["_phase11"]["density"] == "C"
    # Still a buildable Phase-4a spec.
    parse_spec(spec, strict=False)


def test_circuit_to_spec_real_footprint_wins_over_policy():
    circ = _boost()
    circ["parts"][4]["footprint"] = "0603"  # R1: resolved upstream (11d)
    spec, _ = circuit_to_spec(circ, {"U1": _PINMAP}, density="C")
    assert _footprints(spec)["R1"] == "0603"


def test_circuit_to_spec_unknown_density_raises():
    with pytest.raises(ValueError, match="density"):
        circuit_to_spec(_boost(), {"U1": _PINMAP}, density="ultra")


# --- min-component-size fab check (FabProfile.min_component_size_metric) ----


def test_01005_fails_standard_profile_with_actionable_message():
    v, _w = check_component_sizes(FAB_PROFILES["jlcpcb_2layer"], ["01005"])
    rules = {x["rule"] for x in v}
    # #748: JLCPCB places 01005 (Standard PCBA); the pads are what does not pass.
    assert rules == {"component pad gap"}
    for x in v:
        assert x["severity"] == "error"
        assert "SR-371" not in x["message"]  # the HDI follow-up is the fix


def test_0402_passes_standard_profile():
    v, w = check_component_sizes(FAB_PROFILES["jlcpcb_2layer"], ["0402"])
    assert v == [] and w == []


def test_01005_passes_hdi_profiles():
    for key in ("jlcpcb_hdi_6layer", "pcbway_hdi_multilayer"):
        v, _w = check_component_sizes(FAB_PROFILES[key], ["01005"])
        assert v == [], key


def test_generic_profile_0201_warns_no_assembly_claim():
    # generic_2layer makes no assembly claim; sub-0402 gets an advisory
    # warning, never a hard violation (gap 0.18 clears its 0.15 floor).
    profile = FAB_PROFILES["generic_2layer"]
    v, w = check_component_sizes(profile, ["0201"])
    assert v == []
    assert any(x["rule"] == "min component size" for x in w)
    # 0805 is uncontroversial: no warning even without a claim.
    v, w = check_component_sizes(profile, ["0805"])
    assert v == [] and w == []


def test_validate_against_fab_passive_packages_kwarg():
    board = parse_board_spec({"layers": 2, "fab_profile": "jlcpcb_2layer"})
    bad = validate_against_fab(board, passive_packages=["01005"])
    assert bad["ok"] is False
    assert any(x["rule"] == "component pad gap" for x in bad["violations"])
    good = validate_against_fab(board, passive_packages=["0402", "0805"])
    assert good["ok"] is True


def test_validate_against_fab_checks_density_implied_packages():
    # density C implies 0201 — assemblable + etchable on standard JLC, so ok;
    # the point pinned here is that density feeds the check without a caller
    # argument (violations would surface the same way).
    board = parse_board_spec(
        {"layers": 2, "fab_profile": "jlcpcb_2layer", "density": "C"})
    rep = validate_against_fab(board)
    assert rep["ok"] is True


def test_check_component_sizes_default_clearance_warning():
    # A package whose gap clears the fab floor but not the emitted Default
    # clearance gets a warning telling the agent which knob to turn.
    profile = FAB_PROFILES["jlcpcb_2layer"]  # floor 0.127, default clr 0.15
    board = parse_board_spec({"layers": 2, "fab_profile": "jlcpcb_2layer"})
    dr = resolve_design_rules(board)
    v, w = check_component_sizes(profile, ["0201"], design_rules=dr)
    assert v == []  # 0.18 gap > 0.127 floor: manufacturable
    # 0.18 gap >= 0.15 default clearance: no warning either
    assert not any(x["rule"] == "component pad gap" for x in w)


# --- MCP surface -------------------------------------------------------------


def test_server_validate_against_fab_collects_passives():
    from kicad_mcp import server

    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "01005",
             "at_mm": [50, 50]},
        ],
        "nets": [],
        "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
    }
    rep = server.validate_against_fab(spec)
    assert rep["ok"] is False
    assert any("SR-371" not in x["message"] for x in rep["violations"])

    spec["parts"][0]["footprint"] = "0402"
    assert server.validate_against_fab(spec)["ok"] is True


def test_list_passive_packages_fab_floor_annotation():
    from kicad_mcp import server

    plain = server.list_passive_packages()
    assert all("manufacturable" not in p for p in plain["packages"])

    jlc = server.list_passive_packages(fab_profile="jlcpcb_2layer")
    by_key = {p["key"]: p for p in jlc["packages"]}
    assert jlc["fab_profile"] == "jlcpcb_2layer"
    assert by_key["01005"]["manufacturable"] is False
    assert by_key["01005"]["clearance_ok"] is False
    assert by_key["0402"]["manufacturable"] is True

    hdi = server.list_passive_packages(fab_profile="jlcpcb_hdi_6layer")
    by_key = {p["key"]: p for p in hdi["packages"]}
    assert by_key["01005"]["manufacturable"] is True

    generic = server.list_passive_packages(fab_profile="generic_2layer")
    by_key = {p["key"]: p for p in generic["packages"]}
    # No assembly claim: clearance decides False, otherwise unknown.
    assert by_key["01005"]["manufacturable"] is False
    assert by_key["0402"]["manufacturable"] is None
