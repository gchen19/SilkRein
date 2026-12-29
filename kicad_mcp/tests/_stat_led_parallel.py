"""The FIRST wiring of ``bq25622_charger``'s STAT branch, kept as a test input (#366).

As first written, the fixture's spec put R3 from +3V3 to STAT_DRV and D1 from
STAT_DRV to GND: the LED parallel to the pin, cathode on STAT, so it could never
light. The spec now draws the real circuit (+3V3 - R3 - LED_A - D1 - STAT, the
open-drain pin sinking the LED), and there R3 no longer touches the IC pin.

``_detect_indicator_motif`` (the ``stat_fanout`` lever) asks for exactly the first
shape: a resistor, an LED and one IC pin on ONE net. No corpus fixture has it any
more, so the tests that need a motif for the lever to act on build it here. This is
a topology for the detector, NOT a circuit to copy.
"""

from __future__ import annotations

import copy

from kicad_mcp.authoring.sch_gd.verification import golden


def bq25622_with_led_parallel_to_stat() -> dict:
    """``bq25622_charger`` with D1 parallel to the STAT pin, as the spec first had it."""
    spec = copy.deepcopy(golden.load_spec("bq25622_charger"))
    nets = {n["name"]: n for n in spec["nets"]}
    assert ["D1", "1"] in nets["STAT_DRV"]["nodes"], "control: the LED sits on STAT"
    assert sorted(nets["LED_A"]["nodes"]) == [["D1", "2"], ["R3", "2"]], (
        "control: the corrected spec has the LED in series with R3")
    nets["STAT_DRV"]["nodes"] = [["U1", "10"], ["R3", "2"], ["D1", "1"]]
    nets["GND"]["nodes"].append(["D1", "2"])
    spec["nets"] = [n for n in spec["nets"] if n["name"] != "LED_A"]
    return spec
