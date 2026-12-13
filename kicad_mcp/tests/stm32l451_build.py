"""stm32l451 build helper + held-out extraction tests (blind VLM read).

Item 6 follow-on (design/greenfield/kickoffs/6_datasheet_nogold_recipe.md):
STM32L451 is the MCU in solar_charger (U-ref STM32L451CET6, LQFP48), with no
recipe and no gold board. An MCU has essentially no board-layout design rules
beyond "place the decoupling capacitors as close as possible to the power pins"
(datasheet Figure 18 caution) — so this recipe is intentionally minimal: the
per-supply decoupling network + a GND plane, no keepout / hot_loop / wide_nets.

Carries the agent-as-VLM read of ``solar_charger/Components/stm32l431cc.pdf``
(the STM32L431xx datasheet — pin-compatible with the L451 in the same LQFP48
package; the L451 datasheet is not vendored, but the power pinout + decoupling
scheme are identical across the L4 Cx LQFP48 family). ``spec()`` binds
0-unresolved. Stock catalog parts only (a generic connector symbol stands in for
the IC — binding resolves by net name, not footprint). The held-out tests live
HERE so the gate (``pytest tests/stm32l451_build.py -q``) exercises them.

The read (ST DS11453 Rev 3):
  * Figure 12 LQFP48 pinout p58 (STM32L431Cx LQFP48 = STM32L451CET6 layout):
    VBAT=1, VSSA/VREF-=8, VDDA/VREF+=9, VSS=23/35/47, VDD=24/36/48. (VREF+ shares
    pin 9 with VDDA, VREF- shares pin 8 with VSSA on this 48-pin package.)
  * Power supply management p20 (sec 3.9.1): VDD=1.71-3.6V (I/Os + regulator +
    system analog), VDDA=1.62-3.6V (ADC/DAC/COMP/OPAMP/VREFBUF), VBAT=1.55-3.6V
    (RTC/LSE/backup). 'When the functions supplied by VDDA are not used, this
    supply should preferably be shorted to VDD.'
  * Figure 18 Power supply scheme p85 (sec 6.1.6) — the decoupling network:
    VDD = n x 100nF + 1 x 4.7uF; VDDA = 10nF + 1uF; VREF = 100nF + 1uF; VBAT
    bypass. CAUTION: 'Each power supply pair (VDD/VSS, VDDA/VSSA etc.) must be
    decoupled with filtering ceramic capacitors as shown above. These capacitors
    must be placed as close as possible to, or below, the appropriate pins on
    the underside of the PCB.' -> the whole layout intent = decaps-close-to-pins.
  * No board placement figure (the power-supply scheme is a schematic) ->
    figure_type='none', side_hints stripped.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes.recipe_extractor import (
    RecipeExtraction, grade_recipe, recipe_from_payload,
)

# --- the agent-as-VLM read of stm32l431cc.pdf (LQFP48, = STM32L451CET6) ------
PAYLOAD = {
    "part_value_regex": "STM32L4[0-9]1C[BCE]",
    "pin_map": {
        # LQFP48 power pins (Figure 12). One representative pin per role; the
        # binder resolves the role to the whole net.
        "VDD": "24", "VDDA": "9", "VBAT": "1", "GND": "23",
        "VSSA": "8", "VREF": "9",
    },
    "companions": [
        # VDD: n x 100nF (one per VDD pin) + 1 x 4.7uF bulk, "as close as possible
        # to ... the appropriate pins" (Fig 18 caution).
        {"net_role": "VDD", "role": "decouple", "max_dist_mm": 1.0, "gnd_stitch": True},
        {"net_role": "VDD", "role": "bulk",     "max_dist_mm": 3.0, "gnd_stitch": True},
        # VDDA (analog, VREF+ shared on this package): 10nF/100nF + 1uF filter.
        {"net_role": "VDDA", "role": "decouple", "max_dist_mm": 1.0, "gnd_stitch": True},
        {"net_role": "VDDA", "role": "bulk",     "max_dist_mm": 2.0, "gnd_stitch": True},
        # VBAT backup-domain bypass.
        {"net_role": "VBAT", "role": "decouple", "max_dist_mm": 1.0, "gnd_stitch": True},
    ],
    "keepout": None,          # no switching node / sensitive high-Z tap on an MCU
    "guard_ring": None,
    "pours": [{"net_role": "GND", "shape": "plane"}],
    "currents": {},
    "figure_type": "none",    # power-supply scheme is a schematic, not a board fig
    "notes": ("MCU (STM32L451CET6, LQFP48). No board-layout design rules beyond "
              "'decaps as close as possible to the power pins' (Fig 18 caution) -> "
              "the recipe is just the per-supply decoupling network (VDD n x100nF "
              "+ 4.7uF, VDDA 10nF+1uF incl. the shared VREF+, VBAT bypass) + a GND "
              "plane; no keepout/hot_loop/wide_nets. figure_type='none' (the "
              "power-supply scheme is a schematic) -> sides stripped. Read off the "
              "L431 datasheet (pin-compatible L451 LQFP48; L451 not vendored). No "
              "sibling recipe + no gold board -> bind + held-out only, no true "
              "epsilon."),
}


def spec() -> dict:
    """A minimal STM32L451 power network: per-supply decaps + GND, every recipe
    net_role a real IC net (binds 0-unresolved)."""
    U = "U1"
    parts = [{"ref": U, "value": "STM32L451CET6",
              "footprint": "QFN-48", "symbol": "Connector_Generic:Conn_01x48"}]
    nets: dict[str, list] = {}

    def add(net, *nodes):
        nets.setdefault(net, []).extend(nodes)

    # LQFP48 power pins (Figure 12): VBAT=1, VSSA=8, VDDA/VREF+=9,
    # VSS=23/35/47, VDD=24/36/48.
    add("VBAT", [U, "1"])
    add("GND",  [U, "8"])                       # VSSA -> GND
    add("VDDA", [U, "9"])                        # VDDA/VREF+
    for p in ("23", "35", "47"):
        add("GND", [U, p])                       # VSS
    for p in ("24", "36", "48"):
        add("VDD", [U, p])                       # VDD

    n = [0]
    def cap(net, value):
        n[0] += 1; r = f"C{n[0]}"
        parts.append({"ref": r, "value": value, "footprint": "0402"})
        add(net, [r, "1"]); add("GND", [r, "2"])

    cap("VDD", "100nF"); cap("VDD", "100nF"); cap("VDD", "100nF")  # one per VDD pin
    cap("VDD", "4.7uF")                                            # bulk
    cap("VDDA", "100nF"); cap("VDDA", "1uF")                       # analog filter
    cap("VBAT", "100nF")                                           # backup bypass

    return {"board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
            "parts": parts,
            "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}


# --- held-out tests (no gold board: bind + structural only) -----------------

def _draft():
    return recipe_from_payload(RecipeExtraction(**PAYLOAD), name="stm32l451")


def test_heldout_stm32l451_binds_zero_unresolved():
    """The blind-read STM32L451 decoupling recipe binds with ZERO unresolved
    roles on a real per-supply decoupling network."""
    bound = bind_recipe(parse_spec(spec(), strict=True), _draft())
    assert bound, "STM32L451 did not match part_match"
    assert bound[0].unresolved == [], bound[0].unresolved


def test_heldout_stm32l451_none_figure_strips_sides():
    """The power-supply scheme is a schematic, not a board placement figure ->
    figure_type='none' -> every side_hint stripped (decaps go on whatever side
    the pin sits; the only intent is proximity)."""
    assert all(c.side_hint is None for c in _draft().companions)


def test_heldout_stm32l451_decoupling_pins_pours_no_keepout():
    """The mechanical fields: the per-supply decoupling companions, the LQFP48
    power-pin map, a GND pour, and NO keepout (an MCU has no switch node)."""
    d = _draft()
    assert {(c.net_role, c.role) for c in d.companions} == {
        ("VDD", "decouple"), ("VDD", "bulk"),
        ("VDDA", "decouple"), ("VDDA", "bulk"), ("VBAT", "decouple")}
    assert d.pin_map["VDD"] == "24" and d.pin_map["VDDA"] == "9"
    assert d.pin_map["VBAT"] == "1" and d.pin_map["GND"] == "23"
    assert all(c.max_dist_mm is not None for c in d.companions)   # proximity intent
    assert d.keepout is None
    assert [p.net_role for p in d.pours] == ["GND"]


def test_heldout_stm32l451_library_entry_equals_extraction():
    """library/stm32l451.json is the extractor's output verbatim."""
    sc = grade_recipe(library_recipe("stm32l451"), _draft())
    assert sc["pin_map"]["hit"] == sc["pin_map"]["total"]
    assert sc["companions"]["hit"] == sc["companions"]["total"]
    assert sc["companions"]["extra"] == [] and sc["companions"]["missed"] == []
    assert sc["side_hint"]["hit"] == sc["side_hint"]["total"]      # both 0 (no sides)
    assert sc["pours"]["hit"] == sc["pours"]["total"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
