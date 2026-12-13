"""Tests for ``infer_rail_voltage`` rail-name → nominal-voltage inference.

Phase 12b smarter rail classification: the original parser only understood the
"V-as-decimal-point" convention (``+3V3``). These tests pin down the broadened
coverage — decimal-dot notation (``+3.3V``) and embedded-voltage named rails
(``VDD_3V3``) — while guarding that genuinely-variable rails (``+VSYS``) and
tolerance markers (``GPIO5V_TOL``) stay unparsed (None).
"""
from __future__ import annotations

import pytest

from kicad_mcp.analysis.annotate import classify_net, infer_rail_voltage


# ---------------------------------------------------------------------------
# V-as-decimal-point notation (the original supported form — regression guard)
# ---------------------------------------------------------------------------

class TestVDecimalPoint:
    @pytest.mark.parametrize("name,volts", [
        ("+3V3", 3.3),
        ("+5V", 5.0),
        ("+1V8", 1.8),
        ("+12V", 12.0),
        ("+3V0_Display", 3.0),
        ("3V3_DISPLAY", 3.3),
    ])
    def test_parses(self, name, volts):
        assert infer_rail_voltage(name) == pytest.approx(volts)


# ---------------------------------------------------------------------------
# Decimal-dot notation (newly supported)
# ---------------------------------------------------------------------------

class TestDecimalDot:
    @pytest.mark.parametrize("name,volts", [
        ("+3.3V", 3.3),
        ("3.3V", 3.3),
        ("1.8V", 1.8),
        ("12.0V", 12.0),
        ("+1.2V", 1.2),
    ])
    def test_parses(self, name, volts):
        assert infer_rail_voltage(name) == pytest.approx(volts)

    def test_decimal_dot_classifies_as_power(self):
        # Without the classify_net regex update, a bare "3.3V" would fall to
        # "signal" and never reach voltage inference downstream.
        assert classify_net("3.3V") == "power"
        assert classify_net("+3.3V") == "power"


# ---------------------------------------------------------------------------
# Embedded-voltage named rails (newly supported)
# ---------------------------------------------------------------------------

class TestPrefixedNamedRail:
    @pytest.mark.parametrize("name,volts", [
        ("VDD_3V3", 3.3),
        ("VCC_1V8", 1.8),
        ("VDDIO_1V8", 1.8),
        ("IOVDD_1V8", 1.8),
        ("VCC_5V", 5.0),
        ("AVDD_3V3", 3.3),
        ("AVDD_3V3_MCU", 3.3),  # trailing suffix tolerated
    ])
    def test_parses(self, name, volts):
        assert infer_rail_voltage(name) == pytest.approx(volts)


# ---------------------------------------------------------------------------
# Special-cased named rails (regression guard)
# ---------------------------------------------------------------------------

class TestSpecialCases:
    @pytest.mark.parametrize("name,volts", [
        ("VBUS", 5.0),
        ("+BATT", 3.7),
        ("VBAT", 3.7),
        ("BATT", 3.7),
    ])
    def test_parses(self, name, volts):
        assert infer_rail_voltage(name) == pytest.approx(volts)


# ---------------------------------------------------------------------------
# Must stay None — variable rails and non-rail markers
# ---------------------------------------------------------------------------

class TestUnresolved:
    @pytest.mark.parametrize("name", [
        "+VSYS",          # battery/input-dependent
        "+VDC",           # generic DC input, varies
        "GPIO5V_TOL",     # 5V-tolerance MARKER, not a 5V rail
        "OUT_2V5REF",     # no underscore before the suffix → not parsed
        "VREF",           # reference, no inferable voltage
        "",               # empty
    ])
    def test_returns_none(self, name):
        assert infer_rail_voltage(name) is None


# ---------------------------------------------------------------------------
# Hierarchical-prefix stripping (the rsplit("/") path)
# ---------------------------------------------------------------------------

class TestHierarchicalPrefix:
    def test_strips_sheet_prefix(self):
        assert infer_rail_voltage("/MCU/+3V3") == pytest.approx(3.3)
        assert infer_rail_voltage("/Power/VDD_1V8") == pytest.approx(1.8)
