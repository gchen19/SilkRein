"""#442: reference-design templates wired as drawn rails, against #437's pins-only drawings.

    PYTHONPATH=<repo>/kicad_mcp <repo>/kicad_mcp/.venv/bin/python run.py \
        <datasheet dir> <build dir> [part ...]

For each part, on the same tree, four drawings (plus the shipped sheet when
``build_shipped.py`` has built it into ``<build dir>``):

* ``datasheet`` / ``vendor`` -- #437 exactly: every part pinned by the template,
  every connection left to sch_gd;
* ``datasheet_rails`` / ``vendor_rails`` -- the same template with #442's two
  changes: a part between two placed nets takes its row from the net with more
  members (``realise(rail_rows=True)``), and every signal net of three or more
  pins gets a ``draw`` ``rail`` entry.

Writes ``results.json`` here; renders go to the render tree under
``442-template-rails``. The datasheet directory holds the vendor PDFs (not in
the repo), as for #437.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "datasheet_motifs_437"))

from common import FIXTURES, assert_tree
from run_poc import run_part

LABEL = "442-template-rails"


def _row(d: dict) -> dict:
    if not d.get("built", True):
        return {"built": False, "error": d.get("error")}
    s = d["score"]["summary"]
    draw = d.get("draw") or {}
    entries = draw.get("entries") or []
    return {"erc_errors": d["erc"]["errors"], "erc_warnings": d["erc"]["warnings"],
            "netlist_identical": d["netlist_identical"],
            "lethal": s.get("lethal"), "hard": s.get("hard"), "soft": s.get("soft"),
            "cosmetic": s.get("cosmetic"), "kinds": d["score"]["kinds"],
            "ink": d["ink"], "render": d.get("render"),
            "rails": [{"net": e.get("claimed") or None, "decision": e.get("decision"),
                       "rationale": e.get("rationale")}
                      for e in entries if e.get("verb") == "rail"]}


if __name__ == "__main__":
    print("kicad_mcp from", assert_tree())
    ds_dir, build_dir = Path(sys.argv[1]), Path(sys.argv[2])
    out = HERE / "results.json"
    results = json.loads(out.read_text()) if out.is_file() else {}
    for part in sys.argv[3:] or FIXTURES:
        base = run_part(part, ds_dir, build_dir, label=LABEL)
        rails = run_part(part, ds_dir, build_dir, rails=True, tag="_rails", label=LABEL)
        rows = {k: _row(v) for k, v in base["drawings"].items()}
        rows.update({f"{k}_rails": _row(v) for k, v in rails["drawings"].items()
                     if k != "shipped"})
        results[part] = rows
        out.write_text(json.dumps(results, indent=1, default=str) + "\n")
        for k, r in rows.items():
            if r.get("built", True):
                print(f"{part:9} {k:16} ERC {r['erc_errors']}/{r['erc_warnings']} "
                      f"netlist {r['netlist_identical']} L/H/S {r['lethal']}/{r['hard']}/"
                      f"{r['soft']} labels {r['ink']['labels']} wires {r['ink']['wires']}")
            else:
                print(part, k, "REFUSED", str(r["error"])[:200])
