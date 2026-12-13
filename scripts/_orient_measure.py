"""Measure baseline (lever-off) and lever-on metrics across all fixtures.

Usage:
  PYTHONHASHSEED=0 PYTHONPATH=<orient>/kicad_mcp python3 scripts/_orient_measure.py [on|off|both]
"""
import json
import sys
import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd import serialize as ser
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import detect_wire_hygiene
from kicad_mcp.authoring.sch.boundary_score import score_pool
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch

FIX = Path(__file__).parent.parent / "kicad_mcp" / "tests" / "datasets" / "hand_authored_references"
FIXTURES = sorted(d.name for d in FIX.iterdir() if (d / "spec.json").exists())


def measure(name, lever):
    spec = json.loads((FIX / name / "spec.json").read_text())
    kw = {"connection_aware_orient": True} if lever else {}
    res = _run_once(spec, **kw)
    with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as f:
        out = Path(f.name)
    ser.serialize_to_file(res.geometry, res.parts, res.catalog, out, center_on_page=True)
    hyg = detect_wire_hygiene(out)
    pool = build_pool_from_sch(out)
    sc = score_pool(pool)
    lex = sc.lex_key() if hasattr(sc, "lex_key") else (
        len(sc.lethal), len(sc.hard), len(sc.soft), len(sc.cosmetic))
    out.unlink()
    return lex, hyg.wire_cross, hyg.wire_over_pin_stub, hyg.wire_through_body


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "both"
    print(f"{'fixture':24s} | {'mode':4s} | {'lex':18s} | xcross | pinstub | thrubody")
    print("-" * 80)
    todo = []
    if mode in ("off", "both"):
        todo.append((False, "off"))
    if mode in ("on", "both"):
        todo.append((True, "on"))
    for name in FIXTURES:
        for lv, tg in todo:
            try:
                lex, xc, ps, tb = measure(name, lv)
                print(f"{name:24s} | {tg:4s} | {str(lex):18s} | {xc:6d} | {ps:7d} | {tb:8d}")
            except Exception as e:
                import traceback
                traceback.print_exc()
                print(f"{name:24s} | {tg:4s} | ERROR: {type(e).__name__}: {e}")
        print()


if __name__ == "__main__":
    main()
