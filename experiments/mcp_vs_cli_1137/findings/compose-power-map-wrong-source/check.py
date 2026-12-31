"""The top page says where each supply comes from. Here a 5 V plug J1 feeds +5V through a series part, and J3 is a load.
"+5V from J3" is false. The design notes (experiments/hier_compose_719/README.md) promise that a supply whose source the
circuit does not show is listed without one, so no source is right too; so is "from D2, out of VBUS"."""
import json
import re

TITLE = "compose_sheets: the power map names a load connector as the source of a supply behind a diode or a fuse"
C0603, PINS = "Capacitor_SMD:C_0603_1608Metric", "Connector_PinHeader_2.54mm:PinHeader_1x0{}_P2.54mm_Vertical"
DIODE = ("D2", "B5819W", "Device:D_Schottky", "Diode_SMD:D_SOD-123", "2", "1")  # anode 2, cathode 1
FUSE = ("F1", "500mA", "Device:Fuse", "Fuse:Fuse_1206_3216Metric", "1", "2")


def circuit(series):
    """J1 -> `series` -> +5V (regulator, C1, load J3) -> +3V3. Without `series`, J1 is on +5V itself."""
    def part(ref, value, symbol, footprint, **more):
        return {"ref": ref, "value": value, "symbol": symbol, "footprint": footprint, **more}
    parts = [part("J1", "5 V input", "Connector_Generic:Conn_01x02", PINS.format(2)),
             part("U1", "AP2112K-3.3", "Regulator_Linear:AP2112K-3.3", "Package_TO_SOT_SMD:SOT-23-5",
                  no_connect={"4": "NC"}),
             part("C1", "1uF", "Device:C", C0603), part("C2", "1uF", "Device:C", C0603),
             part("J3", "Load", "Connector_Generic:Conn_01x03", PINS.format(3))]
    nets = {"+3V3": "U1.5 C2.1 J3.2", "GND": "J1.2 U1.2 C1.2 C2.2 J3.3"}
    if series:
        ref, value, symbol, footprint, a, k = series
        parts.append(part(ref, value, symbol, footprint))
        nets |= {"VBUS": f"J1.1 {ref}.{a}", "+5V": f"{ref}.{k} U1.1 U1.3 C1.1 J3.1"}
    else:
        nets |= {"+5V": "J1.1 U1.1 U1.3 C1.1", "+3V3": "U1.5 C2.1 J3.1 J3.2"}
    return {"parts": parts, "nets": [{"name": n, "nodes": [x.split(".") for x in on.split()]} for n, on in nets.items()]}


def judge(run, series_of):
    """False: +5V (or VBUS, which the input plug alone feeds) is said to come from a part that it feeds."""
    rows, wrong = {}, []
    for name, series in series_of.items():
        path, out = run.tmp / f"{name}.json", run.tmp / name
        path.write_text(json.dumps(circuit(series)))
        got = run.tool("compose_sheets", {"spec_path": str(path), "out_dir": str(out), "project_name": "x",
                                          "effort": "preview"})
        if not got.get("ok"):
            raise RuntimeError(f"not drawn: {got}"[:1500])
        texts = re.findall(r'\(text "((?:[^"\\]|\\.)*)"', (out / "x.kicad_sch").read_text(encoding="utf-8"))
        lines = [" ".join(t.split()) for t in texts if re.match(r"\s*(\+5V|\+3V3|VBUS)\b", t)]
        rows[name] = lines
        for line in lines:
            who = re.match(r"(\S+?) from ([^:]*):", line)
            fed = {"+5V": {"J3"}, "VBUS": {"J3", series[0]} if series else {"J3"}}.get(who[1], set()) if who else set()
            if who and fed & set(re.findall(r"[A-Z]+\d+", who[2])):
                wrong.append(f"{name}: {line}")
        for true in ("+3V3 from U1", *(() if series else ("+5V from J1",))):  # an empty map is no repair
            if not any(line.startswith(true) for line in lines):
                wrong.append(f"{name}: does not say {true!r}")
    return {"fixed": not wrong, "measured": {"wrong": wrong, "map": rows},
            "want": "+5V from the series part, from VBUS or without a source, not from the load J3; "
                    "VBUS from J1 or without a source; +3V3 still from U1"}


def check(run):
    return judge(run, {"diode": DIODE, "fuse": FUSE})


def control(run):
    """The input plug directly on +5V: the map names it."""
    return judge(run, {"direct": None})
