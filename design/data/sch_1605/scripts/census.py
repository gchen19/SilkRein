"""census.py <flag> <corpus_dir> <out.json> — SR-1546-method census of one reporter flag.

Per sheet (corpus pick/{} emits at recorded combos + the hand references):
  prod        score_schematic defaults (production lens) — flag absent: control
  prod_on     production + flag (hypothetical: what a default flip would do)
  eye_before  EYEBALL_SCORE_KWARGS minus the flag
  eye_after   EYEBALL_SCORE_KWARGS with the flag
  pin_before/pin_after  eyeball with detect_ink_overlaps=False (the frame every
              emission-deciding diagnose call pins) — must be identical.
"""
import hashlib
import json
import sys
import traceback
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS

FLAG, CORPUS, OUT = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
HAND = Path(__import__("kicad_mcp").__file__).resolve().parents[1] / "tests" / "datasets" / "hand_authored_references"

AFTER = {**EYEBALL_SCORE_KWARGS, FLAG: True}
BEFORE = {k: v for k, v in AFTER.items() if k != FLAG}


def digest(sc) -> str:
    rows = sorted(json.dumps(v.to_dict(), sort_keys=True) for v in sc.all())
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()[:16]


def hits(before, after):
    b = {json.dumps(v.to_dict(), sort_keys=True) for v in before.all()}
    return [v.to_dict() for v in after.all() if json.dumps(v.to_dict(), sort_keys=True) not in b]


def row(sch, spec, extra):
    r = {}
    prod = score_schematic(sch, spec=spec, **extra)
    prod_on = score_schematic(sch, spec=spec, **extra, **{FLAG: True})
    eb = score_schematic(sch, spec=spec, **extra, **BEFORE)
    ea = score_schematic(sch, spec=spec, **extra, **AFTER)
    pb = score_schematic(sch, spec=spec, **extra, **{**BEFORE, "detect_ink_overlaps": False})
    pa = score_schematic(sch, spec=spec, **extra, **{**AFTER, "detect_ink_overlaps": False})
    r["prod"] = list(prod.lex_tuple()); r["prod_digest"] = digest(prod)
    r["prod_on"] = list(prod_on.lex_tuple()); r["prod_on_hits"] = hits(prod, prod_on)
    r["eye_before"] = list(eb.lex_tuple()); r["eye_after"] = list(ea.lex_tuple())
    r["eye_hits"] = hits(eb, ea)
    r["pinned_identical"] = digest(pb) == digest(pa)
    return r


res = {"flag": FLAG, "corpus": {}, "hand": {}}
for fxdir in sorted(p for p in CORPUS.iterdir() if p.is_dir()):
    fx = fxdir.name
    try:
        spec = parse_spec(load_spec(fx), strict=False)
    except Exception:
        spec = None
    for sch in sorted(fxdir.glob("*.kicad_sch")):
        try:
            r = row(sch, spec, {})
        except Exception as e:  # noqa: BLE001
            r = {"error": f"{type(e).__name__}: {e}", "tb": traceback.format_exc()[-800:]}
        res["corpus"][f"{fx}/{sch.stem}"] = r
        if r.get("eye_hits") or r.get("prod_on_hits") or "error" in r:
            print(fx, sch.stem, r.get("eye_before"), "->", r.get("eye_after"),
                  "prod", r.get("prod"), "->", r.get("prod_on"), r.get("error", ""), flush=True)
for d in sorted(p for p in HAND.iterdir() if p.is_dir()):
    sch = d / "good_placement.kicad_sch"
    if not sch.exists():
        continue
    spec = None
    if (d / "spec.json").exists():
        try:
            spec = parse_spec(json.loads((d / "spec.json").read_text()), strict=False)
        except Exception:
            spec = None
    try:
        r = row(sch, spec, {"crossing_needs_junction": True})
        r["has_spec"] = spec is not None
    except Exception as e:  # noqa: BLE001
        r = {"error": f"{type(e).__name__}: {e}"}
    res["hand"][d.name] = r
    if r.get("eye_hits") or r.get("prod_on_hits") or "error" in r:
        print("HAND", d.name, r.get("eye_before"), "->", r.get("eye_after"),
              "prod", r.get("prod"), "->", r.get("prod_on"), r.get("error", ""), flush=True)


def tot(group, key):
    s = [0, 0, 0, 0]
    for r in group.values():
        if key in r:
            s = [a + b for a, b in zip(s, r[key])]
    return s


for g in ("corpus", "hand"):
    grp = res[g]
    picks = {k: v for k, v in grp.items() if g == "hand" or k.endswith("/pick")}
    print(f"[{g}] n={len(grp)} sheets; picks/refs n={len(picks)}")
    for key in ("prod", "prod_on", "eye_before", "eye_after"):
        print(f"   {key:10s} all={tot(grp, key)} picks={tot(picks, key)}")
    print("   eye movers:", sum(1 for r in grp.values() if r.get("eye_hits")),
          " prod_on movers:", sum(1 for r in grp.values() if r.get("prod_on_hits")),
          " pinned identical:", sum(1 for r in grp.values() if r.get("pinned_identical")), "/", len(grp),
          " errors:", sum(1 for r in grp.values() if "error" in r))
OUT.write_text(json.dumps(res, indent=1))
print("wrote", OUT)
