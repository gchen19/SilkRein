"""#908: the driver of ../2026-09-28-1775-krt-repin/, with the hole guard for a tag that
ends in "guard". Run it from kicad_mcp/ of the checkout under test: `eval.py build --work W`,
then `eval.py route --work W --krt <KRT checkout> --tag new --out rows.jsonl [boards]`."""
import argparse, hashlib, json, re, shutil, sys, time
from pathlib import Path
sys.path.insert(0, "scripts")
import router_bench as RB

BOARDS = ["ams1117", "lm2662", "lmr33630", "max38641", "tps25810", "tps61235", "bq25622",
          "tps546c23", "adp5052", "tps65263", "solar_charger"]
REPS2 = {"tps546c23", "adp5052", "tps65263", "solar_charger", "bq25622"}

def build(name, work, cli):
    bdir = work / name; bdir.mkdir(parents=True, exist_ok=True); pre = bdir / "pre.kicad_pcb"
    if name == "solar_charger":
        from kicad_mcp.autorouter.tools import strip_tracks_and_vias
        src = RB.PKG.parent / "solar_charger" / "solar_charger.kicad_pcb"
        if not pre.exists():
            strip_tracks_and_vias(src, pre)
            s = pre.read_text(); pre.write_text(re.sub(r'\n\t\t\(filled_polygon\b.*?\n\t\t\)', '', s, flags=re.S))
            shutil.copy(src.with_suffix(".kicad_pro"), pre.with_suffix(".kicad_pro"))
        ctx = {"pre": pre, "circuit": None, "recipe": None, "bound": None, "route_nets": None}
    else:
        from render_nogold_placements import _load
        from render_nogold_wiring import _route_plan
        stem, module = RB.resolve(name)
        spec, recipe, bound, lib = _load(name, stem, module)
        rec = json.loads((RB.LIB / f"{stem}.json").read_text())
        rspec, kw, _ = _route_plan(spec, rec)
        circuit = RB.parse_spec(rspec, strict=True)
        ctx = {"pre": pre, "circuit": circuit, "recipe": recipe, "bound": bound, "route_nets": kw.get("route_nets")}
        if not pre.exists():
            res = RB.build_project(rspec, bdir / "build", project_name=name, place_board=True, layout_recipes=[rec],
                                   extra_lib_symbols=lib, signal_taxonomy=True, schematic=False, **kw)
            placed = Path(res["files"]["pcb"])
            sw = RB.generate_sw_escape(bound, circuit, placed)
            RB.stamp_fixed_wiring_file(placed, sw, RB.generate_return_vias(bound, circuit, placed, cli=cli))
            RB._copy_pair(placed, pre)
    ctx["baseline"] = RB._drc_census(cli, pre, pre)
    ctx["pre_sha"] = hashlib.sha256(pre.read_bytes()).hexdigest()[:16]
    return ctx

ap = argparse.ArgumentParser(); ap.add_argument("mode"); ap.add_argument("--work"); ap.add_argument("--krt")
ap.add_argument("--tag"); ap.add_argument("--out"); ap.add_argument("boards", nargs="*")
a = ap.parse_args(); work = Path(a.work); cli = RB.KiCadCli(); boards = a.boards or BOARDS
if a.mode == "build":
    for b in boards:
        t0 = time.time(); c = build(b, work, cli)
        print(json.dumps({"board": b, "pre_sha": c["pre_sha"], "baseline": c["baseline"]["floor"], "secs": round(time.time()-t0,1)}), flush=True)
else:
    out = open(a.out, "a")
    for b in boards:
        ctx = build(b, work, cli)
        for rep in range(2 if b in REPS2 and not a.tag.endswith("guard") else 1):
            routed = work / b / f"{a.tag}.rep{rep}.kicad_pcb"
            for f in (routed, routed.with_suffix(".kicad_pro")):
                if f.exists(): f.unlink()
            row = {"board": b, "krt": a.tag, "rep": rep, "pre_sha": ctx["pre_sha"]}
            try:
                row.update(RB.route_krt_backend(ctx["pre"], routed, ctx, 2400.0, krt_dir=Path(a.krt), guard=a.tag.endswith("guard")))
                if row.get("ok") and routed.exists():
                    row.update(RB.grade(routed, ctx, cli))
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"[:300]
            out.write(json.dumps(row, default=str) + "\n"); out.flush()
            print(json.dumps({k: row.get(k) for k in ("board","krt","rep","ok","engine_version","unconnected","net_new_errors","drc_kinds","route_secs","reason","error")}, default=str), flush=True)
