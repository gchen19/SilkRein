"""usage: run_all.py WORK_DIR REPO [--neutral] [name ...]   builds each circuit, runs every schematic check through the MCP boundary."""
import asyncio, json, sys
from pathlib import Path
import circuits, mk_sch
work, repo, *names = sys.argv[1:]
neutral = "--neutral" in names
names = [n for n in names if n != "--neutral"] or ["node", "supply", *circuits.DEFECTS]
sys.path.insert(0, str(Path(repo) / "kicad_mcp"))
import kicad_mcp  # noqa
from silkrein.server import server  # noqa
from silkrein.server.mcp_app import mcp
TOOLS = ["verify", "check_voltage_mismatch_tool", "check_pin_voltage_tolerance_tool", "check_floating_pins", "check_strap_conflicts_tool",
         "check_power_cycles_tool", "analyze_power_tree", "analyze_enable_tree", "enhanced_erc_report", "derive_boot_sequence_tool",
         "check_pinmux", "check_connector_protection", "design_review"]


async def call(tool, args):
    try:
        r = await mcp.call_tool(tool, args)
        t = "".join(getattr(x, "text", "") for x in (r[0] if isinstance(r, tuple) else r))
        try:
            return json.loads(t)
        except ValueError:
            return t
    except Exception as e:
        return {"_TOOL_ERROR": type(e).__name__, "text": str(e)[:2000]}


async def main():
    for n in names:
        s = circuits.build(n)
        if neutral:
            s = circuits.neutral(s)
        d = Path(work) / (n + ("__neutral" if neutral else ""))
        sch = mk_sch.make(s, d, "p")
        spec = circuits.as_spec(s)
        out = {t: await call(t, {"project_path": str(sch)}) for t in TOOLS}
        out["check_spec"] = await call("check_spec", {"spec": spec})
        out["check_derating_tool"] = await call("check_derating_tool", {"spec": spec})
        (d / "results.json").write_text(json.dumps(out, indent=1))
        print(n, flush=True)

asyncio.run(main())
