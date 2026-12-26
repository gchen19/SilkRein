"""SR-2123 — the status-indicator motif must hang off a SUPPLY rail.

``_detect_indicator_motif`` (the ``stat_fanout`` lever's trigger and its
placer's input) accepted any 2+-member net as the resistor's "rail". So on
``transimpedance_amp`` it matched the feedback resistor Rf (-IN to OUT) as an
indicator branch, with the photodiode as the "LED" and OUT as the "rail". The
fan-out then pulled Rf out of the drawn Rf || Cf loop, stood it beside D1 and
joined it to OUT by a label, leaving two wire stubs where Rf had been. While
that candidate carried a repair-wire LETHAL the selector never picked it;
SR-2118 (SR-2101) clears the LETHAL and the selector then preferred it on
cosmetic count (production lex (0,0,4,3) vs the recorded (0,0,4,6)).

The same looseness matched ``regulator_with_fb_and_indicator`` (shared GND,
"rail" FB) and ``led_bank4`` (U1 as both IC and indicator, "rail" A0).
"""

from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import (
    _has_indicator_motif,
)
from kicad_mcp.authoring.sch_gd.verification import golden
from tests._stat_led_parallel import bq25622_with_led_parallel_to_stat


@pytest.mark.parametrize("fx", [
    "transimpedance_amp",               # Rf feedback resistor, rail = OUT
    "regulator_with_fb_and_indicator",  # Rfb2, shared = GND, rail = FB
    "led_bank4",                        # R1, indicator = the IC itself, rail = A0
])
def test_signal_net_is_not_an_indicator_rail(fx):
    assert _has_indicator_motif(golden.load_spec(fx)) is False


def test_real_status_indicator_still_detected():
    """The motif the lever exists for: bq25622's STAT_DRV chain off +3V3, as the
    fixture first wired it (LED parallel to the pin; the spec was corrected in #366)."""
    assert _has_indicator_motif(bq25622_with_led_parallel_to_stat()) is True


def test_led_in_series_on_the_status_pin_is_not_this_motif():
    """The corrected bq25622 circuit (#366): +3V3 - R3 - LED - STAT. R3 shares no net
    with the IC, so the detector - and with it ``stat_fanout`` - does not fire."""
    assert _has_indicator_motif(golden.load_spec("bq25622_charger")) is False


def test_stat_fanout_leaves_the_tia_feedback_loop_drawn():
    """Behavioural lock: with ``stat_fanout`` on, the TIA build is the recorded
    build — Rf stays where the template drew it, in the feedback loop."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    spec = golden.load_spec("transimpedance_amp")
    rec = {"connection_aware_orient": True, "joint_power_annotation": True,
           "port_labels": True}
    base = _run_once(spec, **rec)
    fanned = _run_once(spec, **rec, stat_fanout=True)
    assert fanned.parts["Rf"].at_mm == base.parts["Rf"].at_mm
    assert fanned.parts["Rf"].rotation_deg == base.parts["Rf"].rotation_deg
    assert [(w.a, w.b) for w in fanned.geometry.wires] == \
        [(w.a, w.b) for w in base.geometry.wires]
