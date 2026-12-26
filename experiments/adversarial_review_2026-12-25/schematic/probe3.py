"""usage: probe3.py REPO WORK_DIR   diff_schematics, rename_net, parts marked do-not-populate, pins marked no-connect."""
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


    def dnp(s, *refs):
        for p in s["parts"]:
            if p["ref"] in refs:
                p["dnp"] = True
    for tag, base, tool, st in [("i2c pull-ups fitted=DNP", c.NODE, "enhanced_erc_report", [(dnp, "R4", "R5")]), ("EN pull-up DNP", c.SUPPLY, "check_floating_pins", [(dnp, "R3")]),
                          ("BOOT0 pull DNP", c.NODE, "check_strap_conflicts_tool", [(dnp, "R3")]), ("clamp DNP", c.NODE, "check_connector_protection", [(dnp, "D2")]),
                          ("EN marked no-connect", c.SUPPLY, "check_floating_pins", [(c.drop, "R3"), (c.move, "U1.5", None)]), ("FB marked no-connect", c.SUPPLY, "enhanced_erc_report", [(c.drop, "R1", "R2"), (c.move, "U1.4", None)]),
                          ("both AVDD/VDD of MCU no-connect", c.NODE, "verify", [(c.move, "U1.16", None), (c.move, "U1.5", None), (c.move, "U1.15", None)])]:
        p = mk("x", *st, base=base)
        r = await call(tool, {"project_path": p})
        if tool == "enhanced_erc_report":
            r = {"i2c": {k: r["i2c_pullups"].get(k) for k in ("status", "findings")}, "support_pins": r.get("support_pins")}
        if tool == "verify":
            r = {"erc_by_type": r["erc"]["report"]["counts"]["violations"]["by_type"], "bring_up": {k: x["status"] for k, x in r["bring_up"]["checks"].items()}}
        show(tag, r, *(() if tool in ("enhanced_erc_report", "verify") else ("ok", "violation_count", "violations", "error_count", "unprotected", "straps", "suppressed")))
        v = await call("verify", {"project_path": p})
        print("     ERC:", {k: n for k, n in v["erc"]["report"]["counts"]["violations"]["by_type"].items() if "lib" not in k and "footprint" not in k}, "| bring_up findings:", v["bring_up"]["with_findings"])

asyncio.run(main())
