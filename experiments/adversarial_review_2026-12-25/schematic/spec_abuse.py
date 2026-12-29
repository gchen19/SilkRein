"""usage: spec_abuse.py REPO   check_spec / check_derating_tool on malformed or wrong specs; prints ok + the non-info findings."""
import asyncio, copy, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / "kicad_mcp"))
import kicad_mcp  # noqa
from silkrein.server import server  # noqa
from silkrein.server.mcp_app import mcp


async def call(tool, args):
    try:
        r = await mcp.call_tool(tool, args)
        return json.loads("".join(getattr(x, "text", "") for x in (r[0] if isinstance(r, tuple) else r)))
    except Exception as e:
        return {"_TOOL_ERROR": type(e).__name__, "text": str(e)[:400]}

R6, C6 = "Resistor_SMD:R_0603_1608Metric", "Capacitor_SMD:C_0603_1608Metric"
BASE = {"parts": [
    {"ref": "J1", "symbol": "Connector_Generic:Conn_01x04", "value": "IO", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"},
    {"ref": "U1", "symbol": "Sensor:BME280", "value": "BME280", "footprint": "Package_LGA:Bosch_LGA-8_2.5x2.5mm_P0.65mm_ClockwisePinNumbering"},
    {"ref": "C1", "symbol": "Device:C", "value": "100nF", "footprint": C6, "ratings": {"voltage_v": 16, "dielectric": "X7R"}},
    {"ref": "R1", "symbol": "Device:R", "value": "4.7k", "footprint": R6, "ratings": {"power_w": 0.1}},
    {"ref": "R2", "symbol": "Device:R", "value": "4.7k", "footprint": R6}],
  "nets": [
    {"name": "+3V3", "nodes": [["J1", "1"], ["U1", "8"], ["U1", "6"], ["U1", "2"], ["C1", "1"], ["R1", "1"], ["R2", "1"]]},
    {"name": "GND", "nodes": [["J1", "2"], ["U1", "1"], ["U1", "7"], ["U1", "5"], ["C1", "2"]]},
    {"name": "SDA", "nodes": [["J1", "3"], ["U1", "3"], ["R1", "2"]]},
    {"name": "SCL", "nodes": [["J1", "4"], ["U1", "4"], ["R2", "2"]]}]}


def v(**kw):
    s = copy.deepcopy(BASE)
    P = {p["ref"]: p for p in s["parts"]}
    N = {n["name"]: n for n in s["nets"]}
    kw["f"](s, P, N)
    return s


CASES = {
 "baseline": lambda s, P, N: None,
 "vdd_pin_forgotten": lambda s, P, N: N["+3V3"]["nodes"].remove(["U1", "8"]),
 "gnd_pin_forgotten": lambda s, P, N: N["GND"]["nodes"].remove(["U1", "1"]),
 "all_gnd_forgotten": lambda s, P, N: [N["GND"]["nodes"].remove(["U1", x]) for x in ("1", "7")],
 "dup_ref": lambda s, P, N: s["parts"].append(dict(P["R1"])),
 "dup_ref_lowercase": lambda s, P, N: s["parts"].append({**P["R1"], "ref": "r1"}),
 "pin_in_two_nets": lambda s, P, N: N["SDA"]["nodes"].append(["U1", "4"]),
 "unknown_ref": lambda s, P, N: N["SDA"]["nodes"].append(["U9", "4"]),
 "unknown_pin": lambda s, P, N: N["SDA"]["nodes"].append(["R1", "7"]),
 "dup_net_name": lambda s, P, N: s["nets"].append({"name": "SDA", "nodes": [["U1", "3"]]}),
 "net_case_differs": lambda s, P, N: (N["SDA"]["nodes"].remove(["R1", "2"]), s["nets"].append({"name": "Sda", "nodes": [["R1", "2"], ["J1", "3"]]}), N["SDA"]["nodes"].remove(["J1", "3"]), N["SDA"]["nodes"].append(["R2", "2"]), N["SCL"]["nodes"].remove(["R2", "2"])),
 "net_typo_two_nodes": lambda s, P, N: ([N["+3V3"]["nodes"].remove(["U1", x]) for x in ("8", "6")], s["nets"].append({"name": "+3.3V", "nodes": [["U1", "8"], ["U1", "6"]]})),
 "resistor_shorted_same_net": lambda s, P, N: (N["SDA"]["nodes"].remove(["R1", "2"]), N["+3V3"]["nodes"].append(["R1", "2"])),
 "net_trailing_space": lambda s, P, N: (N["SDA"]["nodes"].remove(["R1", "2"]), s["nets"].append({"name": "SDA ", "nodes": [["R1", "2"]]})),
 "value_missing": lambda s, P, N: P["R1"].pop("value"),
 "value_nonsense": lambda s, P, N: P["R1"].update(value="banana"),
 "value_4K7": lambda s, P, N: P["R1"].update(value="4K7"),
 "value_4.7_k": lambda s, P, N: P["R1"].update(value="4.7 k"),
 "value_4.7kohm": lambda s, P, N: P["R1"].update(value="4.7kΩ"),
 "value_4,7k": lambda s, P, N: P["R1"].update(value="4,7k"),
 "value_1m": lambda s, P, N: P["R1"].update(value="1m"),
 "value_0R": lambda s, P, N: P["R1"].update(value="0R"),
 "value_negative": lambda s, P, N: P["R1"].update(value="-4.7k"),
 "value_100MF_cap": lambda s, P, N: P["C1"].update(value="100MF"),
 "value_farad_on_R": lambda s, P, N: P["R1"].update(value="10uF"),
 "value_1R_over_power": lambda s, P, N: P["R1"].update(value="1R"),
 "cap_rating_below_rail": lambda s, P, N: P["C1"].update(ratings={"voltage_v": 2.5}),
 "cap_rating_nan": lambda s, P, N: P["C1"].update(ratings={"voltage_v": float("nan")}),
 "cap_rating_neg": lambda s, P, N: P["C1"].update(ratings={"voltage_v": -16}),
 "cap_rating_zero": lambda s, P, N: P["C1"].update(ratings={"voltage_v": 0}),
 "cap_rating_str": lambda s, P, N: P["C1"].update(ratings={"voltage_v": "6.3V"}),
 "cap_rating_kv": lambda s, P, N: P["C1"].update(ratings={"voltage_v": 1e9}),
 "cap_rating_key_typo": lambda s, P, N: P["C1"].update(ratings={"voltage": 2.5}),
 "cap_rating_in_value": lambda s, P, N: (P["C1"].pop("ratings"), P["C1"].update(value="100nF/2.5V")),
 "rail_named_+3.3VA": lambda s, P, N: (N["+3V3"].update(name="+3.3VA"), P["C1"].update(ratings={"voltage_v": 2.5})),
 "rail_minus12V_cap10V": lambda s, P, N: (N["+3V3"].update(name="-12V"), P["C1"].update(ratings={"voltage_v": 10})),
 "rail_VSS_VDD_5V": lambda s, P, N: (N["+3V3"].update(name="VDD_5V"), N["GND"].update(name="GND1"), P["C1"].update(ratings={"voltage_v": 2.5})),
 "voltage_v_wrong_declared": lambda s, P, N: N["+3V3"].update(voltage_v=33),
 "footprint_wrong_pins": lambda s, P, N: P["U1"].update(footprint="Package_TO_SOT_SMD:SOT-23"),
 "footprint_unknown": lambda s, P, N: P["U1"].update(footprint="Package_LGA:NOPE"),
 "symbol_unknown": lambda s, P, N: P["U1"].update(symbol="Sensor:BME999"),
 "cap_symbol_on_R_ref": lambda s, P, N: P["R1"].update(symbol="Device:C"),
 "empty": lambda s, P, N: (s.update(parts=[], nets=[])),
}


async def main():
    for k, f in CASES.items():
        s = v(f=f)
        r = await call("check_spec", {"spec": s})
        d = await call("check_derating_tool", {"spec": s})
        print(f"## {k}: check_spec ok={r.get('ok')} {str(r.get('text', ''))[:200]}")
        for x in r.get("findings", []):
            if x["severity"] != "info":
                print("    ", x["severity"], x["rule"], "|", x["message"][:230])
        if "_TOOL_ERROR" in d:
            print("     derating:", d["text"][:250])
        else:
            print("     derating:", [(x["ref"], x["check"], x["severity"], x["stress"], x["rating"]) for x in d.get("findings", [])] or d.get("reason") or "none assessed")

asyncio.run(main())
