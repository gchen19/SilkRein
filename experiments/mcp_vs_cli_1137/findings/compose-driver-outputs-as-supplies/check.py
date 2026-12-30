"""The four outputs of a DRV8833 motor driver go to two screw terminals. They are switched signals to a motor: a reader
must see wires or names, never the supply arrow of `power:VCC`. KiCad's symbol calls those pins `power_out`."""
import json
import re

TITLE = "compose_sheets: the outputs of a motor driver are drawn as supply symbols and listed as supplies"
PINS = "Connector_PinHeader_2.54mm:PinHeader_1x0{}_P2.54mm_Vertical"


def part(ref, value, symbol, footprint):
    return {"ref": ref, "value": value, "symbol": symbol, "footprint": footprint}


def plug(ref, value, n):
    return part(ref, value, f"Connector_Generic:Conn_01x0{n}", PINS.format(n))


def two(ref, value):
    kind = "Capacitor_SMD:C" if ref[0] == "C" else "Resistor_SMD:R"
    return part(ref, value, f"Device:{ref[0]}", f"{kind}_0603_1608Metric")


def spec_of(parts, nets, style):
    return {"parts": parts, "nets": [
        {"name": n, "nodes": [x.split(".") for x in on.split()],
         **({"net_style": style} if style and n.startswith("MOT") else {})} for n, on in nets.items()]}


def drv8833(style=None):
    parts = [part("U2", "DRV8833PWP", "Driver_Motor:DRV8833PWP",
                  "Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3.4x5mm"),
             plug("J1", "Supply", 2), plug("J2", "Motor A", 2), plug("J3", "Motor B", 2), plug("J4", "Control", 6),
             two("C1", "10uF"), two("C12", "10nF"), two("C13", "2.2uF"), two("R3", "0.2"), two("R4", "0.2")]
    return spec_of(parts, {
        "VMOT": "J1.1 U2.12 C1.1 C12.2", "GND": "J1.2 U2.13 U2.17 C1.2 C13.2 R3.2 R4.2", "VCP": "U2.11 C12.1",
        "VINT": "U2.14 C13.1", "AISEN": "U2.3 R3.1", "BISEN": "U2.6 R4.1",
        "MOTA_1": "U2.2 J2.1", "MOTA_2": "U2.4 J2.2", "MOTB_1": "U2.7 J3.1", "MOTB_2": "U2.5 J3.2",
        "AIN1": "U2.16 J4.1", "AIN2": "U2.15 J4.2", "BIN1": "U2.9 J4.3", "BIN2": "U2.10 J4.4",
        "nSLEEP": "U2.1 J4.5", "nFAULT": "U2.8 J4.6"}, style)


def drv8871():
    """Another motor driver; KiCad's symbol calls its two outputs `output`."""
    parts = [part("U2", "DRV8871DDA", "Driver_Motor:DRV8871DDA",
                  "Package_SO:Texas_HTSOP-8-1EP_3.9x4.9mm_P1.27mm_EP2.95x4.9mm_Mask2.4x3.1mm_ThermalVias"),
             plug("J1", "Supply", 2), plug("J2", "Motor", 2), plug("J4", "Control", 2), two("C1", "10uF"),
             two("R3", "30k")]
    return spec_of(parts, {"VMOT": "J1.1 U2.5 C1.1", "GND": "J1.2 U2.1 U2.7 U2.9 C1.2 R3.2", "ILIM": "U2.4 R3.1",
                           "MOTA_1": "U2.6 J2.1", "MOTA_2": "U2.8 J2.2", "IN1": "U2.3 J4.1", "IN2": "U2.2 J4.2"}, None)


def supplies(folder):
    """The names under the supply symbols of all pages (PWR_FLAG is no supply symbol)."""
    out = []
    for f in sorted(folder.glob("*.kicad_sch")):
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r'\(lib_id "power:(?!PWR_FLAG)[^"]*"\)', text):
            out.append(re.search(r'\(property "Value" "([^"]*)"', text[m.end():])[1])
    return out


def judge(run, specs):
    rows = {}
    for name, spec in specs.items():
        path, out = run.tmp / f"{name}.json", run.tmp / name
        path.write_text(json.dumps(spec))
        got = run.tool("compose_sheets", {"spec_path": str(path), "out_dir": str(out), "project_name": "x",
                                          "effort": "preview"})
        if not got.get("ok"):
            raise RuntimeError(f"not drawn: {got}"[:1500])
        shown = supplies(out)
        said = re.findall(r'\(text "\s*(MOT\w+)[^"]*"', (out / "x.kicad_sch").read_text(encoding="utf-8"))
        rows[name] = {"supply_symbols": len(shown), "of_motor_outputs": sum(v.startswith("MOT") for v in shown),
                      "motor_outputs_in_power_map": len(said), "vmot_is_a_supply": "VMOT" in shown}
    bad = sum(r["of_motor_outputs"] + r["motor_outputs_in_power_map"] for r in rows.values())
    return {"fixed": bad == 0 and all(r["vmot_is_a_supply"] for r in rows.values()), "measured": rows,
            "want": "no supply symbol on MOTA_1, MOTA_2, MOTB_1, MOTB_2, and none of them in the power map; VMOT, the real supply, keeps its symbol"}


def check(run):
    return judge(run, {"plain": drv8833(), "net_style_local": drv8833("local")})


def control(run):
    return judge(run, {"drv8871": drv8871()})
