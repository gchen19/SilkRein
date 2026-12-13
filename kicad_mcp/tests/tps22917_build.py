"""tps22917 build helper + held-out extraction tests (blind VLM read).

Item 6 follow-on (design/greenfield/kickoffs/6_datasheet_nogold_recipe.md):
TPS22917 is a solar_charger cluster part (U-ref TPS22917DBV) with no recipe and
no gold board. It is a single-channel load switch in a 6-pin SOT-23 (DBV): a
pass FET with adjustable slew rate (CT), an active-high enable (ON), and a
configurable Quick Output Discharge (QOD). Its layout intent is modest — input
+ output caps close to the device, the slew cap at CT, the discharge resistor at
QOD — but Figure 12-1 IS a labelled board layout, so the sides are trustworthy.

Carries the agent-as-VLM read of ``solar_charger/Components/tps22917.pdf`` (the
TI datasheet, downloaded into the repo to mirror the other solar_charger parts'
provenance). ``spec()`` binds 0-unresolved. Stock catalog parts only (a generic
6-pin connector symbol stands in for the IC — binding resolves by net name, not
footprint). The held-out tests live HERE so the gate
(``pytest tests/tps22917_build.py -q``) exercises them.

The read (TI SLVSDW8B, Sep 2017 / Rev Dec 2021):
  * Pin Configuration and Functions p4 (DBV 6-pin SOT-23, Fig 6-1 / Table 6-1):
    1=VIN (switch input), 2=GND, 3=ON (active-high control, do not float),
    4=CT (slew-rate control; "connect capacitor from this pin to VIN to increase
    output slew rate and turn-on time; can be left floating"), 5=QOD (Quick
    Output Discharge; external R between VOUT and QOD, or tie to VOUT, or float),
    6=VOUT (switch output).
  * Typical Application p17 (Fig 10-1): CIN at VIN, CT cap CT->VIN, CL/output cap
    + RQOD (VOUT->QOD) at VOUT, ON from a GPIO.
  * Power Supply Recommendations p19 (sec 11): "input capacitance (CIN) of 1uF
    is sufficient ... placed as close to the device terminal as possible.
    ... additional bulk capacitance can be required on the input."
  * Layout Guidelines p20 (sec 12.1): "all traces must be as short as possible.
    To be most effective, the input and output capacitors must be placed close
    to the device ... Using wide traces for VIN, VOUT, and GND helps minimize the
    parasitic electrical effects."
  * Layout Example p20 (Fig 12-1) — a LABELLED board layout: CIN on the LEFT/WEST
    of VIN, CT on the TOP/NORTH, RQOD on the RIGHT/EAST at VOUT/QOD; the output
    cap sits at VOUT (east). -> figure_type='labelled'.
  * No switching node (slow pass FET) -> no keepout. Load current is
    load-dependent (example RL=1k, device rated to 2A) -> no fixed wide_net.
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

# --- the agent-as-VLM read of tps22917.pdf (TPS22917) -----------------------
PAYLOAD = {
    "part_value_regex": "TPS22917",
    "pin_map": {
        "VIN": "1", "GND": "2", "ON": "3", "CT": "4", "QOD": "5", "VOUT": "6",
    },
    "companions": [
        # input cap "as close to the device terminal as possible" (sec 11/12.1);
        # Fig 12-1 places it on the WEST edge at VIN.
        {"net_role": "VIN", "role": "decouple", "side_hint": "W",
         "max_dist_mm": 1.0, "gnd_stitch": True},
        # output cap "placed close to the device" (sec 12.1); at VOUT (EAST).
        {"net_role": "VOUT", "role": "output", "side_hint": "E",
         "max_dist_mm": 1.5, "gnd_stitch": True},
        # slew-rate cap CT->VIN (Fig 12-1 NORTH); ties to VIN, not GND.
        {"net_role": "CT", "role": "decouple", "side_hint": "N", "max_dist_mm": 1.0},
        # Quick Output Discharge resistor VOUT->QOD (Fig 12-1 EAST).
        {"net_role": "QOD", "role": "resistor", "side_hint": "E", "max_dist_mm": 2.0},
    ],
    "keepout": None,          # slow pass FET, no noisy switching node
    "guard_ring": None,
    # wide GND traces + thermal copper (sec 12.1 / 12.3) -> a GND return pour.
    "pours": [{"net_role": "GND", "shape": "plane"}],
    "currents": {},           # load-dependent; no fixed operating current stated
    "figure_type": "labelled",
    "notes": ("Single-channel load switch, 6-pin SOT-23 (DBV). Layout intent: "
              "input + output caps close to the device, slew cap at CT, discharge "
              "resistor at QOD. Fig 12-1 is a LABELLED board layout -> sides "
              "(CIN W, COUT E, CT N, RQOD E) pass the figure-gate. ON is the "
              "active-high enable (from a GPIO). No switching node -> no keepout; "
              "current is load-dependent -> no wide_net. Datasheet downloaded into "
              "solar_charger/Components/. No sibling recipe + no gold board -> "
              "bind + held-out only, no true epsilon."),
}


def spec() -> dict:
    """A minimal typical-application TPS22917: CIN, COUT, CT slew cap, QOD
    resistor; every recipe net_role a real IC net (binds 0-unresolved)."""
    U = "U1"
    parts = [{"ref": U, "value": "TPS22917DBVR",
              "footprint": "SOT-23-6", "symbol": "Connector_Generic:Conn_01x06"}]
    nets: dict[str, list] = {}

    def add(net, *nodes):
        nets.setdefault(net, []).extend(nodes)

    # IC pin -> net (the read): 1=VIN, 2=GND, 3=ON, 4=CT, 5=QOD, 6=VOUT
    add("VIN", [U, "1"]); add("GND", [U, "2"]); add("ON", [U, "3"])
    add("CT", [U, "4"]); add("QOD", [U, "5"]); add("VOUT", [U, "6"])

    # CIN (input cap), COUT (output cap)
    parts.append({"ref": "C1", "value": "1uF", "footprint": "0402"})
    add("VIN", ["C1", "1"]); add("GND", ["C1", "2"])
    parts.append({"ref": "C2", "value": "1uF", "footprint": "0402"})
    add("VOUT", ["C2", "1"]); add("GND", ["C2", "2"])
    # CT slew-rate cap (CT -> VIN)
    parts.append({"ref": "C3", "value": "1nF", "footprint": "0402"})
    add("CT", ["C3", "1"]); add("VIN", ["C3", "2"])
    # RQOD discharge resistor (VOUT -> QOD)
    parts.append({"ref": "R1", "value": "480", "footprint": "0402"})
    add("QOD", ["R1", "1"]); add("VOUT", ["R1", "2"])
    # ON pulled to VIN through a resistor (active-high, do not float)
    parts.append({"ref": "R2", "value": "100k", "footprint": "0402"})
    add("ON", ["R2", "1"]); add("VIN", ["R2", "2"])

    return {"board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
            "parts": parts,
            "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}


# --- held-out tests (no gold board: bind + structural only) -----------------

def _draft():
    return recipe_from_payload(RecipeExtraction(**PAYLOAD), name="tps22917")


def test_heldout_tps22917_binds_zero_unresolved():
    """The blind-read TPS22917 recipe binds with ZERO unresolved roles on a real
    typical-application load-switch circuit."""
    bound = bind_recipe(parse_spec(spec(), strict=True), _draft())
    assert bound, "TPS22917 did not match part_match"
    assert bound[0].unresolved == [], bound[0].unresolved


def test_heldout_tps22917_labelled_keeps_sides():
    """Fig 12-1 is a LABELLED board layout -> every side_hint passes the gate."""
    d = _draft()
    sides = {c.net_role: c.side_hint for c in d.companions}
    assert sides == {"VIN": "W", "VOUT": "E", "CT": "N", "QOD": "E"}


def test_heldout_tps22917_companions_pins_pours_no_keepout():
    """The mechanical fields: CIN/COUT/CT-cap/QOD-resistor companions, the SOT-23
    pin map, a GND pour, and NO keepout (a load switch has no switch node)."""
    d = _draft()
    assert {(c.net_role, c.role) for c in d.companions} == {
        ("VIN", "decouple"), ("VOUT", "output"),
        ("CT", "decouple"), ("QOD", "resistor")}
    assert d.pin_map["VIN"] == "1" and d.pin_map["VOUT"] == "6"
    assert d.pin_map["CT"] == "4" and d.pin_map["QOD"] == "5"
    assert d.keepout is None
    assert [p.net_role for p in d.pours] == ["GND"]


def test_heldout_tps22917_library_entry_equals_extraction():
    """library/tps22917.json is the extractor's output verbatim."""
    sc = grade_recipe(library_recipe("tps22917"), _draft())
    assert sc["pin_map"]["hit"] == sc["pin_map"]["total"]
    assert sc["companions"]["hit"] == sc["companions"]["total"]
    assert sc["companions"]["extra"] == [] and sc["companions"]["missed"] == []
    assert sc["side_hint"]["hit"] == sc["side_hint"]["total"] == 4   # all 4 kept
    assert sc["pours"]["hit"] == sc["pours"]["total"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
