"""SR-2460 step 1: per authored sheet, whole (auto_split=False) vs planner (default)."""
import json, sys, time, os, re, collections
from pathlib import Path
W = "/home/user/SilkRoute"
from kicad_mcp.authoring import build_project
from kicad_mcp.schematic_inspect import score_schematic_report
import kicad_mcp; assert kicad_mcp.__file__.startswith(W), kicad_mcp.__file__
out_root = Path(sys.argv[1]); arm = sys.argv[2]; extra = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
SPECS = {
 "cs_power_rail": W+"/kicad_mcp/tests/datasets/cross_sheet/multi_sheet_power_rail.spec.json",
 "two_stage_divider": W+"/kicad_mcp/examples/phase_4b_3/two_stage_divider/two_stage_divider.spec.json",
 "cs_mixed": W+"/kicad_mcp/tests/datasets/cross_sheet/mixed_local_and_global.spec.json",
 "cs_two_sheet": W+"/kicad_mcp/tests/datasets/cross_sheet/two_sheet_signal_clean.spec.json",
 "cs_local_routing": W+"/kicad_mcp/tests/datasets/cross_sheet/cross_sheet_with_local_routing.spec.json",
 "rp2040_flash_gpio": W+"/kicad_mcp/tests/datasets/cross_sheet/rp2040_flash_gpio.spec.json",
 "tag_int_antenna": W+"/experiments/asset_tag_ble_2026-07-25/boards/tag_int_antenna/tag_int_antenna.spec.json",
 "tag_pcb_antenna": W+"/experiments/asset_tag_ble_2026-07-25/boards/tag_pcb_antenna/tag_pcb_antenna.spec.json",
 "rp2040_min": W+"/experiments/authoring_ab_1792/runs/rp2040_min/C/rp2040_min.spec.json",
}
only = os.environ.get("ONLY")
logp = out_root / f"build_log_{arm}.json"
log = json.loads(logp.read_text()) if logp.exists() else {}
def sheet_signals(path, spec):
    txt = Path(path).read_text()
    paper = re.search(r'\(paper "([^"]+)"', txt)
    nsym = len(re.findall(r'\(symbol\s*\n?\s*\(lib_id "(?!power:)', txt))
    row = {"paper": paper.group(1) if paper else None, "symbols": nsym}
    for lens in ("production", "eyeball"):
        r = score_schematic_report(str(path), lens=lens, resolve_item_names=False)
        if not r.get("ok", True) and "error" in r:
            row[lens] = {"error": r["error"][:200]}; continue
        kinds = collections.Counter()
        for tier, vs in (r.get("violations") or {}).items():
            for v in vs: kinds[f"{tier}:{v.get('kind')}"] += 1
        row[lens] = {"lex": r.get("lex"), "kinds": dict(kinds)}
    return row
for name, path in SPECS.items():
    if only and name not in only.split(","): continue
    spec = json.load(open(path)); od = out_root / arm / name; od.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    try:
        r = build_project(spec, od, project_name=name, engine="sch_gd", strict_footprints=False, **extra)
        np_ = r.get("netlist_partition", {}) or {}
        subs = r.get("sub_sheets") or []
        sheets = {}
        for f in sorted(od.glob("*.kicad_sch")):
            if f.stem == name: continue
            sheets[f.stem] = sheet_signals(f, spec)
        log[name] = {"ok": r.get("ok"), "s": round(time.time()-t0,1), "netlist_ok": np_.get("ok"), "np_checked": np_.get("checked"),
                     "merged": np_.get("merged"), "split": np_.get("split"),
                     "lever": {s.get("name"): (s.get("lever_selection") or {}).get("reason") for s in subs},
                     "warnings": [w[:160] for w in r.get("warnings", [])][:8], "auto_split": r.get("auto_split"), "sheets": sheets,
                     "error": r.get("error")}
    except Exception as e:
        import traceback
        log[name] = {"ok": False, "s": round(time.time()-t0,1), "error": repr(e)[:400], "tb": traceback.format_exc()[-800:]}
    print(name, json.dumps(log[name])[:900], flush=True)
    logp.write_text(json.dumps(log, indent=1))
