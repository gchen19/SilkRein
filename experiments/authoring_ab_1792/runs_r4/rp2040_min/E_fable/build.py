"""Arm E build driver: build_project on my spec, dump the draw report, render the schematic.

usage: build.py [--pcb] [--tag NAME]
  --pcb   also run place_board=True (reads rp2040_min.constraints.json) + pours
"""
import json, sys, time, pathlib, argparse

ap = argparse.ArgumentParser()
ap.add_argument("--pcb", action="store_true")
ap.add_argument("--tag", default=None)
ap.add_argument("--out", default=None)
args = ap.parse_args()

HERE = pathlib.Path(__file__).resolve().parent
if "--out" in sys.argv:
    HERE = pathlib.Path(sys.argv[sys.argv.index("--out") + 1]).resolve()
spec = json.loads((pathlib.Path(__file__).resolve().parent / "rp2040_min.spec.json").read_text())

from kicad_mcp.tools import authoring

t0 = time.time()
kw = dict(preserve_edits=False, auto_split=False)
if args.pcb:
    kw.update(place_board=True, generate_pours=True, pour_thermal=False, pour_clearance_mm=0.3)
try:
    r = authoring.build_project(spec, str(HERE), "rp2040_min", **kw)
except Exception as e:  # refusals carry the diagnosis in the message
    print("BUILD RAISED:", type(e).__name__, str(e)[:4000])
    sys.exit(2)
dt = time.time() - t0

tag = args.tag or time.strftime("%H%M%S")
(HERE / f"build_result_{tag}.json").write_text(json.dumps(r, indent=1, default=str))

print(f"ok={r.get('ok')} engine={r.get('engine')} wall={dt:.0f}s")
print("files:", r.get("files") or {k: r.get(k) for k in ("sch", "pcb", "pro") if k in r})
print("\n== warnings ==")
for w in r.get("warnings", []):
    print(" -", str(w)[:300])
d = r.get("draw") or {}
print("\n== draw entries ==")
for i, e in enumerate(d.get("entries", [])):
    dec = e.get("decision")
    mark = "  " if dec in ("posed", "placed", "honoured", "ok") else "!!"
    print(f"{mark} [{i:2d}] {dec:10s} {str(e.get('entry') or e.get('ref') or e.get('anchor') or '')[:60]:60s} {str(e.get('rationale') or '')[:200]}")
for k in ("retracted", "drift", "stretched"):
    if d.get(k):
        print(f"-- {k}:", json.dumps(d[k], default=str)[:1500])
print("\n== lever_selection ==", json.dumps(r.get("lever_selection"), default=str)[:400])
print("== layer2 engaged ==", [x.get("template") for x in (r.get("layer2") or {}).get("engaged", [])])
for k in ("lethal_wire_on_pin", "lethal_visual_short", "lethal_wire_on_body"):
    v = r.get(k)
    if isinstance(v, dict):
        print(k, {kk: vv for kk, vv in v.items() if kk != "items"}, "items:", json.dumps(v.get("items"), default=str)[:600])
    else:
        print(k, str(v)[:300])
print("netlist_partition:", json.dumps(r.get("netlist_partition"), default=str)[:500])
if args.pcb:
    pr = r.get("placement") or {}
    print("placement keys:", list(pr.keys())[:30])
    for k in ("outline_fit", "legal", "board_score", "fixed", "locked", "warnings"):
        if k in pr:
            print(" ", k, json.dumps(pr[k], default=str)[:800])
    print("skipped_parts:", r.get("skipped_parts"))

# render
rend = HERE / "renders"
rend.mkdir(exist_ok=True)
png = rend / f"sch_{tag}.png"
rr = authoring.render_schematic(str(HERE / "rp2040_min.kicad_sch"), str(png), dpi=110)
print("render:", rr.get("ok"), rr.get("png") or rr.get("out_png") or png, rr.get("error") or "")
