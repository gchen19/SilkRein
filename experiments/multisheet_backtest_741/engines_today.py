"""Item 1 of #741: what ``build_project`` does today with the hier_corpus_157 DEV projects.

    cd <#366 worktree>/kicad_mcp
    KICAD_API_SOCKET=/nonexistent python <this> OUT --project pic_programmer \
        --variant as_committed --mode auto --budget 900 >> engines.jsonl

Runs ONE build (the caller runs several, at most two at a time) and prints one JSON line:
who drew the schematic and why (``result["sheet_layout"]``), per drawn sheet its parts, ERC
errors, and the whole build's netlist check, seconds, budget, load average.

Variants (both from the committed DEV ``spec.json``, nothing else changed):

* ``as_committed`` -- the spec as hier_corpus_157 wrote it: root parts carry ``sheet: None``.
* ``rooted`` -- every part with ``sheet: None`` gets ``sheet: "root"``, the one change that
  makes ``build_project`` take its hierarchy path (it needs ``None not in`` the sheet set).

Only DEV projects are accepted: TEST names are refused before any file is opened.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
HIER = HERE.parent / "hier_corpus_157"
DEV = set(json.loads((HIER / "split.json").read_text())["dev"])


def _corpus_dir(project: str) -> Path:
    return HIER / "corpus" / project.replace("-", "_").lower()


def load_spec(project: str, variant: str) -> dict:
    if project not in DEV:
        msg = f"{project} is not a DEV project of hier_corpus_157; refused"
        raise SystemExit(msg)
    spec = json.loads((_corpus_dir(project) / "spec.json").read_text())
    if variant == "rooted":
        for p in spec["parts"]:
            if p.get("sheet") is None:
                p["sheet"] = "root"
    return spec


def erc_by_sheet(root: Path) -> dict:
    from silkrein.core.cli import find_kicad_cli
    out = root.with_suffix(".erc741.json")
    subprocess.run([find_kicad_cli(), "sch", "erc", "--format", "json", "--severity-error",
                    "-o", str(out), str(root)], capture_output=True, timeout=600, check=False)
    try:
        data = json.loads(out.read_text())
    except (OSError, ValueError):
        return {"ran": False}
    return {"ran": True, "by_sheet": {s.get("path", "?"): dict(collections.Counter(
        v["type"] for v in s["violations"])) for s in data["sheets"] if s["violations"]},
        "errors": sum(len(s["violations"]) for s in data["sheets"])}


def parts_per_file(out: Path) -> dict:
    sys.path.insert(0, str(HERE))
    from sheets import is_power, kids, root_of, symbols
    got = {}
    for f in sorted(out.glob("*.kicad_sch")):
        sch = root_of(f.read_text(encoding="utf-8"))
        syms = symbols(sch) if sch else []
        got[f.name] = {"parts": len({s["ref"] for s in syms if not is_power(s["lib_id"], s["ref"])}),
                       "sheet_blocks": len(kids(sch, "sheet")) if sch else 0,
                       "hier_labels": len(kids(sch, "hierarchical_label")) if sch else 0,
                       "global_labels": len(kids(sch, "global_label")) if sch else 0}
    return got


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--project", required=True)
    ap.add_argument("--variant", choices=("as_committed", "rooted"), required=True)
    ap.add_argument("--mode", choices=("auto", "search", "rule"), required=True)
    ap.add_argument("--budget", type=float, default=900.0)
    a = ap.parse_args()
    sys.path.insert(0, ".")
    import kicad_mcp  # noqa: F401, I001  -- before any silkrein import
    from silkrein.authoring.authoring.project_builder import build_project
    import silkrein.authoring.authoring.project_builder as pb
    spec = load_spec(a.project, a.variant)
    out = a.out / f"{a.project}__{a.variant}__{a.mode}"
    out.mkdir(parents=True, exist_ok=True)
    row = {"project": a.project, "variant": a.variant, "mode": a.mode, "budget": a.budget,
           "load_before": os.getloadavg(), "code": pb.__file__.split("/packages/")[0][-40:]}
    t0 = time.monotonic()
    try:
        res = build_project(spec, out, project_name=a.project.replace("-", "_"),
                            sheet_layout=a.mode, build_budget_seconds=a.budget,
                            strict_footprints=False, preserve_edits=False,
                            extra_lib_symbols=spec.get("_lib_symbols"))
        row["ok"] = True
        sl = res.get("sheet_layout") or {}
        row["sheet_layout"] = {k: sl.get(k) for k in ("asked", "drawn_by", "reason", "cut_short",
                                                       "seconds")}
        row["rules_missed"] = [m["rule"] for m in sl.get("rules_missed") or ()]
        row["unidentified"] = len(sl.get("unidentified") or {})
        np_ = res.get("netlist_partition") or {}
        row["netlist"] = {k: np_.get(k) for k in ("ok", "checked", "names_checked")} | {
            "merged": len(np_.get("merged") or ()), "split": len(np_.get("split") or ())}
        row["build_budget"] = res.get("build_budget")
        row["sub_sheets"] = len(res.get("sub_sheets") or ())
        row["warnings"] = len(res.get("warnings") or ())
        root = out / f"{a.project.replace('-', '_')}.kicad_sch"
        row["erc"] = erc_by_sheet(root)
        row["files"] = parts_per_file(out)
    except Exception as e:  # noqa: BLE001 -- a failed build is a result
        row["ok"] = False
        row["error"] = f"{type(e).__name__}: {e}"[:400]
    row["seconds"] = round(time.monotonic() - t0, 1)
    row["load_after"] = os.getloadavg()
    print(json.dumps(row, default=str), flush=True)


if __name__ == "__main__":
    main()
