"""usage: name_dependence.py REPO WORK_DIR
The same planted defect, drawn with net names people really use. For each: did the check find it, and if not, does the result say it could not judge?"""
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
        return {"_TOOL_ERROR": type(e).__name__, "text": str(e)[:400]}

UART5V = c.DEFECTS["ch340_on_5v_drives_3v3_mcu"][1]


def floating_en(name):
    return lambda s: (c.drop(s, "R3"), c.ren(s, "BUCK_EN", name), c.add(s, c.part("TP1", "Connector:TestPoint", "TP"), ("1", name)))


def gnd_named(name):          # EN held off by a resistor to a ground that has another common name
    return lambda s: (c.move(s, "R3.1", "GND"), c.ren(s, "GND", name))


def uart(*pairs):
    return lambda s: (UART5V(s), [c.ren(s, a, b) for a, b in pairs])


ROWS = [  # (defect, spelling, base, mutate, tool, "list that should name it")
  *[("5 V UART into 3.3 V MCU", f"UART nets {a} / {b}", c.NODE, uart(("USART1_RX", a), ("USART1_TX", b)), "check_voltage_mismatch_tool") for a, b in
    [("USART1_RX", "USART1_TX"), ("VCP_RX", "VCP_TX"), ("V24_RX", "V24_TX"), ("N1", "N2")]],
  *[("5 V UART into 3.3 V MCU", f"rail +3V3 named {r}", c.NODE, uart(("+3V3", r)), "check_voltage_mismatch_tool") for r in
    ("VCC_3V3", "+3.3VA", "+3V3A", "VDD33", "VCC3V3", "P3V3", "VDD", "N3")],
  *[("buck EN not driven", f"net {n}", c.SUPPLY, floating_en(n), "check_floating_pins") for n in ("BUCK_EN", "3V3_EN", "5V_EN", "VOUT_EN", "VCORE_EN", "EN", "N7")],
  *[("buck EN held off by R to ground", f"ground {n}", c.SUPPLY, gnd_named(n), "check_floating_pins") for n in ("GND", "VSS", "0V", "GND1", "GNDPWR", "N2")],
  *[("no I2C pull-ups", f"nets {a} / {b}", c.NODE, (lambda a, b: lambda s: (c.drop(s, "R4", "R5"), c.ren(s, "I2C1_SDA", a), c.ren(s, "I2C1_SCL", b)))(a, b), "enhanced_erc_report") for a, b in
    [("I2C1_SDA", "I2C1_SCL"), ("SENS_DATA", "SENS_CLK"), ("N1", "N2")]],
  *[("STM32 BOOT0 not driven", f"net {n}", c.NODE, (lambda n: lambda s: (c.drop(s, "R3"), c.ren(s, "BOOT0", n)))(n), "check_strap_conflicts_tool") for n in ("BOOT0", "N1")],
]


async def main():
    for i, (what, spelling, base, fn, tool) in enumerate(ROWS):
        s = copy.deepcopy(base)
        fn(s)
        s["nets"] = {k: v for k, v in s["nets"].items() if v}
        sch = mk_sch.make(s, Path(work) / f"nd_{i}", "p")
        r = await call(tool, {"project_path": str(sch)})
        b = (await call("verify", {"project_path": str(sch)}))["bring_up"]
        key = {"check_voltage_mismatch_tool": "voltage_mismatches", "check_floating_pins": "floating_control_pins", "check_strap_conflicts_tool": "strap_conflicts"}.get(tool)
        hit = r["i2c_pullups"]["findings"] if tool == "enhanced_erc_report" else r.get("violations", []) + r.get("warnings", [])
        rest = {k: (len(v) if isinstance(v, list) else v) for k, v in (r["i2c_pullups"] if tool == "enhanced_erc_report" else r).items()
                if k in ("undecided", "waits_for_driver", "status", "not_assessed", "suppressed", "straps") and v}
        row = b["checks"].get(key, {}) if key else {}
        print(json.dumps({"defect": what, "names": spelling, "caught": bool(hit), "tool_says": rest, "verify": {k: row.get(k) for k in ("status", "reason") if k in row}}), flush=True)

asyncio.run(main())
