#!/usr/bin/env python
"""SR-1261 recorder: the SHIP-frame lex for every corpus fixture — the numbers a
soft/cosmetic floor would freeze.

Frame matters (SR-628): the corpus lethal floor asserts on ``shipped_lex`` (the
final-emit args build_project ships), NOT the selector's cheap score-frame. A
soft floor must use the SAME frame or it freezes a fiction. Cost class is one
fixed-combo emit per fixture through the verification emit cache — the same as
the existing floor, which is explicitly NOT slow-marked.

Prints a paste-ready ``_SOFT_COSMETIC_FLOOR`` block for
``tests/test_sch_gd_corpus_lethal_floor.py`` and writes the raw JSON beside it.

Recorded 2026-09-04 on main @ c235d238, i.e. AFTER SR-1290 made
``drop_hidden_pin_names`` the production default. Re-record only with the diff
reviewed: the gate is two-sided, so an improvement fails too, on purpose.

Usage (from ``kicad_mcp/``):

    .venv/bin/python scripts/soft_cosmetic_floor_1261.py <out_dir>
"""
import json, sys, time
from pathlib import Path
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.invariants import shipped_lex, load_spec

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
OUT.mkdir(parents=True, exist_ok=True)
fixtures = gh.list_fixtures()
rows, t0 = {}, time.time()
for i, fx in enumerate(fixtures, 1):
    cp = gh._combo_path(fx)
    combo = json.loads(cp.read_text())["combo"] if cp.exists() else {}
    t1 = time.time()
    try:
        lex = shipped_lex(load_spec(fx), combo)
    except Exception as e:
        print(f"[{i:3d}/{len(fixtures)}] ERR {fx}: {e!r}", flush=True); continue
    dt = time.time() - t1
    rows[fx] = {"lex": list(lex) if lex else None, "secs": round(dt, 1)}
    print(f"[{i:3d}/{len(fixtures)}] {fx:36s} {lex}  {dt:6.1f}s", flush=True)

(OUT / "soft_floor_1261.json").write_text(json.dumps(rows, indent=2, sort_keys=True) + "\n")
ok = [r for r in rows.values() if r["lex"]]
total = time.time() - t0
print(f"\n{len(ok)}/{len(fixtures)} scored in {total/60:.1f} min "
      f"(mean {total/max(len(ok),1):.1f}s/fixture)", flush=True)
lh = sum(1 for r in ok if tuple(r["lex"][:2]) != (0, 0))
print(f"fixtures with non-zero LETHAL/HARD: {lh}", flush=True)
print(f"corpus SOFT total    : {sum(r['lex'][2] for r in ok)}", flush=True)
print(f"corpus COSMETIC total: {sum(r['lex'][3] for r in ok)}", flush=True)
slow = sorted(((r['secs'], fx) for fx, r in rows.items() if r.get('secs')), reverse=True)[:6]
print("slowest fixtures:", [(fx, s) for s, fx in slow], flush=True)

print("\n--- paste-ready _SOFT_COSMETIC_FLOOR block ---")
for _fx in sorted(rows):
    _lex = rows[_fx]["lex"]
    if _lex:
        print(f'    "{_fx}": ({_lex[2]}, {_lex[3]}),')
