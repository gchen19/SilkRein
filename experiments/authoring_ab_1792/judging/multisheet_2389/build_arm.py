import json, sys, time, os
from pathlib import Path
from kicad_mcp.authoring import build_project
out_root = Path(sys.argv[1]); extra = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
SPECS = {
 "rp2040_min": "/home/user/SilkRoute/experiments/authoring_ab_1792/runs/rp2040_min/C/rp2040_min.spec.json",
 "tag_pcb_antenna": "/home/user/SilkRoute/experiments/asset_tag_ble_2026-07-25/boards/tag_pcb_antenna/tag_pcb_antenna.spec.json",
 "tag_int_antenna": "/home/user/SilkRoute/experiments/asset_tag_ble_2026-07-25/boards/tag_int_antenna/tag_int_antenna.spec.json",
 "cs_local_routing": "/home/user/SilkRoute/kicad_mcp/tests/datasets/cross_sheet/cross_sheet_with_local_routing.spec.json",
 "cs_mixed": "/home/user/SilkRoute/kicad_mcp/tests/datasets/cross_sheet/mixed_local_and_global.spec.json",
 "cs_power_rail": "/home/user/SilkRoute/kicad_mcp/tests/datasets/cross_sheet/multi_sheet_power_rail.spec.json",
 "cs_two_sheet": "/home/user/SilkRoute/kicad_mcp/tests/datasets/cross_sheet/two_sheet_signal_clean.spec.json",
}
only = os.environ.get("ONLY")
log = {}
for name, path in SPECS.items():
    if only and name not in only.split(","): continue
    spec = json.load(open(path)); od = out_root / name; od.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    try:
        r = build_project(spec, od, project_name=name, engine="sch_gd", strict_footprints=False, **extra)
        ok = r.get("ok"); np = r.get("netlist_partition", {})
        subs = [s.get("name") for s in (r.get("sub_sheets") or [])]
        log[name] = {"ok": ok, "s": round(time.time()-t0,1), "sub_sheets": subs, "netlist_ok": np.get("ok"), "np_checked": np.get("checked"),
                     "merged": np.get("merged"), "split": np.get("split"), "renamed": (np.get("renamed") or [])[:3],
                     "warnings": [w[:120] for w in r.get("warnings", [])][:6], "auto_split": r.get("auto_split")}
    except Exception as e:
        log[name] = {"ok": False, "s": round(time.time()-t0,1), "error": repr(e)[:400]}
    print(name, json.dumps(log[name])[:600], flush=True)
    (out_root / "build_log.json").write_text(json.dumps(log, indent=1))
