"""SR-1722 stage 1, measured: place_best_by_nuisance on the frontier boards, judged by
router_bench's FR pipeline (escape stamp -> FR -> pours -> refill -> DRC in place)."""
import hashlib, json, shutil, sys, time
from pathlib import Path
sys.path.insert(0, "scripts")
import router_bench as RB
from render_nogold_placements import _load
from render_nogold_wiring import _route_plan
from kicad_mcp.authoring.recipes.place_nuisance import place_best_by_nuisance
from kicad_mcp.authoring.pcb.placement_portfolio import grade as recipe_grade

W = Path(sys.argv[1]); out = open(W / "measure.jsonl", "a"); cli = RB.KiCadCli()
class _A: engines, krt_dir, fr_jar, timeout = ["fr"], None, None, 1800.0
fr = RB.engine_table(_A())["fr"]

def judge(pcb, ctxbase, tag):
    d = pcb.parent / f"judge_{tag}"; d.mkdir(exist_ok=True)
    pre = d / "pre.kicad_pcb"; RB._copy_pair(pcb, pre)
    sw = RB.generate_sw_escape(ctxbase["bound"], ctxbase["circuit"], pre)
    RB.stamp_fixed_wiring_file(pre, sw, RB.generate_return_vias(ctxbase["bound"], ctxbase["circuit"], pre, cli=cli))
    ctx = {**ctxbase, "pre": pre, "baseline": RB._drc_census(cli, pre, pre)}
    routed = d / "fr.kicad_pcb"; row = fr(pre, routed, ctx)
    if row.get("ok") and routed.exists():
        row.update(RB.grade(routed, ctx, cli))
    return {k: row.get(k) for k in ("unconnected", "net_new_errors", "net_new_floor", "drc_kinds", "vias", "track_mm", "route_secs")}

for b in sys.argv[2:]:
    stem, module = RB.resolve(b)
    spec, recipe, bound, lib = _load(b, stem, module)
    rec = json.loads((RB.LIB / f"{stem}.json").read_text())
    rspec, kw, _ = _route_plan(spec, rec)
    circuit = RB.parse_spec(rspec, strict=True)
    bnd = bound[0] if isinstance(bound, (list, tuple)) else bound
    t0 = time.time()
    sel = place_best_by_nuisance(rspec, [rec], bnd, out_dir=W / b, project_name=b, part=getattr(recipe, "name", ""),
                                 extra_lib_symbols=lib, k=8, signal_taxonomy=True, **kw)
    secs = round(time.time() - t0, 1)
    base = {"circuit": circuit, "recipe": recipe, "bound": bound, "route_nets": kw.get("route_nets"), "stem": stem}
    row = {"board": b, "adopted": sel.adopted, "chosen": sel.chosen, "reason": sel.reason, "select_secs": secs,
           "census": sel.census()}
    d0 = sel.candidates[0]
    row["default"] = {"probe_unrouted": d0.unrouted, "pm": d0.placement_mean, "grade": recipe_grade(d0.pcb, rspec, rec),
                      **judge(d0.pcb, base, "default")}
    if sel.adopted:
        w = sel.candidates[sel.chosen]
        row["winner"] = {"idx": w.idx, "member": w.member, "pack_order": w.pack_order, "probe_unrouted": w.unrouted,
                         "pm": w.placement_mean, "grade": recipe_grade(w.pcb, rspec, rec), **judge(w.pcb, base, "winner")}
    out.write(json.dumps(row, default=str) + "\n"); out.flush()
    print(json.dumps({k: row.get(k) for k in ("board", "adopted", "chosen", "select_secs", "default", "winner")}, default=str)[:900], flush=True)
