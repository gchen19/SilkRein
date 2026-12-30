"""Two capacitors at a CP2102N, both with `decouples: "U2.6"` (VDD). The sheet should say of each at most once whom it
serves, and no comment should name another pin than the declared one (pin 5 is VIO, on the same net)."""
import collections
import json
import re

TITLE = "compose_sheets: a capacitor with decouples gets two notes, and one can name another pin than declared"
R0603, C0603 = "Resistor_SMD:R_0603_1608Metric", "Capacitor_SMD:C_0603_1608Metric"
PINS = "Connector_PinHeader_2.54mm:PinHeader_1x0{}_P2.54mm_Vertical"


def part(ref, value, symbol, footprint, **more):
    return {"ref": ref, "value": value, "symbol": symbol, "footprint": footprint, **more}


def spec_of(parts, nets):
    return {"parts": parts,
            "nets": [{"name": n, "nodes": [x.split(".") for x in on.split()]} for n, on in nets.items()]}


REGULATOR = [part("J1", "5 V in", "Connector_Generic:Conn_01x02", PINS.format(2)),
             part("U1", "AP2112K-3.3", "Regulator_Linear:AP2112K-3.3", "Package_TO_SOT_SMD:SOT-23-5",
                  no_connect={"4": "NC"}),
             part("C1", "1uF", "Device:C", C0603), part("C2", "1uF", "Device:C", C0603, decouples="U1.5"),
             part("R1", "1k", "Device:R", R0603),
             part("D1", "LED", "Device:LED", "LED_SMD:LED_0603_1608Metric")]


def bridge():
    return {**spec_of(
        [*REGULATOR,
         part("U2", "CP2102N", "Interface_USB:CP2102N-Axx-xQFN24",
              "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm"),
         part("C4", "4.7uF", "Device:C", C0603, decouples="U2.6"),
         part("C5", "100nF", "Device:C", C0603, decouples="U2.6"),
         part("R6", "1k", "Device:R", R0603), part("J2", "UART", "Connector_Generic:Conn_01x03", PINS.format(3))],
        {"+5V": "J1.1 U1.1 U1.3 C1.1", "+3V3": "U1.5 C2.1 R1.1 U2.5 U2.6 U2.7 C4.1 C5.1 R6.1", "LED_A": "R1.2 D1.2",
         "GND": "J1.2 U1.2 C1.2 C2.2 D1.1 U2.2 U2.25 C4.2 C5.2 J2.3", "CP_RST": "R6.2 U2.9", "TXD": "U2.21 J2.1",
         "RXD": "U2.20 J2.2"}),
        "clusters": [{"name": "ldo", "title": "Regulator", "parts": ["J1", "U1", "C1", "C2", "R1", "D1"]},
                     {"name": "br", "title": "Bridge", "parts": ["U2", "C4", "C5", "R6", "J2"]}]}


def lamp():
    """Only C2 has `decouples`, and the sheet says so once."""
    return {**spec_of(REGULATOR, {"+5V": "J1.1 U1.1 U1.3 C1.1", "+3V3": "U1.5 C2.1 R1.1", "LED_A": "R1.2 D1.2",
                                  "GND": "J1.2 U1.2 C1.2 C2.2 D1.1"}),
            "clusters": [{"name": "ldo", "title": "Regulator", "parts": ["J1", "U1", "C1", "C2"]},
                         {"name": "led", "title": "Lamp", "parts": ["R1", "D1"]}]}


def judge(run, spec):
    path, out = run.tmp / "spec.json", run.tmp / "p"
    path.write_text(json.dumps(spec))
    got = run.tool("compose_sheets", {"spec_path": str(path), "out_dir": str(out), "project_name": "x",
                                      "effort": "preview"})
    if not got.get("ok"):
        raise RuntimeError(f"not drawn: {got}"[:1500])
    declared = {p["ref"]: p["decouples"] for p in spec["parts"] if p.get("decouples")}
    notes = [line for f in sorted(out.glob("*.kicad_sch"))
             for t in re.findall(r'\(text "((?:[^"\\]|\\.)*)"', f.read_text(encoding="utf-8"))
             for line in t.split("\\n") if set(re.findall(r"\bC\d+\b", line)) & set(declared)]
    served, other = collections.Counter(), []
    for line in notes:
        pins = {f"{u}.{p}" for u, p in re.findall(r"\b(U\d+)(?:\.| pins? )(\d+)", line)}
        for c in set(re.findall(r"\bC\d+\b", line)) & set(declared):
            if not re.search(r"closest|nearest", line):  # the order in a row is another thing to say
                served[c] += 1
            if pins and declared[c] not in pins:
                other.append(f"{c}: {line!r}, declared {declared[c]}")
    twice = sorted(c for c, n in served.items() if n > 1)
    told = {f"{u}.{p}" for line in notes for u, p in re.findall(r"\b(U\d+)(?:\.| pins? )(\d+)", line)}
    says = sorted(set(declared.values()) & told)  # to write no note at all is no repair
    return {"fixed": bool(says) and not twice and not other,
            "measured": {"told_twice": twice, "other_pin": other, "declared_pins_told": says, "notes": notes},
            "want": "each capacitor told once at most, at the declared pin, and at least one note there"}


def check(run):
    return judge(run, bridge())


def control(run):
    return judge(run, lamp())
