"""usage: forgotten_pin.py REPO WORK_DIR   build a sensor whose supply / ground pin the spec forgot, then grade it with every pass/fail surface."""
import asyncio, sys
from pathlib import Path
repo, work, *KS = sys.argv[1:]
sys.argv = ["spec_abuse.py", repo]
src = (Path(__file__).parent / "spec_abuse.py").read_text().replace("asyncio.run(main())", "")
exec(compile(src, "spec_abuse.py", "exec"))


async def go():
    for k in KS or ("baseline", "vdd_pin_forgotten", "all_gnd_forgotten", "unknown_pin", "symbol_unknown", "footprint_wrong_pins", "net_typo_two_nodes"):
        d = Path(work) / ("fp_" + k)
        spec = v(f=CASES[k])
        r = await call("build_project", {"spec": spec, "out_dir": str(d), "project_name": "p", "build_budget_seconds": 60, "max_rows": 5})
        print("##", k, "build:", "REFUSED/ERROR " + str(r.get("text") or r.get("error"))[:300] if "_TOOL_ERROR" in r or r.get("ok") is False else "ok", "| warnings:", [str(w)[:200] for w in r.get("warnings", [])])
        if not (d / "p.kicad_sch").exists():
            continue
        x = await call("verify", {"project_path": str(d / "p.kicad_pro")})
        rep = (x["erc"].get("report") or {}).get("counts", {}).get("violations", {})
        print("   verify: erc", x["erc_completeness"], {a: b for a, b in rep.get("by_type", {}).items() if "lib" not in a}, "bring_up", x["bring_up"]["status"], x["bring_up"]["with_findings"])
        r = await call("design_review", {"project_path": str(d)})
        print("   review:", r.get("verdict"), "with_findings", r.get("with_findings"), "passed", r.get("passed"))

asyncio.run(go())
