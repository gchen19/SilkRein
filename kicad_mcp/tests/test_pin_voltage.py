"""Tests for Phase 12c (pin-voltage overlay) + Phase 13b (ERC tolerance check).

Coverage:
  - Unit: overlay builder on synthetic NetGraphs (CI-safe, no KiCad needed).
  - Unit: check_pin_voltage_tolerance on clean / violating / bidirectional fixtures.
  - Integration: smoke-run on solar_charger (must not crash; findings must be sane).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from kicad_mcp.analysis import NetGraph, annotate
from kicad_mcp.analysis.annotate import infer_rail_voltage
from kicad_mcp.analysis.graph import NetTags, PinTags
from kicad_mcp.analysis.pin_voltage import (
    PinVoltageEntry,
    _driving_voltage_on_net,
    _lookup_curated,
    build_pin_voltage_overlay,
    check_pin_voltage_tolerance,
)

REPO = Path(__file__).resolve().parents[2]
PROJECT = REPO / "solar_charger" / "solar_charger.kicad_pro"


# ---------------------------------------------------------------------------
# Helpers: build synthetic NetGraph fixtures
# ---------------------------------------------------------------------------

def _build_graph(describe: dict) -> NetGraph:
    g = NetGraph.from_describe(describe)
    annotate(g)
    return g


def _simple_describe(
    *,
    components: list[dict],
    nets: list[dict],
) -> dict:
    return {"components": components, "nets": nets}


# ---------------------------------------------------------------------------
# Unit: curated table lookup
# ---------------------------------------------------------------------------

class TestCuratedLookup:
    def test_stm32_vdd_matched(self):
        spec = _lookup_curated("STM32F103C8T6", "VDD")
        assert spec is not None
        assert spec["kind"] == "power_in"
        assert spec["v_max"] == 3.6

    def test_stm32_gpio_matched(self):
        spec = _lookup_curated("STM32F405RG", "PA5")
        assert spec is not None
        assert spec["kind"] == "io"
        assert spec["v_max"] == 4.0

    def test_bq25622_vbus(self):
        spec = _lookup_curated("BQ25622", "VBUS")
        assert spec is not None
        assert spec["v_max"] == 14.5

    def test_bq25622_sda(self):
        spec = _lookup_curated("BQ25622RGER", "SDA")
        assert spec is not None
        assert spec["kind"] == "io"
        assert spec["v_max"] == 5.5

    def test_no_match_unknown_part(self):
        assert _lookup_curated("LM358", "IN+") is None

    def test_ldo_in_pin(self):
        spec = _lookup_curated("SomeLDO", "IN")
        assert spec is not None
        assert spec["kind"] == "power_in"


# ---------------------------------------------------------------------------
# Unit: overlay builder on synthetic graphs
# ---------------------------------------------------------------------------

class TestBuildOverlay:

    def _make_simple_chip_describe(self) -> dict:
        """Single chip (U1) on +3V3, with a VDD power_in pin and an IO pin."""
        return _simple_describe(
            components=[{"ref": "U1", "value": "GENERIC_CHIP"}],
            nets=[
                {"name": "+3V3", "code": "1", "nodes": [
                    {"ref": "U1", "pin": "1", "pinfunction": "VDD_1",
                     "pintype": "power_in"},
                ]},
                {"name": "SIG", "code": "2", "nodes": [
                    {"ref": "U1", "pin": "2", "pinfunction": "PA0_2",
                     "pintype": "input"},
                ]},
            ],
        )

    def test_overlay_produced_for_chip(self):
        g = _build_graph(self._make_simple_chip_describe())
        overlay = build_pin_voltage_overlay(g)
        # Must have entries for both pins.
        assert ("U1", "1") in overlay
        assert ("U1", "2") in overlay

    def test_power_in_pin_gets_structural_entry(self):
        g = _build_graph(self._make_simple_chip_describe())
        overlay = build_pin_voltage_overlay(g)
        entry = overlay[("U1", "1")]
        assert entry["kind"] == "power_in"
        assert entry["v_nom"] == pytest.approx(3.3, abs=0.01)
        # v_max should be ~3.3 * 1.10 = 3.63V
        assert entry["v_max"] == pytest.approx(3.3 * 1.10, abs=0.01)
        assert entry["source"] == "structural"

    def test_signal_pin_follows_primary_rail(self):
        g = _build_graph(self._make_simple_chip_describe())
        overlay = build_pin_voltage_overlay(g)
        entry = overlay[("U1", "2")]
        # Signal pin: tolerance follows chip's primary supply (+3V3 = 3.3V).
        assert entry["v_nom"] == pytest.approx(3.3, abs=0.1)

    def test_overrides_take_highest_priority(self):
        g = _build_graph(self._make_simple_chip_describe())
        overrides = {("U1", "1"): {"v_max": 4.5, "v_min": 2.5, "kind": "power_in"}}
        overlay = build_pin_voltage_overlay(g, overrides=overrides)
        entry = overlay[("U1", "1")]
        assert entry["v_max"] == 4.5
        assert entry["v_min"] == 2.5
        assert entry["source"] == "override"

    def test_unknown_ref_in_overrides_silently_ignored(self):
        g = _build_graph(self._make_simple_chip_describe())
        overrides = {("U99", "1"): {"v_max": 99.0}}
        # Should not raise.
        overlay = build_pin_voltage_overlay(g, overrides=overrides)
        assert ("U99", "1") not in overlay

    def test_curated_table_wins_over_structural(self):
        """A STM32 on +3V3 — VDD pin should come from curated table (v_max=3.6)."""
        desc = _simple_describe(
            components=[{"ref": "U1", "value": "STM32F103"}],
            nets=[
                {"name": "+3V3", "code": "1", "nodes": [
                    {"ref": "U1", "pin": "1", "pinfunction": "VDD_1",
                     "pintype": "power_in"},
                ]},
            ],
        )
        g = _build_graph(desc)
        overlay = build_pin_voltage_overlay(g)
        entry = overlay[("U1", "1")]
        assert entry["source"] == "curated_table"
        assert entry["v_max"] == 3.6

    def test_connectors_excluded(self):
        """J-prefixed connectors must not appear in the overlay."""
        desc = _simple_describe(
            components=[
                {"ref": "J1", "value": "CONN_2"},
                {"ref": "U1", "value": "CHIP"},
            ],
            nets=[
                {"name": "+5V", "code": "1", "nodes": [
                    {"ref": "J1", "pin": "1", "pinfunction": "VCC",
                     "pintype": "power_out"},
                    {"ref": "U1", "pin": "1", "pinfunction": "VDD",
                     "pintype": "power_in"},
                ]},
            ],
        )
        g = _build_graph(desc)
        overlay = build_pin_voltage_overlay(g)
        j_keys = [k for k in overlay if k[0] == "J1"]
        assert j_keys == []

    def test_5v_rail_gives_5v_nom(self):
        """Power_in pin on +5V net should have v_nom=5.0."""
        desc = _simple_describe(
            components=[{"ref": "U1", "value": "CHIP"}],
            nets=[
                {"name": "+5V", "code": "1", "nodes": [
                    {"ref": "U1", "pin": "1", "pinfunction": "VIN_1",
                     "pintype": "power_in"},
                ]},
            ],
        )
        g = _build_graph(desc)
        overlay = build_pin_voltage_overlay(g)
        assert overlay[("U1", "1")]["v_nom"] == pytest.approx(5.0, abs=0.01)


# ---------------------------------------------------------------------------
# Unit: _driving_voltage_on_net
# ---------------------------------------------------------------------------

class TestDrivingVoltage:

    def test_power_rail_returns_nominal(self):
        g = _build_graph(_simple_describe(
            components=[{"ref": "U1", "value": "CHIP"}],
            nets=[{"name": "+5V", "code": "1", "nodes": [
                {"ref": "U1", "pin": "1", "pinfunction": "VIN", "pintype": "power_in"},
            ]}],
        ))
        assert _driving_voltage_on_net(g, "+5V") == pytest.approx(5.0)

    def test_signal_net_with_pullup(self):
        """A signal net pulled up to +3V3 should return 3.3V."""
        desc = _simple_describe(
            components=[
                {"ref": "R1", "value": "10k"},
                {"ref": "U1", "value": "CHIP"},
            ],
            nets=[
                {"name": "+3V3", "code": "1", "nodes": [
                    {"ref": "R1", "pin": "1", "pinfunction": None, "pintype": None},
                ]},
                {"name": "SDA", "code": "2", "nodes": [
                    {"ref": "R1", "pin": "2", "pinfunction": None, "pintype": None},
                    {"ref": "U1", "pin": "3", "pinfunction": "SDA", "pintype": "bidirectional"},
                ]},
            ],
        )
        g = _build_graph(desc)
        v = _driving_voltage_on_net(g, "SDA")
        # Pull-up → effective_voltage_v = 3.3V
        assert v == pytest.approx(3.3, abs=0.05)

    def test_unresolved_net_returns_none(self):
        desc = _simple_describe(
            components=[{"ref": "U1", "value": "CHIP"}],
            nets=[{"name": "MYSTERY", "code": "1", "nodes": [
                {"ref": "U1", "pin": "1", "pinfunction": None, "pintype": "bidirectional"},
            ]}],
        )
        g = _build_graph(desc)
        # MYSTERY is a signal with no pull and no rail context → None
        result = _driving_voltage_on_net(g, "MYSTERY")
        assert result is None


# ---------------------------------------------------------------------------
# Unit: check_pin_voltage_tolerance — clean board
# ---------------------------------------------------------------------------

def _make_clean_board() -> tuple[NetGraph, dict]:
    """U1 (STM32) on +3V3 rail. Driving voltage 3.3V ≤ curated v_max 3.6V → clean."""
    desc = _simple_describe(
        components=[{"ref": "U1", "value": "STM32F103"}],
        nets=[
            {"name": "+3V3", "code": "1", "nodes": [
                {"ref": "U1", "pin": "1", "pinfunction": "VDD_1",
                 "pintype": "power_in"},
            ]},
        ],
    )
    g = _build_graph(desc)
    overlay = build_pin_voltage_overlay(g)
    return g, overlay


class TestCheckPinVoltageTolerance:

    def test_clean_board_no_violations(self):
        g, overlay = _make_clean_board()
        result = check_pin_voltage_tolerance(g, overlay)
        assert result["violation_count"] == 0
        assert result["warning_count"] == 0
        assert result["violations"] == []
        assert result["warnings"] == []

    def test_real_overvoltage_is_error(self):
        """5V rail driving a pin with v_max=3.6V → error."""
        desc = _simple_describe(
            components=[{"ref": "U1", "value": "STM32F103"}],
            nets=[
                # VDD directly on +5V (wrong — should be +3V3).
                {"name": "+5V", "code": "1", "nodes": [
                    {"ref": "U1", "pin": "1", "pinfunction": "VDD_1",
                     "pintype": "power_in"},
                ]},
            ],
        )
        g = _build_graph(desc)
        overlay = build_pin_voltage_overlay(g)
        result = check_pin_voltage_tolerance(g, overlay)
        assert result["violation_count"] >= 1
        v = result["violations"][0]
        assert v["ref"] == "U1"
        assert v["pin"] == "1"
        assert v["severity"] == "error"
        assert v["driving_v"] == pytest.approx(5.0)
        assert v["v_max_allowed"] == pytest.approx(3.6)
        assert v["excess_v"] == pytest.approx(1.4, abs=0.05)
        assert "suggested_fix" in v

    def test_bidirectional_bus_overvoltage_is_warning(self):
        """I2C SDA pin (BQ25622, v_max=5.5V) on a 3.3V bus → no violation.
        BUT if we wire a 3.3V-io-only chip's SDA to a 5V rail → warning (not error)
        because signal class is 'i2c'."""
        # U1: a fictional 3.3V chip with SDA pin v_max=3.6V
        # SDA net is pulled to +5V (very wrong for a 3.3V chip, but i2c → warning)
        desc = _simple_describe(
            components=[
                {"ref": "R1", "value": "4k7"},
                {"ref": "U1", "value": "STM32F103"},
            ],
            nets=[
                {"name": "+5V", "code": "1", "nodes": [
                    {"ref": "R1", "pin": "1", "pinfunction": None, "pintype": None},
                ]},
                # I2C net: "SDA" triggers signal_class=i2c
                {"name": "SDA", "code": "2", "nodes": [
                    {"ref": "R1", "pin": "2", "pinfunction": None, "pintype": None},
                    # Use a non-curated generic pin so structural inference applies
                    {"ref": "U1", "pin": "3", "pinfunction": "PA8_3",
                     "pintype": "bidirectional"},
                ]},
            ],
        )
        g = _build_graph(desc)
        overlay = build_pin_voltage_overlay(g)
        # U1.PA8 structural v_max ≈ 3.3 * 1.10 = 3.63V; SDA is pulled to +5V
        result = check_pin_voltage_tolerance(g, overlay)
        # All findings should be warnings (i2c bus), not errors.
        assert result["violation_count"] == 0
        # There must be at least one warning for U1 pin 3.
        u1_warnings = [w for w in result["warnings"] if w["ref"] == "U1"]
        assert len(u1_warnings) >= 1
        assert u1_warnings[0]["severity"] == "warning"

    def test_small_gap_is_warning_not_error(self):
        """Driving at v_max + 0.1V (small gap ≤ 0.3V) → warning, not error."""
        # Chip with power_in v_max overridden to exactly 3.3V
        desc = _simple_describe(
            components=[{"ref": "U1", "value": "GENERIC"}],
            nets=[
                {"name": "+3V3", "code": "1", "nodes": [
                    {"ref": "U1", "pin": "1", "pinfunction": "VDD_1",
                     "pintype": "power_in"},
                ]},
            ],
        )
        g = _build_graph(desc)
        # Override: v_max=3.3V; structural drives at 3.3V → no issue.
        # To trigger "small gap warning", push driving net to +3V5 (3.5V)
        # and override v_max=3.3.
        # We rebuild with +3V5 rail and a tight override.
        desc2 = _simple_describe(
            components=[{"ref": "U1", "value": "GENERIC"}],
            nets=[
                {"name": "+3V5", "code": "1", "nodes": [
                    {"ref": "U1", "pin": "1", "pinfunction": "VDD_1",
                     "pintype": "power_in"},
                ]},
            ],
        )
        g2 = _build_graph(desc2)
        overrides = {("U1", "1"): {"v_max": 3.3, "v_min": 2.5, "kind": "power_in"}}
        overlay2 = build_pin_voltage_overlay(g2, overrides=overrides)
        result = check_pin_voltage_tolerance(g2, overlay2)
        # Excess = 3.5 - 3.3 = 0.2V ≤ 0.3V threshold → warning
        assert result["violation_count"] == 0
        assert result["warning_count"] >= 1
        w = result["warnings"][0]
        assert w["severity"] == "warning"
        assert w["excess_v"] == pytest.approx(0.2, abs=0.01)

    def test_under_voltage_warning(self):
        """Power_in pin needing 5V but only 3.3V available → under-voltage warning."""
        desc = _simple_describe(
            components=[{"ref": "U1", "value": "GENERIC"}],
            nets=[
                {"name": "+3V3", "code": "1", "nodes": [
                    {"ref": "U1", "pin": "1", "pinfunction": "VIN_1",
                     "pintype": "power_in"},
                ]},
            ],
        )
        g = _build_graph(desc)
        # Override: component actually needs 4.5–6V.
        overrides = {("U1", "1"): {"v_min": 4.5, "v_max": 6.0, "kind": "power_in"}}
        overlay = build_pin_voltage_overlay(g, overrides=overrides)
        result = check_pin_voltage_tolerance(g, overlay)
        uv_warns = [
            w for w in result["warnings"]
            if "deficit_v" in w and w["ref"] == "U1"
        ]
        assert len(uv_warns) >= 1
        assert uv_warns[0]["severity"] == "warning"
        assert uv_warns[0]["deficit_v"] == pytest.approx(1.2, abs=0.05)

    def test_result_shape(self):
        """Result must always have the four required keys."""
        g, overlay = _make_clean_board()
        result = check_pin_voltage_tolerance(g, overlay)
        for key in ("violation_count", "warning_count", "violations", "warnings"):
            assert key in result
        assert isinstance(result["violations"], list)
        assert isinstance(result["warnings"], list)

    def test_overlay_source_carried_in_finding(self):
        """Findings must carry overlay_source for traceability."""
        desc = _simple_describe(
            components=[{"ref": "U1", "value": "STM32F103"}],
            nets=[
                {"name": "+5V", "code": "1", "nodes": [
                    {"ref": "U1", "pin": "1", "pinfunction": "VDD_1",
                     "pintype": "power_in"},
                ]},
            ],
        )
        g = _build_graph(desc)
        overlay = build_pin_voltage_overlay(g)
        result = check_pin_voltage_tolerance(g, overlay)
        for rec in result["violations"] + result["warnings"]:
            assert "overlay_source" in rec

    def test_pins_with_unknown_tolerance_skipped(self):
        """Pins with v_max=None must produce no findings."""
        desc = _simple_describe(
            components=[{"ref": "U1", "value": "MYSTERY_CHIP"}],
            nets=[
                {"name": "+VSYS", "code": "1", "nodes": [
                    {"ref": "U1", "pin": "1", "pinfunction": "VDD_1",
                     "pintype": "power_in"},
                ]},
            ],
        )
        g = _build_graph(desc)
        # Force v_max=None via override.
        overlay = {("U1", "1"): PinVoltageEntry(
            v_nom=None, v_min=None, v_max=None, kind="power_in", source="override",
        )}
        result = check_pin_voltage_tolerance(g, overlay)
        assert result["violation_count"] == 0
        assert result["warning_count"] == 0


# ---------------------------------------------------------------------------
# Integration: solar_charger smoke run
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def solar_graph() -> NetGraph:
    if not PROJECT.exists():
        pytest.skip("solar_charger project not found")
    from kicad_mcp.schematic import describe_project
    g = NetGraph.from_describe(describe_project(PROJECT))
    annotate(g)
    return g


class TestSolarChargerSmoke:

    def test_overlay_builds_without_crash(self, solar_graph: NetGraph):
        overlay = build_pin_voltage_overlay(solar_graph)
        # Should have at least one entry for every non-connector, non-passive chip.
        assert len(overlay) > 0

    def test_overlay_has_bq25622_entries(self, solar_graph: NetGraph):
        """BQ25622 (U3) should have curated entries for its key pins."""
        overlay = build_pin_voltage_overlay(solar_graph)
        bq_entries = {k: v for k, v in overlay.items() if k[0] == "U3"}
        # Should have at least some entries.
        assert len(bq_entries) > 0
        # At least one entry should come from the curated table.
        curated = [v for v in bq_entries.values() if v["source"] == "curated_table"]
        assert len(curated) > 0, (
            f"Expected curated entries for BQ25622 (U3); "
            f"got sources: {sorted(set(v['source'] for v in bq_entries.values()))}"
        )

    def test_check_runs_without_crash(self, solar_graph: NetGraph):
        overlay = build_pin_voltage_overlay(solar_graph)
        result = check_pin_voltage_tolerance(solar_graph, overlay)
        for key in ("violation_count", "warning_count", "violations", "warnings"):
            assert key in result

    def test_check_result_records_are_well_formed(self, solar_graph: NetGraph):
        overlay = build_pin_voltage_overlay(solar_graph)
        result = check_pin_voltage_tolerance(solar_graph, overlay)
        required_error_keys = {
            "ref", "pin", "net", "kind", "v_max_allowed",
            "driving_v", "excess_v", "severity", "reason",
            "suggested_fix", "overlay_source",
        }
        for rec in result["violations"] + result["warnings"]:
            if "excess_v" in rec:
                assert required_error_keys.issubset(rec.keys()), (
                    f"Missing keys in record: {required_error_keys - set(rec.keys())}"
                )
            assert rec["severity"] in ("error", "warning")

    def test_stm32_not_flagged_on_3v3_rail(self, solar_graph: NetGraph):
        """U1 (STM32) on +3V0 / +3V3 rails must not be flagged as over-voltage."""
        overlay = build_pin_voltage_overlay(solar_graph)
        result = check_pin_voltage_tolerance(solar_graph, overlay)
        u1_violations = [v for v in result["violations"] if v["ref"] == "U1"]
        # No hard errors expected on the MCU when supply is within curated limits.
        assert u1_violations == [], (
            f"Unexpected hard violations on U1 (STM32): {u1_violations}"
        )

    def test_no_false_positives_on_known_safe_pins(self, solar_graph: NetGraph):
        """BQ25622 SDA/SCL connected to +3V0 pull-ups must NOT be flagged.
        (v_max=5.5V per curated table; +3V0 = 3.0V → well within limits.)"""
        overlay = build_pin_voltage_overlay(solar_graph)
        result = check_pin_voltage_tolerance(solar_graph, overlay)
        all_nets_flagged = {
            v["net"] for v in result["violations"] + result["warnings"]
        }
        # These I2C nets are pulled to +3V0; BQ25622 pins are 5.5V-tolerant.
        for safe_net in ("BQ25622_I2C_SCL", "BQ25622_I2C_SDA"):
            assert safe_net not in all_nets_flagged, (
                f"{safe_net} should not be flagged — BQ25622 io pins tolerate 5.5V "
                f"and the pull-up rail is only 3V."
            )

    def test_violation_count_is_reasonable(self, solar_graph: NetGraph):
        """Sanity check: a real mixed-domain board shouldn't have hundreds of
        hard errors — if it does, the inference is over-eager."""
        overlay = build_pin_voltage_overlay(solar_graph)
        result = check_pin_voltage_tolerance(solar_graph, overlay)
        # Hard cap: if > 20 hard errors, the structural inference is wrong.
        assert result["violation_count"] <= 20, (
            f"Too many hard violations ({result['violation_count']}); "
            f"likely a false-positive cascade. First 5: {result['violations'][:5]}"
        )
