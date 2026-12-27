"""usage: enable_cycle.py REPO WORK_DIR   an MCU enables the regulator that powers it (cannot start). Same circuit, four names for the enable net, two for the rail."""
import asyncio, copy, json, sys
from pathlib import Path
import circuits as c, mk_sch
repo, work = sys.argv[1:3]
LDO = "--ldo" in sys.argv
sys.path.insert(0, str(Path(repo) / "kicad_mcp"))
import kicad_mcp  # noqa
from silkrein.server import server  # noqa
from silkrein.server.mcp_app import mcp


async def call(tool, args):
    r = await mcp.call_tool(tool, args)
    return json.loads("".join(getattr(x, "text", "") for x in (r[0] if isinstance(r, tuple) else r)))


async def main():
    for i, (en, rail) in enumerate([("BUCK_EN", "+3V3"), ("3V3_EN", "+3V3"), ("VDD_EN", "+3V3"), ("BUCK_EN", "P3V3"), ("BUCK_EN", "SYS_3V3"), ("N1", "N2")]):
        s = copy.deepcopy(c.SUPPLY)
        if LDO:   # control: the same loop through a linear regulator
            c.drop(s, "L1", "R1", "R2", "C2", "U1")
            c.add(s, c.part("U1", "Regulator_Linear:AP2112K-3.3"), ("1", "+12V"), ("2", "GND"), ("3", "BUCK_EN"), ("5", "+3V3"))
        c.drop(s, "R3")
        c.ren(s, "BUCK_EN", en)
        c.add(s, c.part("U3", "MCU_ST_STM32F0:STM32F030F4Px", "STM32F030F4P6"), ("16", "+3V3"), ("5", "+3V3"), ("15", "GND"), ("6", en))
        c.ren(s, "+3V3", rail)
        sch = str(mk_sch.make(s, Path(work) / f"ec_{i}", "p"))
        cy = await call("check_power_cycles_tool", {"project_path": sch})
        b = await call("derive_boot_sequence_tool", {"project_path": sch})
        v = (await call("verify", {"project_path": sch}))["bring_up"]["checks"]
        print(f"enable net {en}, rail {rail}: critical={len(cy['critical'])} cycles={cy['cycles']} boot ok={b.get('ok')} "
              f"steps={[[e['node'] for e in st['events']] for st in b.get('steps', [])]} verify={ {k: v[k]['status'] for k in ('power_cycles', 'boot_sequence', 'floating_control_pins')} }")

asyncio.run(main())
