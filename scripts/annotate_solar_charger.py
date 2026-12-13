"""Generate the R21 annotation corpus for solar_charger.

Reads both real sheets, enriches each part / net with a ``purpose``
string per the rules captured from the human author, and writes a
single JSON corpus to ``solar_charger/extracted_with_purposes.json``.

Used by:
- 4c-text-3 embedding-model evaluation (Decision #2): the corpus is
  the ground-truth "author's mental model" the model is graded against.
- 4c-text-1 surface-report FP-rate re-run on real prose (was 20% on a
  synthetic 11-sample corpus; we want a number on real annotations).

Does NOT modify the .kicad_sch files — produces a side-car JSON only.
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp import sexpr
from kicad_mcp.authoring.sch_extractor import (
    extract_parts, extract_nets, _parse_lib_symbol_pins,
)

REPO = Path("/Users/user/SilkRoute")
SHEETS = {
    "mcu_touch_display": REPO / "solar_charger" / "mcu_touch_display.kicad_sch",
    "charger_and_usb_pd": REPO / "solar_charger" / "charger_and_usb_pd.kicad_sch",
}
OUT_PATH = REPO / "solar_charger" / "extracted_with_purposes.json"


# --- Per-part purpose annotations from the user's walkthrough ---

# Sheet 1 — mcu_touch_display
# Subsystem name: "MCU + touch display interface, including switched
# 3.0V power to the display controller."
MCU_TOUCH_PURPOSES: dict[str, str] = {
    # Active components
    "U1":  "STM32L451 MCU — main system controller. 3V0-powered; gates "
           "display power via U7 enable.",
    "U7":  "TPS22917 power switch — gates the +3V0_Display rail to the "
           "eInk display controller. MCU-controlled enable so the "
           "display can be powered down between updates.",

    # Display + touch connectors and per-manufacturer support circuit
    # (per author: D1,D2,D3,C28,L4,C27,R1,Q1,R17,C26,C25,C29-34 plus
    # C27/C29 are part of this group, NOT U7 decouplers)
    "J5":  "Connector to eInk display panel.",
    "J6":  "Connector to capacitive touch panel.",
    "Q1":  "Si1308 N-FET — helper transistor that lets the display "
           "controller drive the eInk panel's higher-voltage swings "
           "(controller IC alone can't source the level the panel "
           "needs).",
    "L4":  "47µH inductor — part of eInk display power-recipe support "
           "circuit per panel manufacturer reference design.",
    "D1":  "Schottky diode — part of eInk display power-recipe support "
           "circuit per panel manufacturer reference design.",
    "D2":  "Schottky diode — part of eInk display power-recipe support "
           "circuit per panel manufacturer reference design.",
    "D3":  "Schottky diode — part of eInk display power-recipe support "
           "circuit per panel manufacturer reference design.",
    "R1":  "1k resistor — part of eInk display per-manufacturer support "
           "circuit.",
    "R17": "2.2Ω current-sense / soft-start resistor — part of eInk "
           "display per-manufacturer support circuit.",
    "C25": "1µF cap — part of eInk display per-manufacturer support "
           "circuit (display recipe).",
    "C26": "1µF cap on PREVGH — part of eInk display per-manufacturer "
           "support circuit (display recipe).",
    "C27": "4.7µF cap — part of eInk display per-manufacturer support "
           "circuit (display recipe). Sits on +3V0_Display by topology "
           "but its role is recipe, not generic decoupling.",
    "C28": "4.7µF cap — part of eInk display per-manufacturer support "
           "circuit (display recipe).",
    "C29": "1µF cap — part of eInk display per-manufacturer support "
           "circuit (display recipe). Sits on +3V0_Display by topology "
           "but its role is recipe, not generic decoupling.",
    "C30": "1µF cap — part of eInk display per-manufacturer support "
           "circuit (display recipe).",
    "C31": "1µF cap — part of eInk display per-manufacturer support "
           "circuit (display recipe).",
    "C32": "1µF cap — part of eInk display per-manufacturer support "
           "circuit (display recipe).",
    "C33": "1µF cap — part of eInk display per-manufacturer support "
           "circuit (display recipe).",
    "C34": "1µF cap — part of eInk display per-manufacturer support "
           "circuit (display recipe).",

    # Switched +3V0 bulk decoupling (per heuristic split between U1 and U7)
    "C35": "0.1µF decoupling cap on switched +3V0 — pairs with U1 "
           "(MCU) supply pin to keep the rail stable when the display "
           "load engages.",
    "C36": "0.1µF decoupling cap on switched +3V0 — pairs with U7 "
           "(power switch) to support its output during enable "
           "transient.",
    "C37": "0.1µF decoupling cap on switched +3V0 — pairs with U7 "
           "(power switch) supply pin.",
    "C38": "0.1µF decoupling cap on switched +3V0 — pairs with U7 "
           "(power switch) supply pin.",
    "C39": "1µF decoupling cap on switched +3V0 — pairs with U1 "
           "(MCU) supply pin (bulk).",
    "C40": "0.1µF input filter on the MCU reset (NRST) pin — debounces "
           "the reset switch / suppresses HF noise on the reset line.",

    # Debug connector + termination
    "J4":  "SWD/JTAG debug connector header (DNP — populated only "
           "during board bring-up / firmware development).",
    "R18": "22Ω termination on a debug (J4) signal — reduces ringing "
           "on the SWD line.",
    "R19": "22Ω termination on a debug (J4) signal — reduces ringing.",
    "R20": "22Ω termination on a debug (J4) signal — reduces ringing.",
    "R21": "22Ω termination on a debug (J4) signal — reduces ringing.",

    # USART expose connector + termination
    "J8":  "USART expose connector (DNP — populated for serial "
           "console / external comms during dev).",
    "R34": "22Ω termination on a USART (J8) signal — reduces ringing.",
    "R35": "22Ω termination on a USART (J8) signal — reduces ringing.",
    "R36": "22Ω termination on a USART (J8) signal — reduces ringing.",
    "R37": "22Ω termination on a USART (J8) signal — reduces ringing.",

    # MCU support: pullups, buttons, LED indicator, test points
    "R4":  "1M high-impedance bias on a MCU pin — likely floating-pin "
           "tie-off or sense-line bias.",
    "R10": "10k pullup on a MCU GPIO line.",
    "R26": "10k pullup on a MCU GPIO line.",
    "R32": "22Ω termination resistor on a MCU signal line.",
    "R33": "100k pulldown on a MCU GPIO line.",
    "SW1": "Tactile switch — reset button (manual MCU reset).",
    "SW2": "Tactile switch — wake button (drives a MCU wakeup pin to "
           "exit low-power sleep).",
    "D7":  "Yellow status LED — MCU-driven user indicator.",
    "R31": "470Ω current-limit resistor for D7 (status LED).",
    "TP7": "Test point for board bring-up / probing.",
    "TP8": "Test point for board bring-up / probing.",
}

# Sheet 2 — charger_and_usb_pd
# Subsystem name: "USB-C charging with adaptive solar-MPPT-friendly
# input + LiPo→5V boost + always-on MCU rail."
CHARGER_PURPOSES: dict[str, str] = {
    # ICs
    "U2":  "TPS61235P boost converter — Vsys (LiPo or charger source) → "
           "+5V output rail. Enable gated by U8 NAND (MCU + connector "
           "detect). MCU disables to save power when no downstream "
           "device is present.",
    "U3":  "BQ25622 USB-PD charger IC with adaptive dynamic input "
           "voltage/current adjustment — input regulation pairs with "
           "solar MPPT to track the panel's optimum power point. "
           "Charges LiPo + sources Vsys.",
    "U4":  "MAX38641 always-on buck converter — battery → +3V0 MCU "
           "supply. Stays on whenever the battery has charge so the "
           "MCU keeps its housekeeping rail.",
    "U5":  "TPS25810 USB power load switch — enables high-current USB "
           "charging path to downstream device via J2.",
    "U6":  "TPS2514A USB BCS controller — guarantees high-current "
           "charging when the downstream device doesn't fully "
           "implement USB-C PD negotiation.",
    "U8":  "SN74LVC1G00 single NAND gate — combines MCU control + "
           "U5-derived connector-detect logic to produce U2's enable "
           "signal.",

    # Connectors
    "J1":  "USB-C input receptacle delivering power to U3 (charger).",
    "J2":  "USB-C output receptacle delivering charging power to a "
           "downstream device via U5 load switch.",
    "J3":  "DNP — likely an alternate / dev-only connector footprint.",
    "J7":  "DNP — likely an alternate / dev-only connector footprint.",

    # Inductors
    "L1":  "1µH power inductor for one of the DCDC stages (U2 boost or "
           "U4 buck).",
    "L2":  "1µH power inductor for one of the DCDC stages (U2 boost or "
           "U4 buck).",
    "L3":  "2.2µH power inductor for the U3 charger's switching stage.",

    # Status LEDs
    "D4":  "Red fault LED — driven by charger fault output.",
    "D5":  "Green power-good LED — driven by U5 power-good output.",
    "D6":  "Yellow charge-status LED — driven by U3 charge-status output.",

    # LED current-limit resistors
    "R27": "470Ω current-limit resistor for D4 (fault LED).",
    "R29": "470Ω current-limit resistor for D5 (power-good LED).",
    "R30": "470Ω current-limit resistor for D6 (charge-status LED).",

    # Resistors per IC datasheet — pullups / pulldowns / config straps
    # (author's directive: "all R's are either to current limit the
    # LED's or pulldown/pullup for each component"). I tag each by the
    # IC it most likely supports based on net membership; values are
    # 10K/100K per manufacturer recommendation.
    "R1":  "1k resistor — config / pull on a charger or USB-PD signal.",
    "R2":  "5.23k precision resistor — sets a programmed current/voltage "
           "limit on U3 (BQ25622) per its datasheet.",
    "R3":  "30.1k precision resistor — sets a programmed current/voltage "
           "limit on U3 (BQ25622) per its datasheet.",
    "R5":  "10k pullup/pulldown per IC datasheet recommendation.",
    "R6":  "100k 1% precision divider resistor — sets a regulation point "
           "on one of the DCDC converters.",
    "R7":  "10k pullup/pulldown per IC datasheet recommendation.",
    "R8":  "100k pullup/pulldown per IC datasheet recommendation.",
    "R9":  "100k pullup/pulldown per IC datasheet recommendation.",
    "R11": "100k pullup/pulldown per IC datasheet recommendation.",
    "R12": "50k pullup/pulldown — likely sets a current limit on U5 "
           "(USB load switch).",
    "R13": "10k pullup/pulldown per IC datasheet recommendation.",
    "R14": "5.1k pulldown — USB-C CC1 line termination per USB-PD spec "
           "(advertises the charger as a source).",
    "R15": "5.1k pulldown — USB-C CC2 line termination per USB-PD spec "
           "(advertises the charger as a source).",
    "R16": "1M high-impedance bias resistor on a sense / config line.",
    "R22": "100k pullup/pulldown per IC datasheet recommendation.",
    "R23": "100k pullup/pulldown per IC datasheet recommendation.",
    "R24": "100k pullup/pulldown per IC datasheet recommendation.",
    "R25": "100k pullup/pulldown per IC datasheet recommendation.",
    "R28": "100k pullup/pulldown per IC datasheet recommendation.",

    # Caps — per the auto-association heuristic + user overrides
    # Power-rail decoupling (per-IC):
    "C1":  "1µF input filter cap before U3 — filters raw VBUS from J1 "
           "before it reaches the charger input.",
    "C2":  "10µF decoupling cap on U3's PMID voltage (paralleled with C3).",
    "C3":  "0.1µF decoupling cap on U3's PMID voltage (paralleled with C2).",
    "C4":  "47nF charge-pump cap on U3.",
    "C5":  "4.7µF decoupling cap on U3's REGN (internal regulator) "
           "voltage.",
    "C6":  "10µF decoupling cap on +BATT pairing with U3 (charger).",
    "C7":  "10µF decoupling cap on +VSYS pairing with U3 (charger).",
    "C8":  "10µF decoupling cap on +VSYS pairing with U3 (charger).",
    "C9":  "10µF decoupling cap on +VSYS pairing with U2 (boost).",
    "C10": "1µF decoupling cap on +VSYS pairing with U2 (boost).",
    "C11": "10µF decoupling cap on VBUS pairing with U5 (load switch).",
    "C12": "0.1µF decoupling cap on +5V pairing with U5 (load switch).",
    "C13": "22µF decoupling cap on +5V pairing with U2 (boost).",
    "C14": "22µF decoupling cap on +5V pairing with U2 (boost).",
    "C15": "22µF decoupling cap on +5V pairing with U2 (boost).",
    "C16": "47µF decoupling cap on +5V pairing with U5 (load switch).",
    "C17": "47µF decoupling cap on +5V pairing with U5 (load switch).",
    "C18": "10µF decoupling cap on +5V pairing with U5 (load switch).",
    "C19": "10µF decoupling cap on +3V0 pairing with U5 (load switch).",
    "C20": "22µF decoupling cap on +BATT pairing with U4 (always-on buck).",
    "C21": "22µF decoupling cap on +3V0 pairing with U4 (always-on buck).",
    "C22": "22µF decoupling cap on +3V0 pairing with U4 (always-on buck).",
    "C23": "0.1µF input filter on U4's enable pin.",
    "C24": "0.1µF decoupling cap on VBUS pairing with U6 (BCS controller).",

    # Test points
    "TP1": "Test point for board bring-up / probing.",
    "TP2": "Test point for board bring-up / probing.",
    "TP3": "Test point for board bring-up / probing.",
    "TP4": "Test point for board bring-up / probing.",
    "TP5": "Test point for board bring-up / probing.",
    "TP6": "Test point for board bring-up / probing.",
}

# Subsystem labels for embedding ground truth
SUBSYSTEM_FOR_SHEET: dict[str, str] = {
    "mcu_touch_display": "mcu_touch_display",
    "charger_and_usb_pd": "charger_and_usb_pd",
}


def annotate(sheet_name: str, sheet_path: Path,
             purposes: dict[str, str]) -> dict:
    """Extract sheet, fold in purpose strings + subsystem labels."""
    tree = sexpr.load(sheet_path)
    lib_block = sexpr.first(tree, "lib_symbols")
    lib_pins = _parse_lib_symbol_pins(lib_block) if lib_block is not None else {}
    parts = extract_parts(tree)
    nets = extract_nets(tree, parts, lib_pins)

    annotated_parts = []
    annotated_count = 0
    for p in parts:
        ref = p["ref"]
        record = {
            "ref": ref,
            "value": p["value"],
            "footprint": p["footprint"],
            "lib_id": p["lib_id"],
            "at_mm": list(p["at_mm"]),
            "rotation_deg": p["rotation_deg"],
            "subsystem": SUBSYSTEM_FOR_SHEET[sheet_name],
        }
        if ref in purposes:
            record["purpose"] = purposes[ref]
            annotated_count += 1
        annotated_parts.append(record)

    return {
        "sheet": sheet_name,
        "subsystem": SUBSYSTEM_FOR_SHEET[sheet_name],
        "part_count": len(parts),
        "annotated_count": annotated_count,
        "coverage_pct": round(100 * annotated_count / len(parts), 1) if parts else 0,
        "parts": annotated_parts,
        "nets": nets,
    }


def main() -> None:
    sheets_out = {}
    total_parts = total_annotated = 0
    for sheet_name, sheet_path in SHEETS.items():
        purposes = (MCU_TOUCH_PURPOSES if sheet_name == "mcu_touch_display"
                    else CHARGER_PURPOSES)
        annotated = annotate(sheet_name, sheet_path, purposes)
        sheets_out[sheet_name] = annotated
        total_parts += annotated["part_count"]
        total_annotated += annotated["annotated_count"]
        # Surface unannotated refs so we know what the corpus left out
        annotated_refs = {p["ref"] for p in annotated["parts"] if "purpose" in p}
        all_refs = {p["ref"] for p in annotated["parts"]}
        missing = sorted(all_refs - annotated_refs)
        annotated["missing_purposes"] = missing
        print(
            f"{sheet_name}: {annotated['annotated_count']}/{annotated['part_count']} "
            f"annotated ({annotated['coverage_pct']}%); missing: {missing}"
        )

    corpus = {
        "_meta": {
            "source": "solar_charger/{mcu_touch_display,charger_and_usb_pd}.kicad_sch",
            "purpose": (
                "R21 annotation ground truth for solar_charger. Captured "
                "from a hand-driven walkthrough of the human author's "
                "intent on each part. Used by 4c-text-3 embedding-model "
                "evaluation (Decision #2) and 4c-text-1 surface-report "
                "FP-rate re-run on real prose."
            ),
            "total_parts": total_parts,
            "total_annotated": total_annotated,
            "coverage_pct": round(100 * total_annotated / total_parts, 1)
                            if total_parts else 0,
            "sheets": list(SHEETS.keys()),
            "excluded_sheets": ["eink_touch_display"],  # not referenced
            "excluded_reason": (
                "eink_touch_display.kicad_sch exists in the project dir "
                "but solar_charger.kicad_sch (root) does not reference "
                "it — verified by the author. Excluded from this corpus."
            ),
        },
        "sheets": sheets_out,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(corpus, indent=2))
    print(f"\nWrote corpus → {OUT_PATH}")
    print(f"Total: {total_annotated}/{total_parts} parts annotated "
          f"({corpus['_meta']['coverage_pct']}%)")


if __name__ == "__main__":
    main()
