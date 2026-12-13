"""R4/R5/R6 scope diagnostic (2026-05-31): annotation + net-label PLACEMENT.

Per fixture, score OURS (run_on_spec → serialize) and GOLD (hand_wired.kicad_sch)
through the production boundary scorer, and tally the annotation/label-placement
violation kinds OURS vs GOLD. A rule is only worth pursuing where gold ≤ ours on
the kind it targets (the gold-anchored validation bar). Measurement only.

Targeted kinds:
  R4 — annotation_over_foreign_body (refdes/value over a neighbour body),
       label_over_annotation (a net label crashing a refdes/value box)
  R5 — (grouping/side — measured separately as refdes↔value distance)
  R6 — label_over_pin_text, structural_pin_label (net label on a body/pin band),
       label_over_foreign_wire
Plus the diffuse soft kinds for context: sub_threshold_graze.
"""
from __future__ import annotations

import json
import tempfile
from collections import Counter
from pathlib import Path

from kicad_mcp.authoring.sch.boundary_score import score_pool
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize

FIX_DIR = Path(__file__).resolve().parents[1] / "tests" / "datasets" / "hand_authored_references"
FIXTURES = sorted(p.name for p in FIX_DIR.iterdir() if (p / "spec.json").exists())

# kinds we care about for R4/R5/R6
KINDS = [
    "annotation_over_foreign_body",
    "label_over_annotation",
    "label_over_pin_text",
    "structural_pin_label",
    "label_over_foreign_wire",
    "inter_net_label_overlap",
    "sub_threshold_graze",
    "same_net_label_overlap",
]


def _counts(pool) -> tuple[Counter, tuple]:
    sc = score_pool(pool, detect_net_merge=True)
    c = Counter(str(v.kind.value if hasattr(v.kind, "value") else v.kind) for v in sc.all())
    return c, sc.lex_tuple()


def score_ours(fx: str) -> tuple[Counter, tuple]:
    spec = json.loads((FIX_DIR / fx / "spec.json").read_text())
    res = run_on_spec(spec)
    text = serialize(res.geometry, res.parts, res.catalog,
                     driven_power_nets=res.driven_power_nets)
    with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as fh:
        fh.write(text)
        p = fh.name
    try:
        return _counts(build_pool_from_sch(p))
    finally:
        Path(p).unlink(missing_ok=True)


def score_gold(fx: str) -> tuple[Counter, tuple]:
    gold = FIX_DIR / fx / "hand_wired.kicad_sch"
    if not gold.exists():
        return Counter(), (0, 0, 0, 0)
    return _counts(build_pool_from_sch(str(gold)))


def main() -> None:
    tot = Counter()
    totg = Counter()
    print(f"{'fixture':24} {'kind':30} {'OURS':>5} {'GOLD':>5} {'Δ(ours-gold)':>12}")
    for fx in FIXTURES:
        oc, olex = score_ours(fx)
        gc, glex = score_gold(fx)
        print(f"\n## {fx}   ours lex={olex}  gold lex={glex}")
        for k in KINDS:
            o, g = oc.get(k, 0), gc.get(k, 0)
            if o or g:
                flag = "  <-- ours worse" if o > g else ("" if o == g else "  (gold worse)")
                print(f"  {'':22} {k:30} {o:>5} {g:>5} {o-g:>+12}{flag}")
        tot.update(oc)
        totg.update(gc)
    print("\n===== CORPUS TOTALS (targeted kinds) =====")
    print(f"{'kind':30} {'OURS':>5} {'GOLD':>5} {'Δ':>6}")
    for k in KINDS:
        o, g = tot.get(k, 0), totg.get(k, 0)
        if o or g:
            print(f"{k:30} {o:>5} {g:>5} {o-g:>+6}")


if __name__ == "__main__":
    main()
