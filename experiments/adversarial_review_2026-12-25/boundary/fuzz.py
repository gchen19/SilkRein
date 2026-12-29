"""Boundary fuzz: every file-reading tool gets hostile paths. usage: fuzz.py REPO WORK [shard n]"""
import sys, os, json, asyncio, time, shutil, tempfile
from pathlib import Path
repo, work = Path(sys.argv[1]), Path(sys.argv[2])
shard, n = (int(sys.argv[3]), int(sys.argv[4])) if len(sys.argv) > 4 else (0, 1)
sys.path.insert(0, str(repo / "kicad_mcp"))
import kicad_mcp  # noqa
from silkrein.server import server  # noqa
from silkrein.server.mcp_app import mcp
SKIP = ("ipc_", "download_", "install_", "start_library", "stop_library", "openems_", "fetch_", "find_",
        "price_", "lookup_", "generate_part", "server_info", "extract_", "resolve_supply", "generate_connector")
base = repo / "evals/fixtures/planted_defects/ne555_pwm_tht/project"
def files(d):
    d.mkdir(parents=True)
    e = {}
    for ext in ("kicad_pcb", "kicad_sch", "kicad_pro"):
        (d / f"empty.{ext}").write_text("")
        (d / f"garb.{ext}").write_text("not a kicad file\n")
        src = next(base.glob(f"*.{ext}")); txt = src.read_text()
        (d / f"trunc.{ext}").write_text(txt[: len(txt) // 2])
    return d
KIND = {"pcb": "kicad_pcb", "pcb_path": "kicad_pcb", "sch_path": "kicad_sch", "project_path": "kicad_pro",
        "project": "kicad_pro", "routed_pcb": "kicad_pcb", "pcb_a": "kicad_pcb", "pcb_b": "kicad_pcb",
        "sch_a": "kicad_sch", "sch_b": "kicad_sch", "pcb_in": "kicad_pcb"}
FILL = {"out_pcb": "o.kicad_pcb", "pcb_out": "o.kicad_pcb", "out_png": "o.png", "out_path": "o.out",
        "out_file": "o.bin", "out_dir": "outd", "directory": "nodir"}
async def main():
    tools = [t for t in mcp._tool_manager.list_tools() if not t.name.startswith(SKIP)]
    todo = []
    for t in sorted(tools, key=lambda t: t.name):
        props, req = t.parameters.get("properties", {}), t.parameters.get("required", [])
        fk = [k for k in props if k in KIND and (k in req or k in ("pcb", "routed_pcb", "project_path"))]
        if fk: todo.append((t, props, req, fk))
    for i, (t, props, req, fk) in enumerate(todo):
        if i % n != shard: continue
        d = files(work / f"d_{t.name}")
        for case in ("missing", "empty", "garb", "trunc"):
            args = {k: str(d / f"{case}.{KIND[k]}") for k in fk}
            for k in req:
                if k in args: continue
                if k in FILL: args[k] = str(d / FILL[k]); continue
                p = props[k]; ty = p.get("type")
                args[k] = {"string": "X", "number": 1.0, "integer": 1, "array": [], "object": {}, "boolean": False}.get(ty, {})
            t0 = time.time()
            try:
                r = await asyncio.wait_for(mcp.call_tool(t.name, args), 60)
                c = r[0] if isinstance(r, tuple) else r
                txt = "".join(getattr(x, "text", "") for x in c)
                try: out = json.loads(txt)
                except ValueError: out = {"_text": txt[:300]}
            except Exception as e:
                out = {"_raised": type(e).__name__, "text": str(e)[:300]}
            print(json.dumps({"tool": t.name, "case": case, "s": round(time.time() - t0, 2), "size": len(json.dumps(out)),
                "ok": out.get("ok", "ABSENT") if isinstance(out, dict) else "LIST", "etype": out.get("error_type") if isinstance(out, dict) else None,
                "error": str(out.get("error"))[:100] if isinstance(out, dict) else None,
                "reason": (str(out.get("reason") or out.get("text") or "")[:260]) if isinstance(out, dict) else None,
                "head": json.dumps(out)[:500]}), flush=True)
asyncio.run(main())
