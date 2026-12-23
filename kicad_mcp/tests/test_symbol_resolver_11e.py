"""Phase 11e — stock-symbol resolution + pin/pad agreement.

The unit tests inject a fake ``match_fn`` so they are hermetic: no disk, no
stock-library dependency, no network. The handful of tests that exercise the
real stock index are marked and skip cleanly when KiCad's symbol libraries
aren't installed.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.symbol_resolver import (
    SymbolReport,
    check_pin_pad_agreement,
    resolve_circuit_symbols,
)


def _circuit(*parts: dict) -> dict:
    return {"parts": list(parts), "nets": []}


def _never(query: str):
    return None


def _always(lib_id: str):
    def match(query: str):
        return lib_id
    return match


# --- resolution order ------------------------------------------------------


def test_explicit_symbol_wins_and_is_not_rematched():
    called: list[str] = []

    def match(q):
        called.append(q)
        return "Should:NotBeUsed"

    circuit = _circuit({"ref": "U1", "value": "OPA2196",
                        "symbol": "Amplifier_Operational:LM358"})
    out, rep = resolve_circuit_symbols(circuit, match_fn=match)

    assert out["parts"][0]["symbol"] == "Amplifier_Operational:LM358"
    assert called == []
    assert rep.resolved[0].query_source == "explicit"


def test_passive_resolved_by_declared_type():
    circuit = _circuit({"ref": "R1", "type": "resistor", "value": "10k"})
    out, rep = resolve_circuit_symbols(circuit, match_fn=_never)

    assert out["parts"][0]["symbol"] == "Device:R"
    assert rep.resolved[0].query_source == "passive-class"
    assert rep.ok


def test_passive_resolved_by_ref_prefix_when_type_absent():
    circuit = _circuit(
        {"ref": "R1", "value": "10k"},
        {"ref": "C2", "value": "100nF"},
        {"ref": "L3", "value": "2.2uH"},
        {"ref": "D4", "value": "1N4148"},
    )
    out, _ = resolve_circuit_symbols(circuit, match_fn=_never)
    got = [p["symbol"] for p in out["parts"]]
    assert got == ["Device:R", "Device:C", "Device:L", "Device:D"]


def test_ic_matched_by_mpn_preferred_over_value():
    seen: list[str] = []

    def match(q):
        seen.append(q)
        return "Amplifier_Operational:OPA196xD"

    circuit = _circuit({"ref": "U1", "value": "op-amp", "mpn": "OPA196IDBVR"})
    out, rep = resolve_circuit_symbols(circuit, match_fn=match)

    assert seen == ["OPA196IDBVR"]
    assert out["parts"][0]["symbol"] == "Amplifier_Operational:OPA196xD"
    assert rep.resolved[0].query_source == "mpn"


def test_ic_matched_by_value_when_no_mpn():
    circuit = _circuit({"ref": "U1", "value": "OPA2196"})
    out, rep = resolve_circuit_symbols(
        circuit, match_fn=_always("Amplifier_Operational:OPA2196xD"))

    assert out["parts"][0]["symbol"] == "Amplifier_Operational:OPA2196xD"
    assert rep.resolved[0].query_source == "value"


# --- declining to guess ----------------------------------------------------


@pytest.mark.parametrize("value", ["10uF", "4.7k", "100nF", "2.2uH", "49.9",
                                   "1M", "10", "0.1uF"])
def test_quantity_value_is_declined_not_guessed(value):
    """A quantity is not a part number — matching on it invents a part."""
    circuit = _circuit({"ref": "U1", "value": value})
    out, rep = resolve_circuit_symbols(circuit, match_fn=_always("Wrong:Part"))

    assert "symbol" not in out["parts"][0]
    assert rep.fallback[0]["ref"] == "U1"
    assert "quantity" in rep.fallback[0]["reason"]


def test_short_value_is_declined():
    circuit = _circuit({"ref": "U1", "value": "AB"})
    _, rep = resolve_circuit_symbols(circuit, match_fn=_always("Wrong:Part"))
    assert "too short" in rep.fallback[0]["reason"]


def test_no_identifier_is_declined():
    circuit = _circuit({"ref": "U1"})
    _, rep = resolve_circuit_symbols(circuit, match_fn=_always("Wrong:Part"))
    assert "no MPN and no value" in rep.fallback[0]["reason"]


def test_unmatched_ic_falls_back_with_the_query_in_the_reason():
    circuit = _circuit({"ref": "J1", "value": "PWR_3"})
    out, rep = resolve_circuit_symbols(circuit, match_fn=_never)

    assert "symbol" not in out["parts"][0]
    assert rep.fallback[0] == {
        "ref": "J1", "query": "PWR_3",
        "reason": "no stock symbol matches 'PWR_3'",
    }
    assert not rep.ok


def test_unknown_passive_prefix_never_guesses_device_r():
    """Issue SR-407 trap: default_symbol_for catch-alls to Device:R. We must not."""
    circuit = _circuit({"ref": "X9", "type": "resistor_network"})
    out, rep = resolve_circuit_symbols(circuit, match_fn=_never)

    assert out["parts"][0].get("symbol") != "Device:R"
    assert "symbol" not in out["parts"][0]
    assert rep.fallback


def test_matcher_exception_becomes_a_fallback_not_a_crash():
    def boom(q):
        raise RuntimeError("index corrupt")

    circuit = _circuit({"ref": "U1", "value": "OPA2196"})
    out, rep = resolve_circuit_symbols(circuit, match_fn=boom)

    assert "symbol" not in out["parts"][0]
    assert "match error: index corrupt" in rep.fallback[0]["reason"]


# --- multi-unit reporting --------------------------------------------------


def test_multi_unit_symbol_is_resolved_not_substituted(monkeypatch):
    """A rendering bug must not silently change the chosen part."""
    import kicad_mcp.authoring.symbol_resolver as sr

    monkeypatch.setattr(sr, "_unit_count", lambda lib_id: 3)
    circuit = _circuit({"ref": "U1", "value": "LM358"})
    out, rep = resolve_circuit_symbols(
        circuit, match_fn=_always("Amplifier_Operational:LM358"))

    assert out["parts"][0]["symbol"] == "Amplifier_Operational:LM358"
    assert rep.resolved[0].unit_count == 3
    assert any("power unit" in w for w in rep.resolved[0].warnings)


def test_multi_unit_warning_suppressible(monkeypatch):
    import kicad_mcp.authoring.symbol_resolver as sr

    monkeypatch.setattr(sr, "_unit_count", lambda lib_id: 3)
    circuit = _circuit({"ref": "U1", "value": "LM358"})
    _, rep = resolve_circuit_symbols(
        circuit, match_fn=_always("Amplifier_Operational:LM358"),
        warn_multi_unit=False)

    assert rep.resolved[0].warnings == []


# --- flags + purity --------------------------------------------------------


def test_resolve_passives_false_skips_them():
    circuit = _circuit({"ref": "R1", "type": "resistor", "value": "10k"})
    out, rep = resolve_circuit_symbols(
        circuit, match_fn=_never, resolve_passives=False)

    assert "symbol" not in out["parts"][0]
    assert "resolve_passives=False" in rep.fallback[0]["reason"]


def test_input_circuit_is_not_mutated():
    part = {"ref": "R1", "type": "resistor", "value": "10k"}
    circuit = _circuit(part)
    out, _ = resolve_circuit_symbols(circuit, match_fn=_never)

    assert "symbol" not in part
    assert "symbol" not in circuit["parts"][0]
    assert out["parts"][0] is not part


def test_report_round_trips_to_dict():
    circuit = _circuit({"ref": "R1", "type": "resistor"},
                       {"ref": "U1", "value": "NOPE_XYZ"})
    _, rep = resolve_circuit_symbols(circuit, match_fn=_never)
    d = rep.to_dict()

    assert d["resolved_count"] == 1
    assert d["fallback_count"] == 1
    assert d["ok"] is False
    assert d["resolved"][0]["lib_id"] == "Device:R"


def test_empty_circuit_is_ok():
    _, rep = resolve_circuit_symbols({"parts": []}, match_fn=_never)
    assert rep.ok
    assert rep.to_dict()["resolved_count"] == 0


# --- pin/pad agreement -----------------------------------------------------


def test_pin_pad_agreement_unresolvable_side_is_not_a_failure():
    """Unknown is not wrong — the check must not cry wolf on what it can't read."""
    assert check_pin_pad_agreement("No:Such_Symbol", "SOIC-8") is None
    assert check_pin_pad_agreement("Device:R", "No_Such_Footprint") is None


@pytest.mark.parametrize("lib_id,footprint", [
    ("Device:R", "0402"),
    ("Connector_Generic:Conn_01x03", "SOT-223"),
])
def test_pin_pad_agreement_passes_on_matching_parts(lib_id, footprint):
    pytest.importorskip("kicad_mcp.authoring.symbol_lib")
    assert check_pin_pad_agreement(lib_id, footprint) is None


def test_pin_pad_agreement_catches_connector_on_soic_land():
    """The motif_test AFE bug: a 3-pin power header assigned an 8-pad SOIC-8."""
    reason = check_pin_pad_agreement("Connector_Generic:Conn_01x03", "SOIC-8")
    if reason is None:
        pytest.skip("stock symbol libraries not installed")
    assert "3 pins" in reason and "8 pads" in reason
    assert "more pads than pins" in reason


def test_pin_pad_agreement_allow_extra_pads_covers_thermal_lands():
    """A QFN's EP lands legitimately exceed its pin count."""
    reason = check_pin_pad_agreement(
        "Connector_Generic:Conn_01x03", "SOIC-8", allow_extra_pads=5)
    assert reason is None


# --- SR-414 bare stock footprint names ---------------------------------------


def _stock_footprints_available() -> bool:
    from kicad_mcp.authoring import library_footprint
    path, _ = library_footprint.resolve_library_footprint_path(
        "Resistor_SMD:R_0402_1005Metric")
    return path is not None


requires_stock_footprints = pytest.mark.skipif(
    not _stock_footprints_available(),
    reason="KiCad stock footprint libraries not installed")


@requires_stock_footprints
@pytest.mark.parametrize("footprint,expected_pads", [
    ("C_0805_2012Metric", 2),                                   # Capacitor_SMD
    ("R_0402_1005Metric", 2),                                   # Resistor_SMD
    ("LED_1206_3216Metric", 2),                                 # LED_SMD
    ("R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal", 2),   # Resistor_THT
    ("CP_Axial_L10.0mm_D4.5mm_P15.00mm_Horizontal", 2),         # Capacitor_THT
    ("SOT-23", 3),                                              # Package_TO_SOT_SMD
    ("PinHeader_1x02_P2.54mm_Vertical", 2),                     # Connector_PinHeader_2.54mm
    ("DIP-20_W7.62mm", 20),                                     # Package_DIP
    ("SOIC-16_3.9x9.9mm_P1.27mm", 16),                          # Package_SO
])
def test_bare_stock_name_resolves_by_family_prefix(footprint, expected_pads):
    """SR-414: a bare stock name probes its family's libraries for a pad count."""
    from kicad_mcp.authoring.symbol_resolver import _pad_count
    assert _pad_count(footprint) == expected_pads


@requires_stock_footprints
def test_prefixed_stock_id_resolves():
    """Regression guard for SR-414's suspected second bug: a fully-qualified
    ``Lib:Footprint`` id must resolve through ``resolve_library_footprint_path``
    (measured working — the issue's 'unresolvable' bucket for these was an
    artifact of the original measurement environment)."""
    from kicad_mcp.authoring.symbol_resolver import _pad_count
    assert _pad_count("Resistor_SMD:R_0402_1005Metric") == 2
    assert _pad_count("Package_TO_SOT_SMD:SOT-23") == 3


def test_unknown_bare_name_stays_unknown():
    """A custom name outside every stock family still returns None — the
    fallback must never guess."""
    from kicad_mcp.authoring.symbol_resolver import _pad_count
    assert _pad_count("R_0402_5MIL_DWS") is None
    assert _pad_count("SM1206POL") is None


def test_bare_name_probe_is_disk_verified(monkeypatch):
    """Every family candidate is probed through resolve_library_footprint_path;
    when nothing is on disk the answer is None, not a guess."""
    from kicad_mcp.authoring import library_footprint
    from kicad_mcp.authoring import symbol_resolver

    probed: list[str] = []

    def fake_resolve(fp_id):
        probed.append(fp_id)
        return None, []

    monkeypatch.setattr(
        library_footprint, "resolve_library_footprint_path", fake_resolve)
    assert symbol_resolver._pad_count("C_0805_2012Metric") is None
    assert "Capacitor_SMD:C_0805_2012Metric" in probed
    assert "Capacitor_THT:C_0805_2012Metric" in probed
    # Every FAMILY candidate is a fully-qualified Lib:Footprint id (the one
    # bare entry is _pad_count's direct attempt before the family fallback).
    family_probes = [p for p in probed if p != "C_0805_2012Metric"]
    assert family_probes and all(":" in fp_id for fp_id in family_probes)


@requires_stock_footprints
def test_pin_pad_agreement_works_on_bare_stock_names():
    pytest.importorskip("kicad_mcp.authoring.symbol_lib")
    # Agreement: a 2-pin Device:R on a bare 0805 chip name.
    assert check_pin_pad_agreement("Device:R", "C_0805_2012Metric") is None
    # Disagreement: a 4-pin connector symbol on a bare 3-pad SOT-23.
    reason = check_pin_pad_agreement("Connector_Generic:Conn_01x04", "SOT-23")
    if reason is None:
        pytest.skip("stock symbol libraries not installed")
    assert "4 pins" in reason and "3 pads" in reason


# --- real stock index (skips when KiCad libs are absent) -------------------


def _stock_available() -> bool:
    from kicad_mcp.authoring import symbol_lib
    try:
        symbol_lib.extract_symbol_block("Device:R")
        return True
    except Exception:
        return False


requires_stock = pytest.mark.skipif(
    not _stock_available(), reason="KiCad stock symbol libraries not installed")


@requires_stock
@pytest.mark.parametrize("query,expected", [
    ("OPA2196", "Amplifier_Operational:OPA2196xD"),
    ("LM358", "Amplifier_Operational:LM358"),
    ("AMS1117", "Regulator_Linear:AMS1117"),
])
def test_default_matcher_hits_the_real_stock_index(query, expected):
    circuit = _circuit({"ref": "U1", "value": query})
    out, rep = resolve_circuit_symbols(circuit)
    assert out["parts"][0]["symbol"] == expected
    assert rep.resolved[0].query_source == "value"


@requires_stock
def test_single_unit_opamp_reports_one_unit():
    """OPA196xD is single-unit — the shape a spec should prefer."""
    circuit = _circuit({"ref": "U1", "value": "OPA196"})
    _, rep = resolve_circuit_symbols(circuit)
    assert rep.resolved[0].unit_count == 1
    # #576: OPA196 is the family; the one warning says so and none is about units.
    warnings = rep.resolved[0].warnings
    assert len(warnings) == 1 and "by family only" in warnings[0]


# --- circuit_to_spec wiring ------------------------------------------------


def _mini_circuit() -> dict:
    return {
        "parts": [
            {"ref": "U1", "type": "ic", "value": "OPA2196"},
            {"ref": "R1", "type": "resistor", "value": "10k"},
        ],
        "nets": [{"name": "OUT", "nodes": [["U1", "OUT"], ["R1", "1"]]}],
    }


def _pinmaps() -> dict:
    return {"U1": {"OUT": "1", "-IN": "2", "+IN": "3", "V-": "4",
                   "+INB": "5", "-INB": "6", "OUTB": "7", "V+": "8"}}


def test_circuit_to_spec_defaults_keep_the_generic_symbol():
    """Opt-in means opt-in: the default path must be untouched."""
    from kicad_mcp.authoring.circuit_to_spec import circuit_to_spec

    spec, _ = circuit_to_spec(
        _mini_circuit(), _pinmaps(),
        packages={"U1": "SOIC-8"}, pin_counts={"U1": 8})

    u1 = next(p for p in spec["parts"] if p["ref"] == "U1")
    assert u1["symbol"].startswith("Connector_Generic:Conn_01x")
    assert spec["_phase11"]["symbol_resolution"] is None


def test_circuit_to_spec_use_real_symbols_swaps_the_ic_symbol():
    from kicad_mcp.authoring.circuit_to_spec import circuit_to_spec

    spec, _ = circuit_to_spec(
        _mini_circuit(), _pinmaps(),
        packages={"U1": "SOIC-8"}, pin_counts={"U1": 8},
        use_real_symbols=True,
        symbol_match_fn=_always("Amplifier_Operational:OPA2196xD"))

    u1 = next(p for p in spec["parts"] if p["ref"] == "U1")
    r1 = next(p for p in spec["parts"] if p["ref"] == "R1")
    assert u1["symbol"] == "Amplifier_Operational:OPA2196xD"
    assert r1["symbol"] == "Device:R"

    notes = spec["_phase11"]["symbol_resolution"]
    assert notes["ok"] is True
    assert notes["resolved_count"] == 2


def test_circuit_to_spec_reports_symbol_fallbacks_without_failing_the_build():
    from kicad_mcp.authoring.circuit_to_spec import circuit_to_spec

    spec, _ = circuit_to_spec(
        _mini_circuit(), _pinmaps(),
        packages={"U1": "SOIC-8"}, pin_counts={"U1": 8},
        use_real_symbols=True, symbol_match_fn=_never)

    u1 = next(p for p in spec["parts"] if p["ref"] == "U1")
    # Unmatched -> keeps the generic placeholder, build still succeeds.
    assert u1["symbol"].startswith("Connector_Generic:Conn_01x")
    notes = spec["_phase11"]["symbol_resolution"]
    assert notes["ok"] is False
    assert notes["fallback"][0]["ref"] == "U1"
