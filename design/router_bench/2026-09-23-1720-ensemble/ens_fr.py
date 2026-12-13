"""SR-1720: re-judge the power_flow ensemble with FREERouting (the production router)
on the SAME pre-route boards ensemble_ab.py built. One rep: FR was identical across
reps on 12/12 pairs in confirm_fr.jsonl. Rows are ensemble_ab-shaped (engine='fr')."""
import json, sys, time
from pathlib import Path
sys.path.insert(0, "scripts")
import ensemble_ab as E
RB = E.RB
from kicad_mcp.authoring.pcb.placement_portfolio import grade as recipe_grade
from kicad_mcp.autorouter.freerouting import freerouting_busy
from render_nogold_placements import _load
from render_nogold_wiring import _route_plan

S = Path(sys.argv[1]); src = [json.loads(l) for l in open(S / "pf.jsonl")]
cli = RB.KiCadCli()
class _A: engines, krt_dir, fr_jar, timeout = ["fr"], None, None, 1800.0
fr = RB.engine_table(_A())["fr"]
out = open(S / "pf_fr.jsonl", "a")
for b in sys.argv[2:]:
    stem, module = RB.resolve(b)
    spec, recipe, bound, lib = _load(b, stem, module)
    rec = json.loads((RB.LIB / f"{stem}.json").read_text())
    rspec, build_kw, _ = _route_plan(spec, rec)
    circuit = RB.parse_spec(rspec, strict=True)
    for r in sorted((x for x in src if x["board"] == b), key=lambda x: (x["member"], x["arm"])):
        pre = S / "pf" / b / f"m{r['member']}" / r["arm"] / "pre.kicad_pcb"
        ctx = {"pre": pre, "circuit": circuit, "recipe": recipe, "bound": bound,
               "route_nets": build_kw.get("route_nets"), "stem": stem,
               "baseline": RB._drc_census(cli, pre, pre)}
        row = {k: r[k] for k in ("board", "member", "nuisance", "lever", "arm", "pre_sha")}
        row["engine"] = "fr"
        row["placement_mean"] = recipe_grade(pre, rspec, rec)
        while freerouting_busy():
            time.sleep(20)
        routed = pre.parent / "fr_ens.kicad_pcb"
        try:
            row.update(fr(pre, routed, ctx))
            if row.get("ok") and routed.exists():
                row.update(RB.grade(routed, ctx, cli))
        except Exception as exc:
            row["error"] = f"{type(exc).__name__}: {exc}"[:300]
        out.write(json.dumps(row, default=str) + "\n"); out.flush()
        print(json.dumps({k: row.get(k) for k in ("board", "member", "arm", "unconnected",
              "net_new_errors", "placement_mean", "error")}), flush=True)
