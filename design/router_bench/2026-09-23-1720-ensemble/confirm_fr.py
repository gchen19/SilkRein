"""SR-1720 follow-up: does the KRT-best nuisance member also win under Freerouting,
and does it keep the recipe grade? Default (m0) vs KRT-best vs KRT-worst, height arm."""
import hashlib, json, sys, time
from pathlib import Path
sys.path.insert(0, "scripts")
import ensemble_ab as E
RB = E.RB
from kicad_mcp.authoring.pcb.placement_portfolio import grade as recipe_grade
from kicad_mcp.autorouter.freerouting import freerouting_busy

S = Path(sys.argv[1]); rows = [json.loads(l) for l in open(S / "pf.jsonl")]
boards = sys.argv[2:]; REPS = 2
cli = RB.KiCadCli()
class _A: engines, krt_dir, fr_jar, timeout = ["fr"], None, None, 1800.0
fr = RB.engine_table(_A())["fr"]
out = open(S / "confirm_fr.jsonl", "a")
for b in boards:
    h = sorted((r for r in rows if r["board"] == b and r["arm"] == "height"), key=lambda r: r["member"])
    best = min(h, key=lambda r: (r["net_new_floor"], r["unconnected"], r["member"]))
    worst = max(h, key=lambda r: (r["net_new_floor"], r["unconnected"], -r["member"]))
    picks = {"default": h[0], "krt_best": best, "krt_worst": worst}
    from render_nogold_placements import _load
    from render_nogold_wiring import _route_plan
    stem, module = RB.resolve(b)
    spec, recipe, bound, lib = _load(b, stem, module)
    rec = json.loads((RB.LIB / f"{stem}.json").read_text())
    rspec, build_kw, _ = _route_plan(spec, rec)
    circuit = RB.parse_spec(rspec, strict=True)
    for role, r in picks.items():
        pre = S / "pf" / b / f"m{r['member']}" / "height" / "pre.kicad_pcb"
        ctx = {"pre": pre, "circuit": circuit, "recipe": recipe, "bound": bound,
               "route_nets": build_kw.get("route_nets"), "stem": stem,
               "baseline": RB._drc_census(cli, pre, pre)}
        g = recipe_grade(pre, rspec, rec)
        for rep in range(REPS):
            while freerouting_busy():
                time.sleep(20)
            routed = pre.parent / f"fr{rep}.kicad_pcb"
            row = {"board": b, "role": role, "member": r["member"], "nuisance": r["nuisance"],
                   "krt_floor": r["net_new_floor"], "placement_mean": g, "rep": rep}
            try:
                row.update(fr(pre, routed, ctx))
                if row.get("ok") and routed.exists():
                    row.update(RB.grade(routed, ctx, cli))
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"[:300]
            out.write(json.dumps(row, default=str) + "\n"); out.flush()
            print(json.dumps({k: row.get(k) for k in ("board", "role", "member", "krt_floor",
                  "placement_mean", "rep", "unconnected", "net_new_errors", "net_new_floor", "error")}), flush=True)
