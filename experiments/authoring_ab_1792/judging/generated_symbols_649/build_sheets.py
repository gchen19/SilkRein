"""#649 — the same circuits around each side's GENERATED symbol, for the blind judge.

usage: build_sheets.py <out_dir> SLUG [SLUG ...]      (or --list)

Run once per side with that side's sources first on PYTHONPATH (prepare.sh does it). A circuit is one
of the 14 hand-checked phase_11 application circuits, or one of the four small ones in SMALL around a
saved phase_10b extraction. The primary part's symbol is drawn by that side's
``build_symbol_from_extraction`` from the same pin table, then ``build_project`` draws the sheet with
default settings and no time limit. So the generated symbol is the only input that differs.

FUNCTIONS holds the pin function words for the phase_11 parts, in the vocabulary both sides know (the
one saved extractions use). phase_11 records pin names and numbers only. An exposed pad is given as an
ordinary ground pin to both sides; what each side does when it is missing is not a legibility question.
"""
import json
import os
import sys
import time
from pathlib import Path

DATA = Path(__file__).resolve().parents[4] / "kicad_mcp/tests/datasets"
CHECKPOINTS = DATA / "phase_10b/extraction_checkpoints"

FUNCTIONS = {
    "ams1117_33_sot223": {"GND": "ground", "VOUT": "power_out", "VIN": "power_in"},
    "tlv70033_sot23": {"IN": "power_in", "GND": "ground", "EN": "enable", "NC": "nc", "OUT": "power_out"},
    "lm317_to220": {"ADJ": "analog_io", "OUTPUT": "power_out", "INPUT": "power_in"},
    "lm2662_soic8": {"FC": "digital_io", "CAP+": "analog_io", "GND": "ground", "CAP-": "analog_io",
                     "OUT": "power_out", "LV": "analog_io", "OSC": "clock", "V+": "power_in"},
    "mcp73831_sot23": {"STAT": "digital_io", "VSS": "ground", "VBAT": "power_out", "VDD": "power_in",
                       "PROG": "analog_io"},
    "mt3608_sot23": {"SW": "power_out", "GND": "ground", "FB": "analog_io", "EN": "enable",
                     "IN": "power_in", "NC": "nc"},
    "tps62840_sot563": {"GND": "ground", "VIN": "power_in", "MODE": "digital_io", "EN": "enable",
                        "VSET": "analog_io", "STOP": "digital_io", "SW": "power_out", "VOS": "analog_io"},
    "tps61235p_qfn": {"PGND": "ground", "SW": "power_out", "VIN": "power_in", "CC": "analog_io",
                      "AGND": "ground", "FB": "analog_io", "EN": "enable", "INACT": "digital_io",
                      "VOUT": "power_out"},
    "lmr33630_hsoic8": {"PGND": "ground", "VIN": "power_in", "EN": "enable", "PG": "digital_io",
                        "FB": "analog_io", "VCC": "power_out", "BOOT": "analog_io", "SW": "power_out",
                        "AGND": "ground"},
    "tps63020_qfn": {"VINA": "power_in", "GND": "ground", "FB": "analog_io", "VOUT": "power_out",
                     "L2": "analog_io", "L1": "analog_io", "VIN": "power_in", "EN": "enable",
                     "PS/SYNC": "digital_io", "PG": "digital_io", "PGND": "ground"},
    "bq24074_vqfn16": {"TS": "analog_io", "BAT": "power_out", "CE": "digital_io", "EN2": "digital_io",
                       "EN1": "digital_io", "PGOOD": "digital_io", "VSS": "ground", "CHG": "digital_io",
                       "OUT": "power_out", "ILIM": "analog_io", "IN": "power_in", "TMR": "analog_io",
                       "ITERM": "analog_io", "ISET": "analog_io", "PAD": "ground"},
    "tps61088_qfn20": {"VCC": "power_out", "EN": "enable", "FSW": "analog_io", "SW": "power_out",
                       "BOOT": "analog_io", "VIN": "power_in", "SS": "analog_io", "NC": "nc",
                       "MODE": "digital_io", "VOUT": "power_out", "FB": "analog_io", "COMP": "analog_io",
                       "ILIM": "analog_io", "AGND": "ground", "PGND": "ground"},
    "tps54331_soic8": {"BOOT": "analog_io", "VIN": "power_in", "EN": "enable", "SS": "analog_io",
                       "VSENSE": "analog_io", "COMP": "analog_io", "GND": "ground", "PH": "power_out"},
    "tps65263_qfn32": {
        "SDA": "digital_io", "SCL": "clock", "AGND": "ground", "VIN": "power_in", "V7V": "power_out",
        "PAD": "ground",
        **{f"{stem}{n}": word for n in "123" for stem, word in {
            "EN": "enable", "VOUT": "analog_io", "FB": "analog_io", "COMP": "analog_io",
            "SS": "analog_io", "BST": "analog_io", "LX": "power_out", "PGND": "ground",
            "PVIN": "power_in"}.items()}},
}

R, C, D_, LED = "resistor", "capacitor", "diode", "led"
#: slug -> (checkpoint, package, passives {ref: (type, value)}, nets {name: "REF.PIN ..."})
SMALL = {
    "lm358_amp": ("LM358_SOIC8", "SOIC-8", {
        "R1": (R, "10k"), "R2": (R, "90.9k"), "R3": (R, "100k"), "R4": (R, "100k"), "C1": (C, "100nF"),
        "C2": (C, "1uF"), "R5": (R, "100")}, {
        "VCC": "U1.8 C1.1 R3.1", "GND": "U1.4 C1.2 R1.2 R4.2 C2.2", "SIG_IN": "U1.3 R5.2",
        "SENSOR": "R5.1", "FB": "U1.2 R1.1 R2.2", "AMP_OUT": "U1.1 R2.1",
        "VMID": "U1.5 R3.2 R4.1 C2.1", "VREF": "U1.6 U1.7"}),
    "ne555_blinker": ("NE555_DIP8", "DIP-8", {
        "R1": (R, "10k"), "R2": (R, "68k"), "R3": (R, "470"), "C1": (C, "10uF"), "C2": (C, "10nF"),
        "C3": (C, "100nF"), "D1": (LED, "LED")}, {
        "VCC": "U1.8 U1.4 R1.1 C3.1", "GND": "U1.1 C1.2 C2.2 C3.2 D1.1", "DISCH": "U1.7 R1.2 R2.1",
        "TIMING": "U1.2 U1.6 R2.2 C1.1", "CONT": "U1.5 C2.1", "OUT": "U1.3 R3.1", "LED_A": "R3.2 D1.2"}),
    "lvc245_buffer": ("SN74LVC245_TSSOP20", "TSSOP-20", {
        "C1": (C, "100nF"), "R1": (R, "10k"), "R2": (R, "10k")}, {
        "VCC": "U1.20 C1.1 R1.1 R2.1", "GND": "U1.10 C1.2", "DIR": "U1.1 R1.2", "OE_N": "U1.19 R2.2",
        **{f"HOST_D{i}": f"U1.{2 + i}" for i in range(8)},
        **{f"BUS_D{i}": f"U1.{18 - i}" for i in range(8)}}),
    "lm7805_supply": ("LM7805_TO220", "TO-220", {
        "C1": (C, "0.33uF"), "C2": (C, "0.1uF"), "D1": (D_, "1N4001")}, {
        "VIN": "U1.1 C1.1 D1.1", "GND": "U1.2 C1.2 C2.2", "+5V": "U1.3 C2.1 D1.2"}),
}


def _phase11(slug):
    folder = next(DATA.glob(f"phase_11/*/{slug}"))
    return (json.loads((folder / "ground_truth.json").read_text()),
            json.loads((folder / "meta.json").read_text()))


def _phase11_circuit(slug):
    """(circuit, pinmap, package, pin_count, extraction dict) of a phase_11 application circuit."""
    from kicad_mcp.authoring.circuit_to_spec import _thermal_pad_number
    truth, meta = _phase11(slug)
    values = truth.get("recommended_values") or {}
    for part in truth["parts"]:
        part["value"] = part.get("value") or values.get(part["ref"]) or part["type"]
    pinmap, words = truth["primary_part_pinmap"], FUNCTIONS[slug]
    if set(pinmap) != set(words):
        raise SystemExit(f"{slug}: FUNCTIONS and the pin map name different pins")
    pins = []
    for name, numbers in pinmap.items():
        real = _thermal_pad_number(pinmap) if numbers == "pad" else numbers
        pins += [{"number": n.strip(), "name": name, "function": words[name]} for n in real.split(",")]
    for net in truth["nets"]:      # TPS61088 grounds its NC pins; both sides refuse a net on a no_connect pin
        net["nodes"] = [n for n in net["nodes"] if n[0] != truth["primary_part"] or words[n[1]] != "nc"]
    pins.sort(key=lambda p: int(p["number"]))
    package = truth["package"].split(" ")[0]
    extraction = {"part_number": truth["part_number"], "package_family": package,
                  "pin_count": len(pins), "pins": pins, "overall_confidence": "high"}
    return truth, pinmap, truth["package"], meta["pin_count"], extraction


def _small_circuit(slug):
    """The same five things for a circuit of SMALL, wired by pin number."""
    checkpoint, package, passives, nets = SMALL[slug]
    extraction = json.loads((CHECKPOINTS / f"{checkpoint}.extraction.json").read_text())["extraction"]
    # LM7805 only: the extraction read the TO-263 drawing, whose tab is a land; this circuit is the TO-220
    extraction["exposed_pad"] = None
    numbers = {p["number"]: p["number"] for p in extraction["pins"]}
    circuit = {
        "part_number": extraction["part_number"], "primary_part": "U1",
        "parts": [{"ref": "U1", "type": extraction["part_number"], "value": extraction["part_number"]},
                  *({"ref": r, "type": t, "value": v} for r, (t, v) in passives.items())],
        "nets": [{"name": n, "nodes": [node.split(".") for node in nodes.split()]}
                 for n, nodes in nets.items()]}
    return circuit, numbers, package, len(numbers), extraction


def build(slug, out):
    from kicad_mcp.authoring import build_project, circuit_to_spec
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.extraction.models import FootprintExtraction
    from kicad_mcp.extraction.symbol_build import build_symbol_from_extraction
    circuit, pinmap, package, count, raw = (_small_circuit if slug in SMALL else _phase11_circuit)(slug)
    library = out / "symbols" / slug
    library.mkdir(parents=True, exist_ok=True)
    os.environ["KICAD_SYMBOL_DIR"] = str(library)      # searched before the stock libraries
    symbol = build_symbol_from_extraction(
        FootprintExtraction.model_validate(raw), library / "Generated.kicad_sym", ref_prefix="U")
    if not symbol.ok:
        raise SystemExit(f"{slug}: no symbol: {symbol.error}")
    primary = circuit["primary_part"]
    spec, report = circuit_to_spec(circuit, {primary: pinmap}, packages={primary: package},
                                   pin_counts={primary: count})
    if not report.ok:
        raise SystemExit(f"{slug}: unresolved pins {report.unresolved}")
    next(p for p in spec["parts"] if p["ref"] == primary)["symbol"] = f"Generated:{symbol.symbol_name}"
    project, start = out / "projects" / slug, time.monotonic()
    result = build_project(spec, project, project_name=slug)
    seconds = round(time.monotonic() - start)
    erc = KiCadCli().erc(result["files"]["sch"], report_path=project / "erc.json").report or {}
    found = [v for s in erc.get("sheets", []) for v in s.get("violations", [])]
    nets = result.get("netlist_partition") or {}       # a net drawn without its label is not a defect here
    row = {"slug": slug, "parts": len(spec["parts"]), "seconds": seconds,
           "symbol_units": symbol.unit_count, "symbol_pins": symbol.pin_count,
           "erc_errors": sorted(v["type"] for v in found if v["severity"] == "error"),
           "erc_warnings": sorted(v["type"] for v in found if v["severity"] == "warning"),
           "netlist_ok": bool(nets.get("checked")) and not nets["merged"] and not nets["split"],
           "stopped_early": (result.get("lever_selection") or {}).get("stopped_early")}
    (out / f"{slug}.row.json").write_text(json.dumps(row, indent=1) + "\n")
    print(json.dumps(row), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--list"]:
        print("\n".join([*FUNCTIONS, *SMALL]))
    else:
        for one in sys.argv[2:]:
            build(one, Path(sys.argv[1]).resolve())
