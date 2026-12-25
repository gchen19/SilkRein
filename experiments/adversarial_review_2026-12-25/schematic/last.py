"""usage: last.py REPO WORK_DIR   ESP32 straps at the wrong level, a wrong boot order accepted, the LMR33630 budget on its internal VCC rail, override keys."""
import asyncio, copy, json, sys
from pathlib import Path
import circuits as c, mk_sch
repo, work = sys.argv[1:3]
sys.path.insert(0, str(Path(repo) / "kicad_mcp"))
import kicad_mcp  # noqa
from silkrein.server import server  # noqa
from silkrein.server.mcp_app import mcp


async def call(tool, args):
    try:
        r = await mcp.call_tool(tool, args)
        return json.loads("".join(getattr(x, "text", "") for x in (r[0] if isinstance(r, tuple) else r)))
    except Exception as e:
        return {"_TOOL_ERROR": type(e).__name__, "text": str(e)[:500]}

ESP = {"parts": [c.part("J1", "Connector_Generic:Conn_01x04", "IO"), c.part("U1", "RF_Module:ESP32-WROOM-32E"), c.R("R1", "10k"), c.C("C1", "1uF"), c.R("R2", "10k"), c.R("R3", "10k"), c.FLG(1), c.FLG(2)],
       "nets": {"+3V3": ["J1.1", "U1.2", "R1.1", "R2.1", "R3.1", "#FLG1.1"], "GND": ["J1.2", "U1.[1,15,38,39]", "C1.2", "#FLG2.1"], "EN": ["U1.3", "R1.2", "C1.1"], "IO0": ["U1.25", "R2.2"], "MTDI": ["U1.14"], "SPARE": ["R3.2"],
                "TXD": ["U1.35", "J1.3"], "RXD": ["U1.34", "J1.4"]}}


async def main():
    for tag, st in {"clean": [(c.move, "R3.2", "+3V3")], "IO0 tied to GND (download mode forever)": [(c.move, "U1.25", "GND")], "IO0 pulled DOWN": [(c.move, "R2.1", "GND")],
                    "IO12/MTDI pulled UP (1.8 V flash supply)": [(c.move, "R3.2", "MTDI")], "IO12/MTDI tied to +3V3": [(c.move, "U1.14", "+3V3")], "IO2 tied to +3V3, IO0 low": [(c.move, "U1.24", "+3V3"), (c.move, "U1.25", "GND")]}.items():
        s = copy.deepcopy(ESP)
        for f, *a in st:
            f(s, *a)
        s["nets"] = {k: v for k, v in s["nets"].items() if v}
        p = str(mk_sch.make(s, Path(work) / "last_esp", "p"))
        r, v = await call("check_strap_conflicts_tool", {"project_path": p}), await call("verify", {"project_path": p})
        print("##", tag, "violations", r["violation_count"], "straps", [(x["pinfunction"], x["net"], x.get("note", "")[:20]) for x in r["straps"]], "| bring_up", v["bring_up"]["checks"]["strap_conflicts"]["status"], v["bring_up"]["with_findings"], flush=True)
    p = str(mk_sch.make(c.SUPPLY, Path(work) / "last_s", "p"))
    for tag, order in {"right order": [["+12V"], ["U1"], ["SW"], ["+3V3"], ["U2"]], "wrong: +3V3 and its load before the buck": [["+3V3"], ["U2"], ["+12V"], ["U1"], ["SW"]]}.items():
        r = await call("verify_boot_sequence_tool", {"project_path": p, "proposed_sequence": [{"step": i, "nodes": n} for i, n in enumerate(order, 1)]})
        print("## verify_boot_sequence", tag, "ok =", r.get("ok"), r.get("violations"), str(r)[:200] if "ok" not in r else "")
    b = str(Path(repo) / "evals/fixtures/planted_defects/buck_5v_2a/project/buck_5v.kicad_sch")
    for loads in ({"VOUT": 10.0}, {"VOUT": 10.0, "VCC": 0.005}):
        r = await call("analyze_power_tree", {"project_path": b, "loads": loads, "rail_voltages": {"VIN": 12, "VOUT": 5, "VCC": 5}, "regulators": {"U1": {"i_out_max_a": 3, "efficiency": 0.9, "theta_ja_c_per_w": 40}}})
        g = r["rail_budget"]
        print("## LMR33630 (3 A) loads", loads, "status", g["status"], "output_rail", g["regulators"][0]["output_rail"], "findings", g["findings"], "needs", g["regulators"][0]["output_current"].get("needs"), "sources", r["sources"])
    n = str(mk_sch.make(c.NODE, Path(work) / "last_n", "p"))
    for o in ({"U1.16": {"v_max": 2.0}}, {"U99,1": {"v_max": 2.0}}, {"U1,16": {"v_max": 2.0}}, {"U1,16": {"vmax": 2.0}}):
        r = await call("check_pin_voltage_tolerance_tool", {"project_path": n, "overrides": o})
        print("## override", o, {k: r.get(k) for k in ("ok", "reason", "violation_count", "overrides") if k in r}, "U99" in json.dumps(r))

asyncio.run(main())
