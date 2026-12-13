"""SR-112 measurement — emit-vs-ref defect comparison (MEASUREMENT ONLY).

For every hand-authored reference fixture (a corpus dir with BOTH
``good_placement.kicad_sch`` and ``spec.json``), run the FULL eyeball-truth
diagnose (``corpus_render.diagnose`` — every opt-in detector ON) over either:

  * ``--mode emit`` — the current emitter's output under the RECORDED lever
    combo (the golden-harness fast path, ``golden.emit_fixed``; combo {} when
    no combo-golden is recorded, i.e. the vendor boards), or
  * ``--mode ref``  — the hand-authored ``good_placement.kicad_sch`` itself.

Output is one JSON dict ``{fixture: {lex, kinds, combo|None, error?}}`` where
``kinds`` is a ``"tier:kind" -> count`` histogram over the full violation
list. Run it three times (BEFORE-trio product files / AFTER at HEAD / ref)
and diff the JSONs — see design/sch_gd_112_emit_vs_ref_2026-07-12.md.

Usage (from <repo>/kicad_mcp, venv python):

    python scripts/measure_112_emit_vs_ref.py --mode emit --out after.json \
        [--sch-dir <dir>] [--fixtures a,b,c]
    python scripts/measure_112_emit_vs_ref.py --mode ref  --out ref.json
    python scripts/measure_112_emit_vs_ref.py --mode compare \
        --before before.json --after after.json --ref ref.json

``compare`` prints the BEFORE/AFTER/REF markdown table (lex + the three
SR-107 defect classes) plus per-class totals.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from pathlib import Path


def measure_one(mode: str, fx: str, sch_dir: Path) -> dict:
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification import golden
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    rec: dict = {"mode": mode}
    spec = parse_spec(golden.load_spec(fx), strict=False)
    if mode == "ref":
        sch_path = golden.CORPUS / fx / "good_placement.kicad_sch"
        rec["combo"] = None
    else:
        cp = golden._combo_path(fx)
        combo = json.loads(cp.read_text())["combo"] if cp.exists() else {}
        rec["combo"] = combo
        sch_text = golden.emit_fixed(fx, combo)
        sch_path = sch_dir / f"{fx}.kicad_sch"
        sch_path.write_text(sch_text)
    diag = diagnose(sch_path, spec)
    kinds: dict[str, int] = {}
    for v in diag["violations"]:
        k = f"{v['tier']}:{v['kind']}"
        kinds[k] = kinds.get(k, 0) + 1
    rec["lex"] = diag["lex"]
    rec["kinds"] = dict(sorted(kinds.items()))
    return rec


# The SR-107 trio's target defect classes (kind names, any tier).
TRIO_CLASSES = ("label_inside_body", "label_over_annotation",
                "label_over_pin_text")


def _class_counts(rec: dict) -> dict:
    """kind-name -> count (summed across tiers) for one measurement record."""
    out = {c: 0 for c in TRIO_CLASSES}
    for tk, n in rec.get("kinds", {}).items():
        kind = tk.split(":", 1)[1]
        if kind in out:
            out[kind] += n
    return out


def compare(before_p: str, after_p: str, ref_p: str) -> None:
    runs = {name: json.loads(Path(p).read_text())
            for name, p in (("BEFORE", before_p), ("AFTER", after_p),
                            ("REF", ref_p))}
    fixtures = sorted(set().union(*(r.keys() for r in runs.values())))
    hdr = ("| fixture | BEFORE lex | AFTER lex | REF lex "
           "| lib B→A (ref) | loa B→A (ref) | lopt B→A (ref) |")
    print(hdr)
    print("|" + "---|" * 7)
    totals = {n: {c: 0 for c in TRIO_CLASSES} for n in runs}
    for fx in fixtures:
        cells = []
        cls = {}
        for name in ("BEFORE", "AFTER", "REF"):
            rec = runs[name].get(fx, {})
            if "error" in rec or "lex" not in rec:
                cells.append("ERR")
                cls[name] = None
            else:
                cells.append(str(tuple(rec["lex"])))
                cls[name] = _class_counts(rec)
                for c in TRIO_CLASSES:
                    totals[name][c] += cls[name][c]
        def _mv(c):
            if cls["BEFORE"] is None or cls["AFTER"] is None:
                return "—"
            ref = "?" if cls["REF"] is None else cls["REF"][c]
            return f"{cls['BEFORE'][c]}→{cls['AFTER'][c]} ({ref})"
        print(f"| {fx} | {cells[0]} | {cells[1]} | {cells[2]} | "
              f"{_mv('label_inside_body')} | {_mv('label_over_annotation')} | "
              f"{_mv('label_over_pin_text')} |")
    print()
    for c in TRIO_CLASSES:
        print(f"TOTAL {c}: BEFORE={totals['BEFORE'][c]} "
              f"AFTER={totals['AFTER'][c]} REF={totals['REF'][c]}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=["emit", "ref", "compare"], required=True)
    ap.add_argument("--out", help="output JSON path (emit/ref modes)")
    ap.add_argument("--sch-dir", default=None,
                    help="emit mode: keep emitted .kicad_sch files here")
    ap.add_argument("--fixtures", default=None,
                    help="comma list; default = every ref dir with spec.json")
    ap.add_argument("--before", help="compare mode: BEFORE-trio JSON")
    ap.add_argument("--after", help="compare mode: AFTER-trio JSON")
    ap.add_argument("--ref", help="compare mode: hand-ref JSON")
    args = ap.parse_args()

    if args.mode == "compare":
        compare(args.before, args.after, args.ref)
        return 0
    if not args.out:
        ap.error("--out is required for emit/ref modes")

    from kicad_mcp.authoring.sch_gd.verification import golden

    if args.fixtures:
        fixtures = [f for f in args.fixtures.split(",") if f]
    else:
        fixtures = sorted(
            p.parent.name
            for p in golden.CORPUS.glob("*/good_placement.kicad_sch")
            if (p.parent / "spec.json").exists())

    from kicad_mcp.scratch_dir import out_dir_or_scratch

    # --sch-dir is a declared keep ("keep emitted .kicad_sch files here"); the
    # fallback is scratch the measurement consumes in-process (SR-885).
    sch_dir = out_dir_or_scratch(args.sch_dir, prefix="m112_")

    results: dict = {}
    for fx in fixtures:
        t0 = time.time()
        try:
            results[fx] = measure_one(args.mode, fx, sch_dir)
            print(f"  OK  {fx:28s} lex={tuple(results[fx]['lex'])} "
                  f"({time.time()-t0:.1f}s)", flush=True)
        except Exception as e:  # measurement must survive vendor-board faults
            results[fx] = {"mode": args.mode, "error": repr(e)}
            print(f"  ERR {fx:28s} {e!r} ({time.time()-t0:.1f}s)", flush=True)
            traceback.print_exc()

    Path(args.out).write_text(json.dumps(results, indent=2) + "\n")
    n_err = sum(1 for r in results.values() if "error" in r)
    print(f"wrote {args.out}: {len(results)} fixtures, {n_err} errors")
    return 0


if __name__ == "__main__":
    sys.exit(main())
