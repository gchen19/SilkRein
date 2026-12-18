"""#130 — does the redundant-name detector fire on the ballot-3 sheets the human objected to?

usage (repo root): PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python \
    experiments/redundant_names_130/ballot3_check.py [BUILD_DIR]

BUILD_DIR holds ballot 3's built sheets, ``clean/<fixture>.kicad_sch`` and
``defect/<pair>.kicad_sch`` (``select_pairs.py`` writes them; default: the store
``search.py`` uses). Each defect sheet is checked to be ``inject.apply_ops`` of its clean
sheet, so the run measures exactly the ballot's sheets. Prints a Markdown table: every
pair, the instances the defect side adds over its clean side, and the human's reason.
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
B3 = HERE.parent / "human_anchor_sch3_3598"
sys.path.insert(0, str(B3))
DEFAULT = Path.home() / "silkroute-eval-data/sch_ballot3_3598/work/build/sch"
REDUNDANT_WORDS = ("unnecess", "duplicate", "redundant", "not needed")


def _key(r):
    return (r["subtype"], r["net"], tuple(r["item"]["at"]), tuple(r["kept"]["at"]))


# importing kicad_mcp puts this checkout's packages/*/src on sys.path
importlib.import_module("kicad_mcp")


def main():
    import inject
    from silkroute.schematic.authoring.sch.redundant_names import redundant_names_of_sch


    build = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    pairs = json.loads((B3 / "pairs.json").read_text())["pairs"]
    answers = json.loads((B3 / "answers.json").read_text())
    reason = _reasons(answers)
    rows = []
    for p in pairs:
        if p["class"] != "defect":
            continue
        clean = build / "clean" / f"{p['circuit']}.kicad_sch"
        defect = build / "defect" / f"{p['id']}.kicad_sch"
        if inject.apply_ops(clean.read_text(), p["ops"], tag=p["circuit"]) != defect.read_text():
            print(f"WARN {p['id']}: defect sheet is not apply_ops(clean)", file=sys.stderr)
        base = {_key(r) for r in redundant_names_of_sch(clean)}
        new = [r for r in redundant_names_of_sch(defect) if _key(r) not in base]
        named = any(w in reason.get(p["id"], "").lower() for w in REDUNDANT_WORDS)
        rows.append((p, new, named))
    print("| pair | kind | human named redundancy | human reason | new instances (subtype net path/euclid mm flagged) |")
    print("|---|---|---|---|---|")
    for p, new, named in sorted(rows, key=lambda t: (not t[2], t[0]["id"])):
        inst = "; ".join(f"{r['subtype']} {r['net']} {r['path_mm']:.2f}/{r['euclid_mm']:.2f} {'F' if r['flagged'] else '-'}"
                         for r in new) or "none"
        print(f"| {p['id']} | {p['kind']} | {'yes' if named else ''} | {reason.get(p['id'], '')} | {inst} |")
    hit = sum(1 for _p, new, named in rows if named and any(r["flagged"] for r in new))
    n_named = sum(1 for *_x, named in rows if named)
    fired = sum(1 for _p, new, _n in rows if any(r["flagged"] for r in new))
    print(f"\nnamed redundancy: {n_named}; detector fired (flagged) on {hit} of them; "
          f"fired on {fired} of {len(rows)} defect pairs in all")


def _reasons(answers):
    """{pair id: the human's free-text reason} (answers are by page; the sealed key maps pages)."""
    key = json.loads((B3 / "sealed/key.json").read_text())
    return {key[page]["pair"]: a.get("reason", "") for page, a in answers["answers"].items()}


if __name__ == "__main__":
    main()
