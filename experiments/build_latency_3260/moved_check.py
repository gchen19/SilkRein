"""SR-3260 correction — do the "moved" rebuilds really redraw the same sheet?

``rebuilds.py`` calls a build ``moved`` when its spec differs from an earlier build of
the run only in part ``at_mm`` and the ``board`` block. This rebuilds both specs of
each such pair into fresh directories (full search, same options) and compares the
emitted sheets by hash.

    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python moved_check.py builds_index.json \
        --out results/moved_check.jsonl [--only I ...]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile

from rebuilds import MOVED_KEYS, _h, schematic_key


def pairs(rows: list) -> list[tuple[int, int]]:
    """``(earlier, moved)`` row indices, one per ``moved`` build."""
    seen: dict = {}
    out = []
    for i, r in enumerate(rows):
        inp = r["input"]
        spec = inp["spec"] if isinstance(inp["spec"], dict) else json.loads(inp["spec"])
        if "parts" not in spec or inp.get("schematic") is False or inp.get("reuse_schematic"):
            continue
        run = seen.setdefault(r["run"], {"full": set(), "moved": {}})
        full, moved = _h(spec), schematic_key(spec, MOVED_KEYS)
        if full not in run["full"] and moved in run["moved"]:
            out.append((run["moved"][moved], i))
        run["full"].add(full)
        run["moved"].setdefault(moved, i)
    return out


def _sheets(spec: dict, kwargs: dict) -> dict:
    from kicad_mcp.tools import authoring
    out = tempfile.mkdtemp(prefix="bl3260m_")
    try:
        res = authoring.build_project(spec, out, **kwargs)
    except Exception as exc:
        res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
    files = {f: hashlib.sha256(open(os.path.join(out, f), "rb").read()).hexdigest()[:16]
             for f in sorted(os.listdir(out)) if f.endswith(".kicad_sch")}
    shutil.rmtree(out, ignore_errors=True)
    sel = res.get("lever_selection") or {}
    return {"ok": res.get("ok"), "error": res.get("error"), "sheets": files,
            "combo": sel.get("combo"), "pipeline_runs": res.get("pipeline_runs")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("index")
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", type=int, nargs="*")
    a = ap.parse_args()
    rows = json.load(open(a.index))
    for n, (i, j) in enumerate(pairs(rows)):
        if a.only and n not in a.only:
            continue
        specs = []
        for r in (rows[i], rows[j]):
            s = r["input"]["spec"]
            specs.append(s if isinstance(s, dict) else json.loads(s))
        kwargs = {k: v for k, v in rows[j]["input"].items() if k not in ("spec", "out_dir")}
        kwargs["preserve_edits"] = False
        first, moved = _sheets(specs[0], kwargs), _sheets(specs[1], kwargs)
        moved_parts = sum(1 for p, q in zip(specs[0]["parts"], specs[1]["parts"])
                          if p.get("at_mm") != q.get("at_mm"))
        row = {"pair": n, "scenario": rows[j]["scenario"], "earlier_n": rows[i]["n"],
               "moved_n": rows[j]["n"], "panel_s": rows[j]["duration_s"],
               "parts_moved": moved_parts, "parts": len(specs[1]["parts"]),
               "board_changed": specs[0].get("board") != specs[1].get("board"),
               "same_sheets": first["sheets"] == moved["sheets"] and bool(first["sheets"]),
               "same_combo": first["combo"] == moved["combo"],
               "earlier": first, "moved": moved, "load": round(os.getloadavg()[0], 1)}
        with open(a.out, "a") as fh:
            fh.write(json.dumps(row) + "\n")
        print(n, row["scenario"], row["moved_n"], "parts moved", moved_parts,
              "same sheets:", row["same_sheets"], "same combo:", row["same_combo"], flush=True)


if __name__ == "__main__":
    main()
