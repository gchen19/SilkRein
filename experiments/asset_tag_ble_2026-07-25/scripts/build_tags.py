#!/usr/bin/env python
"""BLE asset tag — two antenna variants on one radio module.

Variant A ("int"): u-blox ANNA-B112 using its INTEGRATED (in-SiP) antenna.
    Per ANNA-B112 System Integration Manual UBX-18009821 Table 12,
    "integrated antenna, module placed in the corner of the PCB":
        pin 1 ANT_PCB  -> GND pattern
        pin 2 ANT_GND1 -> NC
        pin 3 ANT_GND2 -> NC
        pin 5 ANT_INT  -> pin 6 ANT   (short, nothing else on the net)
        pin 6 ANT      -> pin 5 ANT_INT
    No RF components on the carrier at all.

Variant B ("pcb"): same module, internal antenna BYPASSED, carrier provides a
    2.4 GHz PCB antenna (TI SWRA117D meandered monopole reference design).
    Table 12, "external antenna" column:
        pin 1 ANT_PCB  -> GND
        pin 2 ANT_GND1 -> GND
        pin 3 ANT_GND2 -> GND
        pin 5 ANT_INT  -> GND
        pin 6 ANT      -> 50 ohm line -> pi matching network -> antenna feed
    The pi placeholder (shunt / series / shunt) is what UBX-18009821 sec 1.10.2
    explicitly recommends for re-tuning the antenna in its final form factor.

Both boards: CR2032 coin cell (back side), piezo sounder on a low-side FET
driven by a PWM-capable GPIO, three indicator LEDs, SWD header, user button.
LFCLK runs off the nRF52's internal RC (see the LFXO note in common_parts).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# Experiment root = the parent of build/. Scripts live in build/, CAD in lib/,
# emitted projects in boards/. Both KICAD_* overrides PREPEND to the stock roots,
# so the KiCad libraries still resolve.
SC = Path(__file__).resolve().parent.parent
os.environ["KICAD_SYMBOL_DIR"] = str(SC / "lib")
os.environ["KICAD_FOOTPRINT_DIR"] = str(SC / "lib")

# --- pin the kicad_mcp checkout ------------------------------------------
# The shared venv installs kicad_mcp editable, and its finder resolves the
# package to whichever SIBLING CHECKOUT it was last installed from — observed
# here silently importing /home/user/SilkRoute/kicad_mcp and reporting
# `build_project() got an unexpected keyword argument 'pour_thermal'` because
# that tree predates SR-495. PYTHONPATH does NOT beat the editable finder; only
# sys.path[0] does. So insert the intended tree at position 0 BEFORE anything
# imports kicad_mcp. Override with KICAD_MCP_CHECKOUT=<repo>/kicad_mcp.
_CHECKOUT = Path(os.environ.get(
    "KICAD_MCP_CHECKOUT", "/home/user/SilkRoute/.wt-assettag/kicad_mcp"))
if (_CHECKOUT / "kicad_mcp" / "__init__.py").is_file():
    sys.path.insert(0, str(_CHECKOUT))
else:  # fall back to the primary checkout, but say so rather than drifting
    print(f"[build_tags] WARNING: {_CHECKOUT} is not a kicad_mcp checkout; "
          f"falling back to whatever the venv resolves", file=sys.stderr)

# --- part identity ---------------------------------------------------------
MOD_FP = "C2931350:C2931350"                     # ANNA-B112 land pattern (LCSC/EasyEDA)
MOD_SYM = "AssetTag:ANNA-B112-00B"               # 52-pin symbol, verified vs datasheet Table 7
ANT_FP = "RF_Antenna:Texas_SWRA117D_2.4GHz_Left"  # TI 2.4 GHz meander, feed on the right
BUZZ_FP = "Buzzer_Beeper:Buzzer_Murata_PKMCS0909E"
BATT_FP = "Battery:BatteryHolder_Keystone_3002_1x2032"
SW_FP = "Button_Switch_SMD:SW_SPST_PTS810"
# SMD (not through-hole) so no drills pass into the back-side coin-cell region.
HDR_FP = "Connector_PinHeader_1.27mm:PinHeader_1x05_P1.27mm_Vertical_SMD_Pin1Right"
FET_FP = "Package_TO_SOT_SMD:SOT-23"

# ANNA-B112 GND pins (datasheet Table 7 open-CPU pinout + EGP 49-52).
MOD_GND_PINS = [4, 7, 8, 10, 11, 32, 33, 41, 42, 43, 44, 46, 47, 48, 49, 50, 51, 52]


# --- sheet partition ------------------------------------------------------
# Author-controlled sheets instead of the auto-splitter. Per CLAUDE.md a spec
# where every part declares a sheet is never auto-split, so this is the layout
# the emitter uses. The auto-splitter had produced 3-4 crowded sheets with the
# 52-pin module's 18 GND pins fanning across them; grouping by function keeps
# each sheet small enough to read.
SHEET = {
    "U1": "radio", "BT1": "radio", "C1": "radio", "C2": "radio",
    "R1": "debug", "J1": "debug",
    "SW1": "ui", "D1": "ui", "D2": "ui", "D3": "ui",
    "R5": "ui", "R6": "ui", "R7": "ui",
    "BZ1": "buzzer", "Q1": "buzzer", "R3": "buzzer", "R4": "buzzer",
    "C10": "rf", "L1": "rf", "C11": "rf", "E1": "rf",
}


def common_parts(variant: str) -> list[dict]:
    """Parts shared by both boards. ``pcb_at_mm`` is the board floorplan;
    ``at_mm`` seeds the schematic placer."""
    p: list[dict] = []

    # --- radio module ------------------------------------------------------
    # Variant A: module hard into the top-left board corner so the in-SiP
    # antenna sits at the corner (UBX-18009821 sec 3.2.1: "advisable to place
    # the ANNA-B112 module so that the internal antenna is in the corner").
    # Variant B: module inboard, ANT pin (left edge) facing the PCB antenna.
    mod_xy = (6.0, 6.0) if variant == "int" else (30.0, 8.0)
    p.append({
        "ref": "U1", "value": "ANNA-B112", "footprint": MOD_FP, "symbol": MOD_SYM,
        "subsystem": "radio", "role": "mcu", "at_mm": [127.0, 101.6],
        "pcb_at_mm": list(mod_xy),
        "properties": {"Manufacturer": "u-blox", "MPN": "ANNA-B112-00B", "LCSC": "C2931350"},
        "purpose": ("nRF52832 BLE SiP, pre-certified module. "
                    + ("Internal (in-SiP) antenna: ANT shorted to ANT_INT, module in PCB corner."
                       if variant == "int" else
                       "Internal antenna bypassed (ANT_INT to GND); ANT drives a carrier PCB antenna.")),
    })

    # --- power -------------------------------------------------------------
    p.append({"ref": "BT1", "value": "CR2032", "footprint": BATT_FP, "symbol": "Device:Battery_Cell",
              "subsystem": "power", "role": "connector", "layer": "B.Cu",
              "at_mm": [95.0, 101.6], "pcb_at_mm": [18.0, 13.0], "pcb_rotation_deg": 0.0,
              "purpose": "Coin cell on the BACK side so the top side is free for RF + parts."})
    p.append({"ref": "C1", "value": "100n", "footprint": "0402", "subsystem": "power",
              "role": "decoupling", "decouples": "U1", "at_mm": [118.0, 92.0],
              "pcb_at_mm": [11.5, 3.0] if variant == "int" else [35.5, 5.0]})
    p.append({"ref": "C2", "value": "4u7", "footprint": "0805", "subsystem": "power",
              "role": "decoupling", "at_mm": [112.0, 92.0],
              "pcb_at_mm": [11.5, 6.0] if variant == "int" else [35.5, 8.0]})

    # --- 32.768 kHz LFXO: REMOVED, see below -------------------------------
    #
    # A 32.768 kHz crystal on XL1/XL2 is the better engineering choice here
    # (ANNA-B112 datasheet Table 3: external crystal 300 nA vs internal RC
    # 620 nA + recalibration every 8 s, and sleep current dominates a coin-cell
    # tag's life). It is NOT used because the schematic emitter cannot wire one
    # correctly: any `Device:Crystal*` symbol — whose two pins are COLLINEAR AND
    # HORIZONTAL — gets a single wire drawn straight from pin 1 to pin 2 through
    # the body, which bonds XL1 and XL2 into one net. KiCad ERC confirms:
    #
    #   "Both XL1 and XL2 are attached to the same items; XL1 will be used in
    #    the netlist"                                    (multiple_net_names)
    #
    # i.e. the crystal ships SHORTED. Reproduced in a 4-part spec, in every
    # rotation, with and without load caps, and on Crystal_GND24 too; the same
    # topology with a vertical-pin `Device:R` is fine. `rotation_deg` cannot work
    # around it because the schematic emitter ignores that field.
    #
    # So this build runs the nRF52832 on its internal RC LFCLK and eats the
    # ~320 nA penalty. Restore the crystal once the emitter is fixed — the nets
    # (XL1 = U1.17, XL2 = U1.18) are the only change needed.

    # --- reset + SWD -------------------------------------------------------
    p.append({"ref": "R1", "value": "10K", "footprint": "0402", "subsystem": "debug",
              "at_mm": [112.0, 112.0],
              "pcb_at_mm": [3.0, 11.0] if variant == "int" else [27.0, 14.0]})
    p.append({"ref": "J1", "value": "SWD", "footprint": HDR_FP,
              "symbol": "Connector_Generic:Conn_01x05", "subsystem": "debug", "role": "connector",
              "at_mm": [100.0, 112.0], "pcb_at_mm": [33.0, 22.0] if variant == "int" else [46.0, 22.0],
              "purpose": "SWD + power: 1=VCC 2=SWDIO 3=SWDCLK 4=RESET_N 5=GND."})

    # --- user button (nRF internal pull-up; no external R needed) ----------
    p.append({"ref": "SW1", "value": "SW_Push", "footprint": SW_FP, "symbol": "Switch:SW_Push",
              "subsystem": "ui", "at_mm": [150.0, 112.0],
              "pcb_at_mm": [4.0, 22.0] if variant == "int" else [27.0, 22.0]})

    # --- piezo sounder, low-side N-FET, PWM driven ------------------------
    p.append({"ref": "BZ1", "value": "PKMCS0909E", "footprint": BUZZ_FP, "symbol": "Device:Buzzer",
              "subsystem": "buzzer", "at_mm": [112.0, 124.0],
              "pcb_at_mm": [30.0, 12.0] if variant == "int" else [12.0, 20.0],
              "purpose": "Murata piezo sounder; PWM the gate at its ~4 kHz resonance for max SPL."})
    p.append({"ref": "Q1", "value": "2N7002", "footprint": FET_FP, "symbol": "Transistor_FET:Q_NMOS_GSD",
              "subsystem": "buzzer", "at_mm": [124.0, 124.0],
              "pcb_at_mm": [22.0, 20.0] if variant == "int" else [22.0, 20.0],
              "purpose": "Low-side switch for the sounder: SOT-23 1=G 2=S 3=D."})
    p.append({"ref": "R3", "value": "100R", "footprint": "0402", "subsystem": "buzzer",
              "at_mm": [131.0, 124.0], "pcb_at_mm": [26.0, 18.5] if variant == "int" else [26.0, 18.5]})
    p.append({"ref": "R4", "value": "100K", "footprint": "0402", "subsystem": "buzzer",
              "at_mm": [131.0, 130.0], "pcb_at_mm": [26.0, 21.5] if variant == "int" else [26.0, 21.5]})

    # --- indicator LEDs ----------------------------------------------------
    led_xy = {"int": [(9.0, 24.0), (13.0, 24.0), (17.0, 24.0)],
              "pcb": (lambda: [(32.0, 24.0), (36.0, 24.0), (40.0, 24.0)])()}
    res_xy = {"int": [(9.0, 20.5), (13.0, 20.5), (17.0, 20.5)],
              "pcb": [(32.0, 20.5), (36.0, 20.5), (40.0, 20.5)]}
    for i, (ref, colour, sy) in enumerate([("D1", "RED", 138.0), ("D2", "GREEN", 144.0), ("D3", "BLUE", 150.0)]):
        p.append({"ref": ref, "value": colour, "footprint": "0603", "symbol": "Device:LED",
                  "subsystem": "ui", "at_mm": [sy, 124.0],
                  "pcb_at_mm": list(led_xy[variant][i])})
    for i, ref in enumerate(["R5", "R6", "R7"]):
        p.append({"ref": ref, "value": "1K", "footprint": "0402", "subsystem": "ui",
                  "at_mm": [138.0 + 6 * i, 118.0], "pcb_at_mm": list(res_xy[variant][i])})

    # --- variant B only: pi matching placeholder + PCB antenna ------------
    if variant == "pcb":
        p.append({"ref": "C10", "value": "DNP", "footprint": "0402", "subsystem": "rf",
                  "dnp": True, "at_mm": [106.0, 101.6], "pcb_at_mm": [25.0, 8.0],
                  "purpose": "pi-network shunt, module side. DNP; stuff during antenna tuning."})
        p.append({"ref": "L1", "value": "0R", "footprint": "0402", "symbol": "Device:L",
                  "subsystem": "rf", "at_mm": [100.0, 101.6], "pcb_at_mm": [22.0, 8.0],
                  "purpose": "pi-network series element. 0 ohm jumper nominal; swap for an inductor when tuning."})
        p.append({"ref": "C11", "value": "DNP", "footprint": "0402", "subsystem": "rf",
                  "dnp": True, "at_mm": [94.0, 101.6], "pcb_at_mm": [19.0, 8.0],
                  "purpose": "pi-network shunt, antenna side. DNP; stuff during antenna tuning."})
        # Antenna_Shield, not Antenna: pin 1 = feed, pin 2 = Shield/GND, matching
        # the TI footprint's 2 pads (feed + ground reference).
        p.append({"ref": "E1", "value": "SWRA117D", "footprint": ANT_FP, "symbol": "Device:Antenna_Shield",
                  "subsystem": "rf", "at_mm": [86.0, 101.6], "pcb_at_mm": [16.5, 8.0],
                  "purpose": ("TI SWRA117D 2.4 GHz meandered monopole, zero-BOM-cost copper. "
                              "Needs all-layer ground clearance under and around it.")})
    # Assign every part to its functional sheet (see SHEET above).
    for part in p:
        part["sheet"] = SHEET.get(part["ref"], "radio")
    return p


def common_nets(variant: str) -> list[dict]:
    gnd = [["BT1", "2"]] + [["U1", str(n)] for n in MOD_GND_PINS] + [
        ["C1", "2"], ["C2", "2"],
        ["Q1", "2"], ["R4", "2"],
        ["D1", "1"], ["D2", "1"], ["D3", "1"],
        ["SW1", "2"], ["J1", "5"],
    ]
    nets = [
        {"name": "+3V0", "nodes": [["BT1", "1"], ["U1", "9"], ["C1", "1"], ["C2", "1"],
                                   ["R1", "2"], ["BZ1", "1"], ["J1", "1"]]},
        {"name": "RESET_N", "nodes": [["U1", "12"], ["R1", "1"], ["J1", "4"]]},
        {"name": "SWDIO", "nodes": [["U1", "40"], ["J1", "2"]]},
        {"name": "SWDCLK", "nodes": [["U1", "39"], ["J1", "3"]]},
        # buzzer: GPIO_13 (P0.14, full-drive) -> gate
        {"name": "BUZZ_PWM", "nodes": [["U1", "13"], ["R3", "1"]]},
        {"name": "BUZZ_GATE", "nodes": [["R3", "2"], ["Q1", "1"], ["R4", "1"]]},
        {"name": "BUZZ_DRV", "nodes": [["Q1", "3"], ["BZ1", "2"]]},
        # LEDs on full-drive GPIOs
        {"name": "LED_R", "nodes": [["U1", "14"], ["R5", "1"]]},
        {"name": "LED_R_A", "nodes": [["R5", "2"], ["D1", "2"]]},
        {"name": "LED_G", "nodes": [["U1", "15"], ["R6", "1"]]},
        {"name": "LED_G_A", "nodes": [["R6", "2"], ["D2", "2"]]},
        {"name": "LED_B", "nodes": [["U1", "34"], ["R7", "1"]]},
        {"name": "LED_B_A", "nodes": [["R7", "2"], ["D3", "2"]]},
        {"name": "BTN", "nodes": [["U1", "29"], ["SW1", "1"]]},
    ]

    if variant == "int":
        # Table 12, integrated antenna / module in corner:
        #   ANT_INT (5) <-> ANT (6) short, nothing else on the net;
        #   ANT_PCB (1) -> GND pattern; ANT_GND1/2 (2,3) -> NC.
        nets.append({"name": "ANT_FEED", "nodes": [["U1", "5"], ["U1", "6"]]})
        gnd.append(["U1", "1"])
    else:
        # Table 12, external antenna: ANT_PCB/ANT_GND1/ANT_GND2/ANT_INT all GND.
        gnd += [["U1", "1"], ["U1", "2"], ["U1", "3"], ["U1", "5"]]
        nets += [
            {"name": "RF_FEED", "nodes": [["U1", "6"], ["C10", "1"], ["L1", "1"]]},
            {"name": "RF_ANT", "nodes": [["L1", "2"], ["C11", "1"], ["E1", "1"]]},
        ]
        gnd += [["C10", "2"], ["C11", "2"], ["E1", "2"]]

    nets.insert(1, {"name": "GND", "nodes": gnd})
    return nets


def board_cfg(variant: str) -> dict:
    if variant == "int":
        return {
            "layers": 2, "fab_profile": "jlcpcb_2layer",
            "size_mm": [36.0, 26.0], "origin_mm": [0.0, 0.0],
            "mounting_holes": [{"at_mm": [33.0, 3.0], "diameter_mm": 2.2}],
            "design_rules": {"default_track_width_mm": 0.25},
        }
    # Variant B is wider: the antenna plus its mandatory ground clearance is
    # pure extra board area that variant A does not pay for.
    #
    # RF feed sizing (this is load-bearing, not a default): the ANT pad -> pi ->
    # antenna run is ~16 mm, and at 2.45 GHz in FR4 (lambda ~57 mm) that is about
    # a QUARTER WAVE -- far too long to hand-wave, so it must be a real 50 ohm
    # line. On a 1.6 mm 2-layer board 50 ohm microstrip needs w = 2.75 mm, which
    # is absurd against a 0.65 mm-pitch module pad. Asking for 50 ohm at 0.4 mm
    # instead makes the controlled-impedance solver back-off the dielectric to a
    # 0.24 mm core => 0.31 mm total board, thinner than rigid FR4 can be built.
    # So: pin a real 0.6 mm 2-layer board (a standard, cheap tag thickness) and
    # take the width that stackup actually gives -- 0.90 mm.
    return {
        "layers": 2, "fab_profile": "jlcpcb_2layer",
        "size_mm": [50.0, 26.0], "origin_mm": [0.0, 0.0],
        "target_thickness_mm": 0.6,
        "mounting_holes": [{"at_mm": [47.0, 3.0], "diameter_mm": 2.2}],
        "design_rules": {"default_track_width_mm": 0.25},
        "controlled_impedance": True,
        "impedance_targets": [{"net": "RF_FEED", "z0": 50, "width_mm": 0.90},
                              {"net": "RF_ANT", "z0": 50, "width_mm": 0.90}],
    }


def spec_for(variant: str) -> dict:
    return {
        "_comment": f"BLE asset tag, antenna variant={variant}",
        "parts": common_parts(variant),
        "nets": common_nets(variant),
        "board": board_cfg(variant),
    }


def main() -> int:
    from kicad_mcp.server import build_project

    out_root = SC / "out"
    results = {}
    for variant, name in (("int", "tag_int_antenna"), ("pcb", "tag_pcb_antenna")):
        spec = spec_for(variant)
        (SC / f"{name}.spec.json").write_text(json.dumps(spec, indent=2))
        od = out_root / name
        od.mkdir(parents=True, exist_ok=True)
        try:
            r = build_project(spec=spec, out_dir=str(od), project_name=name)
            results[name] = {k: v for k, v in r.items() if k not in ("spec",)}
            print(f"== {name}: ok={r.get('ok')}")
            for k in ("sch_path", "pcb_path", "pro_path"):
                if r.get(k):
                    print(f"   {k}: {r[k]}")
            for w in (r.get("warnings") or [])[:12]:
                print(f"   WARN {w}")
            for key in ("lethal_wire_on_pin", "lethal_visual_short", "lethal_wire_on_body"):
                v = r.get(key)
                if v:
                    tot = v.get("total") if isinstance(v, dict) else len(v)
                    print(f"   {key}: {tot}")
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"== {name}: FAILED {type(e).__name__}: {e}")
            results[name] = {"error": f"{type(e).__name__}: {e}"}
    (SC / "build_results.json").write_text(json.dumps(results, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
