"""`diff_pair_with` on one leg is enough (docs/net_constraints.md). A USB pair that runs through an ESD array
(USBLC6-2SC6: pins 1 and 6 are one line, 3 and 4 the other) must be drawn, declared on one leg or on both. A net that is really
paired with two others is still an error."""
import json

TITLE = "compose_sheets: a declared differential pair through an ESD array is refused as a contradiction"


def circuit(declared, array=True):
    """USB-C plug, ESD array (or none), 4-pin header. `declared`: {net: its diff_pair_with}."""
    def part(ref, value, symbol, footprint, **more):
        return {"ref": ref, "value": value, "symbol": symbol, "footprint": footprint, **more}
    r, c = "Resistor_SMD:R_0603_1608Metric", "Capacitor_SMD:C_0603_1608Metric"
    parts = [part("J1", "USB-C", "Connector:USB_C_Receptacle_USB2.0_16P",
                  "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", no_connect={"A8": "SBU1", "B8": "SBU2"}),
             part("R1", "5.1k", "Device:R", r), part("R2", "5.1k", "Device:R", r), part("C1", "1uF", "Device:C", c),
             part("J2", "Host", "Connector_Generic:Conn_01x04",
                  "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical")]
    esd = {"VBUS": " D1.5", "GND": " D1.2", "USB_DP": " D1.1 D1.6", "USB_DN": " D1.3 D1.4"} if array else {}
    if array:
        parts.append(part("D1", "USBLC6-2SC6", "Power_Protection:USBLC6-2SC6", "Package_TO_SOT_SMD:SOT-23-6"))
    nets = {"VBUS": "J1.A4 J1.A9 J1.B4 J1.B9 C1.1 J2.1", "CC1": "J1.A5 R1.1", "CC2": "J1.B5 R2.1",
            "GND": "J1.A1 J1.A12 J1.B1 J1.B12 J1.SH C1.2 R1.2 R2.2 J2.4",
            "USB_DP": "J1.A6 J1.B6 J2.2", "USB_DN": "J1.A7 J1.B7 J2.3"}
    return {"parts": parts,
            "nets": [{"name": n, "nodes": [x.split(".") for x in (on + esd.get(n, "")).split()],
                      **({"diff_pair_with": declared[n]} if n in declared else {})} for n, on in nets.items()]}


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
                      "errors": [e["message"] for e in got.get("errors") or ()]}
    return {"fixed": all(r["check_sheets_ok"] and r["compose_ok"] for r in rows.values()), "measured": rows,
            "want": "both tools ok with the pair declared on one leg and on both"}


def check(run):
    got = judge(run, {"one_leg": circuit({"USB_DP": "USB_DN"}),
                      "both_legs": circuit({"USB_DP": "USB_DN", "USB_DN": "USB_DP"})})
    path = run.tmp / "wrong.json"
    path.write_text(json.dumps(circuit({"USB_DP": "USB_DN", "CC1": "USB_DN"})))
    said = run.tool("check_sheets", {"spec_path": str(path)})
    if "ok" not in said:
        raise RuntimeError(f"no answer: {said}"[:1500])
    got["measured"]["real_contradiction_refused"] = not said["ok"]
    got["fixed"] = got["fixed"] and not said["ok"]
    return got


def control(run):
    """The same declared pair straight from plug to header: no part that both lines run through."""
    return judge(run, {"one_leg": circuit({"USB_DP": "USB_DN"}, array=False)})
