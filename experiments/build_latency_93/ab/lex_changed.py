"""#93 (after SR-3463) — lex (diagnose, ink lens OFF and ON, and the production scorer) of every
sheet a variant changed, base vs variant, plus renders of both.

    PYTHONPATH=<tree>/kicad_mcp python lex_changed.py RUN_ROOT base VARIANT [VARIANT...] --out lex.json

Golden sheets are scored against the fixture's spec; a panel sheet against the
build's own spec in ``build_latency_3260/cases``. Renders go to
``kicad_mcp/renders/schematic/<date>/ol93-<variant>-<build>/`` (render-outputs).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import kicad_mcp  # noqa: F401 — path setup

from compare import load

HERE = os.path.dirname(os.path.abspath(__file__))


def spec_for(kind: str, name: str):
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch_gd.verification import golden
    if kind == "golden":
        return parse_spec(golden.load_spec(name), strict=False)
    case, n = name.split("#")
    cases = json.load(open(os.path.join(HERE, "..", "..", "build_latency_3260", "cases", f"{case}.json")))
    b = next(b for b in cases["builds"] if str(b["n"]) == n)
    return parse_spec(b["spec"], strict=False)


def sheet_path(root, label, kind, name, rel):
    if kind == "golden":
        return Path(root) / label / "golden" / "sch" / f"{name}.kicad_sch"
    case, n = name.split("#")
    return Path(root) / label / "panel" / "sch" / f"{case}_{n}" / rel


def lexes(path: Path, spec) -> dict:
    from silkroute.schematic.authoring.sch.boundary_score import score_schematic
    from silkroute.schematic.authoring.sch_gd.verification.corpus_render import diagnose
    sc = score_schematic(path, spec=spec)
    return {"diag_ink_off": list(diagnose(path, spec, ink_overlaps=False)["lex"]),
            "diag_ink_on": list(diagnose(path, spec, ink_overlaps=True)["lex"]),
            "production": [len(sc.lethal), len(sc.hard), len(sc.soft), len(sc.cosmetic)]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("base")
    ap.add_argument("variants", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-render", action="store_true")
    a = ap.parse_args()
    from kicad_mcp.render_dir import category_render_dir
    from silkroute.core.rendering import render_schematic
    base = load(a.root, a.base)
    rows = []
    for lb in a.variants:
        run = load(a.root, lb)
        for k, row in sorted(run.items()):
            b = base.get(k)
            if b is None or row["sch"] == b["sch"]:
                continue
            kind, name = k
            spec = spec_for(kind, name)
            for rel in sorted(set(row["sch"]) | set(b["sch"])):
                if row["sch"].get(rel) == b["sch"].get(rel):
                    continue
                rec = {"variant": lb, "build": name, "sheet": rel,
                       "combo_base": b["combo"], "combo_variant": row["combo"]}
                for side, label in (("base", a.base), ("variant", lb)):
                    p = sheet_path(a.root, label, kind, name, rel)
                    if not p.exists():
                        rec[side] = "missing"
                        continue
                    rec[side] = lexes(p, spec)
                    if not a.no_render:
                        tag = f"ol93-{lb}-{name.replace('#', '_')}-{Path(rel).stem}"
                        out = category_render_dir("schematic", tag) / f"{side}.png"
                        render_schematic(p, out, crop=True)
                        rec[f"png_{side}"] = str(out)
                rows.append(rec)
                print(json.dumps(rec), flush=True)
    json.dump(rows, open(a.out, "w"), indent=1)
    print(f"LEX_DONE {len(rows)} changed sheets")


if __name__ == "__main__":
    main()
