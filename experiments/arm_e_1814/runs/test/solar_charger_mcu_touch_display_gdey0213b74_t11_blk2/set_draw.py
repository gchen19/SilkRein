"""Inject the arm-E layout (draw list + per-part fields) into the spec copy.

Usage: python set_draw.py  -> rewrites the spec in place from the DRAW list
and the PART_FIELDS table below. Only `draw` and per-part layout fields are
touched; parts/nets/_lib_symbols stay as given.
"""
import json
from pathlib import Path

SPEC = Path(__file__).with_name("solar_charger_mcu_touch_display_gdey0213b74_t11_blk2.spec.json")

DRAW = [
    # --- multi-pin parts: explicit placements -------------------------------
    # MCU mirrored so the PB/NRST/PC13 bank (every sub-circuit on this sheet)
    # faces RIGHT: the router only draws correct horizontal labels on pins
    # that face +X (measured: left-facing labels run into the body or go
    # vertical). The label-only PA bank takes the left side.
    {"place": "U1", "relative_to": "sheet", "side": "right", "gap_mm": 0,
     "mirror": "y"},
    # SWD header on the left, pins facing the MCU, SWDIO rows level.
    {"place": "J4", "relative_to": "U1", "side": "left", "gap_mm": 38.1,
     "align": "pin:U1.34=J4.2"},
    # 1uF decoupler directly above the VDD cluster, in VDDA's column.
    {"place": "C39", "relative_to": "U1", "side": "above", "gap_mm": 15.24,
     "align": "pin:U1.9=C39.1"},
    # BOOT0 test point hard against PH3, pin pointing at the MCU.
    {"place": "TP8", "relative_to": "U1", "side": "right", "gap_mm": 2.54,
     "align": "pin:U1.44=TP8.1", "rotation": 270},

    # --- reset network off NRST (top-right pin after the mirror) -------------
    # R18 up toward the header net, C40 down to GND, R32 then SW1 to GND.
    {"anchor": "U1.7",
     "chain": [{"gap_mm": 15.24}, {"shunt_up": "R18"}, {"shunt_down": "C40"},
               {"series": "R32"}, {"series": "SW1"}]},

    # --- user button on PC13: pull-up up, button down to GND ------------------
    {"anchor": "U1.2",
     "chain": [{"gap_mm": 10.16}, {"shunt_up": "R33"},
               {"gap_mm": 55.88}, {"shunt_down": "SW2"}]},

    # --- status LED off PB2: R31 then D7 to +3V0 -----------------------------
    {"anchor": "U1.20",
     "chain": [{"gap_mm": 22.86}, {"series": "R31"}, {"series": "D7"}]},

    # --- SWD series resistors off the header, toward the MCU ------------------
    {"anchor": "J4.2",  "chain": [{"series": "R20", "gap_mm": 11.43}, {"label": True}]},
    {"anchor": "J4.4",  "chain": [{"series": "R19", "gap_mm": 3.81}, {"label": True}]},
    {"anchor": "J4.6",  "chain": [{"series": "R21", "gap_mm": 3.81}, {"label": True}]},
]

PART_FIELDS = {
    "C40": {"role": "filter"},
    "C39": {"role": "filter"},
}


def main():
    s = json.loads(SPEC.read_text())
    s["draw"] = DRAW
    for p in s["parts"]:
        p.pop("role", None)
        p.pop("mirror", None)
        p.pop("rotation_deg", None)
        for k, v in PART_FIELDS.get(p["ref"], {}).items():
            p[k] = v
    SPEC.write_text(json.dumps(s, indent=1))
    print("wrote", SPEC, "draw entries:", len(DRAW))


if __name__ == "__main__":
    main()
