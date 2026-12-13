"""tps2514a build helper + held-out extraction tests (blind VLM read).

Item 6 follow-on (design/greenfield/kickoffs/6_datasheet_nogold_recipe.md):
TPS2514A is a solar_charger cluster part with no recipe and no gold board. It is
a USB Dedicated Charging Port (DCP / BC1.2) controller in a 6-pin SOT-23 (DBV) —
NOT a switcher: it only applies the correct electrical signatures on the USB
D+/D- data lines and "does not provide any power for the VBUS" (datasheet 9.1).
So its layout intent is minimal and signal-only.

Carries the agent-as-VLM read of ``solar_charger/Components/tps2514a.pdf``
(``PAYLOAD``) + a datasheet-faithful ``spec()`` that binds 0-unresolved. Stock
catalog parts only (a generic 6-pin connector symbol stands in for the IC —
binding resolves by net name, not footprint). Mirrors ``max38641_build.py`` /
``tps546c23_build.py``; the held-out tests live HERE so the gate
(``pytest tests/tps2514a_build.py -q``) exercises them directly.

The read (TI SLVSBY8D, May 2013 / Rev Jun 2020):
  * Pin Configuration and Functions p4 (TPS2514x DBV, 6-pin SOT-23):
    1=DP1, 2=GND, 3=N/C, 4=N/C, 5=IN, 6=DM1. DP1/DM1 are the USB D+/D- data
    lines to the connector; IN is the supply ("Connect a ceramic capacitor with
    a value of 0.1uF or greater from the IN pin to GND as close to the device as
    possible"); pins 3/4 are no-connect ("can be grounded or left floating").
  * Power Supply Recommendations p15 (sec 10): "4.5 V <= VIN <= 5.5 V ... an
    input ceramic bypass capacitor higher than 0.1uF is recommended."
  * Layout Guidelines p15 (sec 11.1): "Place the devices near the USB output
    connector and place the 0.1-uF bypass capacitor near the IN pin."
  * Layout Example Figure 22 p15 (sec 11.2): a LABELLED placement recommendation
    (pin names + the IN bypass cap + GND vias + bottom-layer ground plane
    printed) -> figure_type='labelled'. The IN bypass cap is drawn at pin 5 (IN)
    on the RIGHT/EAST edge of the package; GND vias sit at pin 2.
  * No switching node, no high current through the IC (the port's 2.5A VBUS is
    external) -> no keepout, no wide_nets.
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

# --- the agent-as-VLM read of tps2514a.pdf (TPS2514A) -----------------------
PAYLOAD = {
    "part_value_regex": "TPS2514A?",
    "pin_map": {
        "VIN": "5", "GND": "2", "DP1": "1", "DM1": "6",
        "IN": "5",          # datasheet supply-pin name recorded as alias
    },
    "companions": [
        # the ONLY companion: 0.1uF IN bypass cap, "near the IN pin" / "as close
        # to the device as possible" (sec 10 + 11.1). Fig 22 places it at pin 5
        # (IN) on the EAST edge.
        {"net_role": "VIN", "role": "decouple", "side_hint": "E",
         "max_dist_mm": 1.0, "gnd_stitch": True},
    ],
    "keepout": None,          # signal-only DCP controller, no noisy switch node
    "guard_ring": None,
    # Fig 22: bottom-layer ground plane.
    "pours": [{"net_role": "GND", "shape": "plane"}],
    "currents": {},           # IC carries no VBUS power (sec 9.1)
    "figure_type": "labelled",
    "notes": ("USB DCP (BC1.2) controller, 6-pin SOT-23 (DBV). Signal-only: the "
              "IC sets D+/D- signatures and carries NO VBUS power, so the only "
              "layout intent is the 0.1uF IN bypass cap near the IN pin + a GND "
              "plane. Fig 22 is a LABELLED placement recommendation -> the IN cap "
              "side (E) passes the figure-gate. DP1/DM1 route to the USB "
              "connector; pins 3/4 are N/C. No sibling recipe + no gold board -> "
              "bind + held-out only, no true epsilon."),
}


def spec() -> dict:
    """A minimal typical-application TPS2514A: IN bypass cap + a USB connector on
    the data lines; every recipe net_role a real IC net (binds 0-unresolved)."""
    U = "U1"
    parts = [{"ref": U, "value": "TPS2514A",
              "footprint": "SOT-23-6", "symbol": "Connector_Generic:Conn_01x06"}]
    nets: dict[str, list] = {}

    def add(net, *nodes):
        nets.setdefault(net, []).extend(nodes)

    # IC pin -> net (the read): 1=DP1, 2=GND, 5=IN, 6=DM1 (3/4 = N/C, unconnected)
    add("VIN", [U, "5"])
    add("GND", [U, "2"])
    add("DP", [U, "1"])
    add("DM", [U, "6"])

    # IN bypass cap (the one companion)
    parts.append({"ref": "C1", "value": "0.1uF", "footprint": "0402"})
    add("VIN", ["C1", "1"]); add("GND", ["C1", "2"])
    # USB data-line connector stand-in (so DP/DM are sane 2-node nets)
    parts.append({"ref": "J1", "value": "USB_C", "footprint": "SOT-23-6"})
    add("DP", ["J1", "1"]); add("DM", ["J1", "2"]); add("GND", ["J1", "3"])

    return {"board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
            "parts": parts,
            "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}


# --- held-out tests (no gold board: bind + structural only) -----------------

def _draft():
    return recipe_from_payload(RecipeExtraction(**PAYLOAD), name="tps2514a")


def test_heldout_tps2514a_binds_zero_unresolved():
    """The blind-read TPS2514A recipe binds with ZERO unresolved roles on a real
    typical-application circuit."""
    bound = bind_recipe(parse_spec(spec(), strict=True), _draft())
    assert bound, "TPS2514A did not match part_match"
    assert bound[0].unresolved == [], bound[0].unresolved


def test_heldout_tps2514a_labelled_keeps_in_cap_side():
    """Fig 22 is a LABELLED placement recommendation -> the IN bypass cap's side
    (E) survives the figure-gate (contrast max38641, whose datasheet has no
    placement figure -> sides stripped)."""
    d = _draft()
    assert len(d.companions) == 1
    assert d.companions[0].net_role == "VIN" and d.companions[0].side_hint == "E"


def test_heldout_tps2514a_companions_pins_pours_no_keepout():
    """The mechanical fields: the single IN-bypass companion, the supply/ground
    pin map, a GND pour, and NO keepout (signal-only DCP, no switch node)."""
    d = _draft()
    assert {(c.net_role, c.role) for c in d.companions} == {("VIN", "decouple")}
    assert d.pin_map["VIN"] == "5" and d.pin_map["GND"] == "2"
    assert d.pin_map["DP1"] == "1" and d.pin_map["DM1"] == "6"
    assert d.keepout is None
    assert [p.net_role for p in d.pours] == ["GND"]


def test_heldout_tps2514a_library_entry_equals_extraction():
    """library/tps2514a.json is the extractor's output verbatim."""
    sc = grade_recipe(library_recipe("tps2514a"), _draft())
    assert sc["pin_map"]["hit"] == sc["pin_map"]["total"]
    assert sc["companions"]["hit"] == sc["companions"]["total"]
    assert sc["companions"]["extra"] == [] and sc["companions"]["missed"] == []
    assert sc["side_hint"]["hit"] == sc["side_hint"]["total"] == 1   # E kept
    assert sc["pours"]["hit"] == sc["pours"]["total"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
