"""A key of the spec may name something that stands in another block: a capacitor its chip (`decouples`; the
hierarchical-schematic skill offers that for "a part far from what it serves"), one leg of a pair the other leg
(`diff_pair_with`). check_sheets passes both specs, so compose_sheets has to draw every block of them. build_project cuts
a circuit of several sheets with the same function and must not refuse it."""
import json

TITLE = "compose_sheets, build_project: a block or sheet is refused when a key in it names a part or net of another one"
R0603, C0603 = "Resistor_SMD:R_0603_1608Metric", "Capacitor_SMD:C_0603_1608Metric"
PINS = "Connector_PinHeader_2.54mm:PinHeader_1x0{}_P2.54mm_Vertical"


def part(ref, value, symbol, footprint, **more):
    return {"ref": ref, "value": value, "symbol": symbol, "footprint": footprint, **more}


def spec_of(parts, nets, blocks, pair=()):
    return {"parts": parts,
            "nets": [{"name": n, "nodes": [x.split(".") for x in on.split()],
                      **({"diff_pair_with": pair[1]} if pair and n == pair[0] else {})} for n, on in nets.items()],
            "clusters": [{"name": t.lower(), "title": t, "parts": p.split()} for t, p in blocks.items()]}


def decoupler(apart):
    """A 3.3 V regulator and a lamp. C2 serves the regulator's output, U1 pin 5; `apart`: from the lamp's block."""
    return spec_of(
        [part("J1", "5 V in", "Connector_Generic:Conn_01x02", PINS.format(2)),
         part("U1", "AP2112K-3.3", "Regulator_Linear:AP2112K-3.3", "Package_TO_SOT_SMD:SOT-23-5",
              no_connect={"4": "NC"}),
         part("C1", "1uF", "Device:C", C0603), part("C2", "1uF", "Device:C", C0603, decouples="U1.5"),
         part("R1", "1k", "Device:R", R0603), part("D1", "LED", "Device:LED", "LED_SMD:LED_0603_1608Metric")],
        {"+5V": "J1.1 U1.1 U1.3 C1.1", "+3V3": "U1.5 C2.1 R1.1", "LED_A": "R1.2 D1.2",
         "GND": "J1.2 U1.2 C1.2 C2.2 D1.1"},
        {"Regulator": "J1 U1 C1", "Lamp": "R1 D1 C2"} if apart else {"Regulator": "J1 U1 C1 C2", "Lamp": "R1 D1"})


def pair(apart):
    """A CAN transceiver and its plug, CANH declared the pair of CANL. `apart`: a second block has CANH alone, with a
    test resistor to a header."""
    more = "R9 J2"
    return spec_of(
        [part("U1", "SN65HVD230", "Interface_CAN_LIN:SN65HVD230", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"),
         part("J1", "Bus", "Connector_Generic:Conn_01x02", PINS.format(2)),
         part("J3", "Controller", "Connector_Generic:Conn_01x04", PINS.format(4)),
         part("R1", "120", "Device:R", R0603), part("R2", "10k", "Device:R", R0603),
         part("C1", "100nF", "Device:C", C0603), part("R9", "1k", "Device:R", R0603),
         part("J2", "Test", "Connector_Generic:Conn_01x02", PINS.format(2))],
        {"+3V3": "J3.1 U1.3 C1.1", "GND": "J3.2 U1.2 C1.2 R2.2 J2.2", "CAN_TX": "J3.3 U1.1", "CAN_RX": "J3.4 U1.4",
         "CAN_RS": "U1.8 R2.1", "CANH": "U1.7 J1.1 R1.1 R9.1", "CANL": "U1.6 J1.2 R1.2", "TEST": "R9.2 J2.1"},
        {"Transceiver": "U1 J1 J3 R1 R2 C1", "Test point": more} if apart
        else {"Transceiver": f"U1 J1 J3 R1 R2 C1 {more}"}, ("CANH", "CANL"))


def built(run, spec):
    """build_project of the same circuit, with each block a sheet of its own."""
    at = {r: c["name"] for c in spec["clusters"] for r in c["parts"]}
    spec = {"parts": [{**p, "sheet": at[p["ref"]]} for p in spec["parts"]], "nets": spec["nets"]}
    got = run.tool("build_project", {"spec": spec, "out_dir": str(run.tmp / "built"), "project_name": "x",
                                     "build_budget_seconds": 15})
    if "ok" not in got:
        raise RuntimeError(f"no answer: {got}"[:1500])
    return {"ok": got["ok"], "why": None if got["ok"] else str(got.get("reason"))[:300]}


def judge(run, specs):
    rows = {}
    for name, spec in specs.items():
        path = run.tmp / f"{name}.json"
        path.write_text(json.dumps(spec))
        said = run.tool("check_sheets", {"spec_path": str(path)})
        got = run.tool("compose_sheets", {"spec_path": str(path), "out_dir": str(run.tmp / name),
                                          "project_name": "x", "effort": "preview"})
        if "ok" not in said or "ok" not in got:
            raise RuntimeError(f"no answer: {said} {got}"[:1500])
        rows[name] = {"check_sheets_ok": said["ok"], "compose_ok": got["ok"],
                      "not_drawn": got.get("parts_not_drawn") or [],
                      "why": [b.get("why") for s in got.get("sheets") or () for b in s.get("blocks") or ()
                              if b["result"] != "drawn"] or got.get("errors")}
    sheets = built(run, specs["decouples"])
    return {"fixed": all(r["compose_ok"] and not r["not_drawn"] for r in rows.values()) and sheets["ok"],
            "measured": {"build_project": sheets, **rows},
            "want": "every part drawn in both circuits, compose_sheets ok, build_project ok"}


def check(run):
    return judge(run, {"decouples": decoupler(apart=True), "diff_pair_with": pair(apart=True)})


def control(run):
    """The same circuits with the named part or net in the same block."""
    return judge(run, {"decouples": decoupler(apart=False), "diff_pair_with": pair(apart=False)})
