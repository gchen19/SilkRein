"""usage: probe2.py REPO WORK_DIR   edit tools, diff, connector clamp wiring, pull-up spellings."""
import asyncio, copy, json, shutil, sys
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


def mk(tag, *steps, base=c.NODE):
    s = copy.deepcopy(base)
    for f, *a in steps:
        f(s, *a)
    s["nets"] = {k: v for k, v in s["nets"].items() if v}
    return str(mk_sch.make(s, Path(work) / ("p2_" + tag), "p"))


def show(tag, r, *keys):
    print("##", tag, json.dumps({k: r[k] for k in keys if k in r} if keys and "_TOOL_ERROR" not in r else r)[:900], flush=True)


async def main():
    for tag, st in {"clamp_ok": [], "clamp_gnd_open": [(c.move, "D2.2", None)], "clamp_gnd_on_3v3": [(c.move, "D2.2", "+3V3")],
                    "clamp_vbus_open": [(c.move, "D2.5", None)], "clamp_gnd_only_to_testpoint": [(c.move, "D2.2", "NET_X"), (c.add, c.part("TP1", "Connector:TestPoint", "TP"), ("1", "NET_X"))]}.items():
        r = await call("check_connector_protection", {"project_path": mk(tag, *st)})
        show(tag, r, "ok", "error_count", "warning_count", "unprotected")
    for v in ("4.7k", "4K7", "4.7 k", "4.7kΩ", "4,7k", "4.7", "47k", "4.7M", "1m", "0R", "4.7k 1%", "R_4.7k", "DNP"):
        r = (await call("enhanced_erc_report", {"project_path": mk("pull", (c.val, "R4", v), (c.val, "R5", v)), "i2c_bus_speed_hz": 400000, "i2c_bus_capacitance_pf": 100}))["i2c_pullups"]
        print("## pull-up", repr(v), r["status"], [(x["net"], x.get("pull_up_ohms") or x.get("resistance_ohm") or x.get("pull_up")) for x in r["lines"]][:1], [f["message"][:140] for f in r["findings"]][:2], str(r.get("not_assessed"))[:200], flush=True)
    a = mk("base")
    for tag, st in {"uart_swap": [(c.swap, "U4.2", "U4.3")], "led_330M": [(c.val, "R6", "330M")], "pullup_4K7": [(c.val, "R4", "4K7")], "cap_dropped": [(c.drop, "C3")],
                    "nc_lost": [(c.move, "U3.8", None)], "net_renamed": [(c.ren, "I2C1_SDA", "FOO")], "regulator_swapped": [(c.val, "U2", "AP2112K-1.8")]}.items():
        r = await call("diff_schematics", {"sch_a": a, "sch_b": mk("d_" + tag, *st)})
        if "_TOOL_ERROR" in r:
            print(r); r = {}
        show("diff " + tag, r)
    b = mk("edit")
    for tag, tool, args in [("merge two nets", "rename_net", {"old": "I2C1_SDA", "new": "I2C1_SCL"}), ("signal onto rail", "rename_net", {"old": "USART1_TX", "new": "+3V3"}),
                            ("case only", "rename_net", {"old": "I2C1_SDA", "new": "i2c1_sda"}), ("empty", "rename_net", {"old": "I2C1_SDA", "new": ""}), ("typo", "rename_net", {"old": "I2C_SDA", "new": "X"})]:
        show("rename " + tag, await call(tool, {"sch_path": b, **args, "apply": False}))

asyncio.run(main())
