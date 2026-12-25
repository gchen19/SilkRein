"""SR-2157 — the status-indicator motif's indicator must be an LED.

``_detect_indicator_motif`` (the ``stat_fanout`` lever's trigger) accepted any
``D*`` ref as the indicator, so timer_555_pwm matched with its 1N4148 steering
diode (D1 on DISCH, R1 to VCC) standing in for the LED. An indicator is now an
``LED*`` ref, or a part whose value / lib_id names an LED.

Corpus census (all 104 fixtures, every tier): before 2 matches
(bq25622_charger, timer_555_pwm), after 1 (bq25622_charger). Since #366 corrected
that fixture's LED wiring the corpus has none; its first wiring is built here by
``_stat_led_parallel``.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import (
    _has_indicator_motif,
    _is_led,
)
from kicad_mcp.authoring.sch_gd.verification import golden
from tests._stat_led_parallel import bq25622_with_led_parallel_to_stat


def _part(ref, value, symbol):
    return SimpleNamespace(ref=ref, value=value, symbol=symbol, footprint="")


@pytest.mark.parametrize(("ref", "value", "symbol", "want"), [
    ("D1", "1N4148", "Diode:1N4148", False),   # steering / signal diode
    ("D2", "SS34", "Device:D_Schottky", False),
    ("D3", "SMBJ5.0A", "Device:D_TVS", False),
    ("D4", "BZX84C3V3", "Device:D_Zener", False),
    ("D5", "coupled", "Device:D", False),      # "led" only mid-word
    ("D1", "LED", "Device:D", True),           # D-ref, value says LED
    ("D1", "Green", "Device:LED", True),       # D-ref, lib_id is an LED
    ("D1", "red", "Device:LED_Small", True),
    ("LED1", "Red", "Device:D", True),         # LED-ref
])
def test_is_led(ref, value, symbol, want):
    assert _is_led(ref, _part(ref, value, symbol)) is want


def test_d_ref_without_a_part_is_not_an_led():
    assert _is_led("D1", None) is False
    assert _is_led("LED1", None) is True


def test_timer_555_steering_diode_is_not_an_indicator():
    assert _has_indicator_motif(golden.load_spec("timer_555_pwm")) is False


def test_bq25622_stat_led_still_detected():
    # The STAT chain as the fixture first wired it; the corrected spec (#366) has the
    # LED in series with R3 and no longer carries the motif.
    assert _has_indicator_motif(bq25622_with_led_parallel_to_stat()) is True


def _timer_with_d1(value, symbol, new_ref="D1"):
    spec = copy.deepcopy(golden.load_spec("timer_555_pwm"))
    for p in spec["parts"]:
        if p["ref"] == "D1":
            p.update(ref=new_ref, value=value, symbol=symbol)
    for n in spec["nets"]:
        n["nodes"] = [[new_ref if r == "D1" else r, pad] for r, pad in n["nodes"]]
    return spec


@pytest.mark.parametrize(("value", "symbol", "ref"), [
    ("LED", "Device:D", "D1"),
    ("Red", "Device:LED", "D1"),
    ("Red", "Device:D", "LED1"),
])
def test_same_topology_with_an_led_still_matches(value, symbol, ref):
    """Control: the timer's R1/D1/U1/VCC shape IS the motif once D1 is an LED,
    so the timer stops matching because of the diode, not the topology."""
    assert _has_indicator_motif(_timer_with_d1(value, symbol, ref)) is True
