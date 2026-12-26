"""usage: self_enable.py REPO WORK_DIR   regulators that can never start, rails nothing feeds, and a divider that contradicts the rail name."""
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
    return str(mk_sch.make(s, Path(work) / ("se_" + tag), "p"))


async def main():
    for tag, base, st in [
        ("LDO EN tied to its own output", c.NODE, [(c.move, "U2.3", "+3V3")]),
        ("LDO EN pulled up to its own output", c.NODE, [(c.move, "U2.3", "LDO_EN"), (c.add, c.R("R9", "10k"), ("1", "LDO_EN"), ("2", "+3V3"))]),
        ("buck EN tied to its own output", c.SUPPLY, [(c.drop, "R3"), (c.move, "U1.5", "+3V3")]),
        ("buck EN pulled up to its own output", c.SUPPLY, [(c.move, "R3.1", "+3V3")]),
    ]:
        p = mk("x", *st, base=base)
        cy, fl = await call("check_power_cycles_tool", {"project_path": p}), await call("check_floating_pins", {"project_path": p})
        b, v = await call("derive_boot_sequence_tool", {"project_path": p}), await call("verify", {"project_path": p})
        print(f"## {tag}: cycles={cy['cycles']} critical={len(cy['critical'])} floating={fl['violation_count']} undecided={fl['undecided_count']} boot ok={b['ok']} {[s['nodes'] for s in b.get('steps', [])]} bring_up findings={v['bring_up']['with_findings']}", flush=True)
    # a divider that makes another voltage than the rail's name says
    for r1 in ("33.2k", "52.3k"):
        r = await call("analyze_power_tree", {"project_path": mk("fb", (c.val, "R1", r1), base=c.SUPPLY), "loads": {"+3V3": 0.5}, "regulators": {"U1": {"i_out_max_a": 2, "efficiency": 0.9, "theta_ja_c_per_w": 90}}})
        g = r["rail_budget"]["regulators"][0]
        print(f"## divider {r1}/10k (33.2k is the 3.3 V value): output_v={g['output_v']} status={r['rail_budget']['status']} findings={r['rail_budget']['findings']} divider mentioned={'divider' in json.dumps(r).lower()} dissipation={json.dumps(g['dissipation'])[:260]}", flush=True)
    # emitted project: a rail nothing feeds
    spec = {"parts": [
        {"ref": "J1", "symbol": "Connector_Generic:Conn_01x04", "value": "IO", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"},
        {"ref": "U1", "symbol": "Memory_EEPROM:24LC02", "value": "24LC02", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"},
        {"ref": "C1", "symbol": "Device:C", "value": "100nF", "footprint": c.F["C"]}, {"ref": "R1", "symbol": "Device:R", "value": "4.7k", "footprint": c.F["R"]}, {"ref": "R2", "symbol": "Device:R", "value": "4.7k", "footprint": c.F["R"]}],
      "nets": [{"name": "+3V3", "nodes": [["J1", "1"], ["R1", "1"], ["R2", "1"]]}, {"name": "+3.3V", "nodes": [["U1", "8"], ["C1", "1"]]},
               {"name": "GND", "nodes": [["J1", "2"], ["U1", "4"], ["U1", "1"], ["U1", "2"], ["U1", "3"], ["U1", "7"], ["C1", "2"]]},
               {"name": "SDA", "nodes": [["J1", "3"], ["U1", "5"], ["R1", "2"]]}, {"name": "SCL", "nodes": [["J1", "4"], ["U1", "6"], ["R2", "2"]]}]}
    k = await call("check_spec", {"spec": spec})
    d = Path(work) / "se_rail"
    shutil.rmtree(d, ignore_errors=True)
    r = await call("build_project", {"spec": spec, "out_dir": str(d), "project_name": "p", "build_budget_seconds": 60, "max_rows": 0})
    v = await call("verify", {"project_path": str(d / "p.kicad_pro")})
    print("## EEPROM VCC on '+3.3V', source on '+3V3': check_spec ok", k["ok"], [f["message"][:120] for f in k["findings"] if f["severity"] != "info"], "| build warnings", [str(w)[:110] for w in r.get("warnings", [])],
          "| '+3.3V' named in result under", sorted({kk for kk, vv in r.items() if "+3.3V" in json.dumps(vv)}), "| ERC", v["erc_completeness"]["errors"], "bring_up", v["bring_up"]["status"], v["bring_up"]["with_findings"])
    import re
    t = (d / "p.kicad_sch").read_text()
    print("   PWR_FLAG symbols on the sheet:", len(re.findall(r'\(lib_id "power:PWR_FLAG"\)', t)))
    pt = await call("analyze_power_tree", {"project_path": str(d / "p.kicad_pro")})
    print("   power tree sources:", pt["sources"], "rails", [(x["name"], x["source_component"], x["consumer_count"]) for x in pt["rails"]])

asyncio.run(main())
