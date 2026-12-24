"""Item 5 of #741: each small human sheet drawn alone, by the rule layout and by the search engine.

    cd <#366 worktree>/kicad_mcp
    python <this> MEASURE.jsonl ROOTS.json WORK --engine rule|search [--jobs 2]

``MEASURE.jsonl`` is ``measure.py``'s output (it names the sheets and their parts), ``ROOTS.json``
the same project list ``measure.py`` read. For every sheet instance of 1 to 15 parts (the first
instance of a repeated file only) it writes ``WORK/<sheet id>/spec.json`` and draws it:

* ``rule``: ``experiments/open_schematics_366/score.py``'s ``score()`` on the #366 branch, as is
  (``draw_sheet`` + ``layout_spec``, 120 s), fields as ``score.py`` reports them;
* ``search``: ``build_project(sheet_layout="search", build_budget_seconds=600)``, then the same
  netlist check, ERC and owner checks O16-O20 on the sheet it wrote.

Both rows also say how the interface (the crossing nets) came out on the sheet: the kind of
label that names each one and its place across the drawing (0 = left edge, 1 = right edge), next
to the shape of the human sheet's hierarchical label of the same name. One JSON line per sheet.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from measure import short_name
from sheets import kids, prop, root_of

MAX_PARTS = 15


def sheet_id(project: str, sheet: str) -> str:
    tag = re.sub(r"[^A-Za-z0-9]+", "_", f"{project}{sheet}").strip("_")[:60]
    return f"{tag}_{hashlib.sha256((project + sheet).encode()).hexdigest()[:6]}"


def human_shapes(path: Path) -> dict:
    sch = root_of(path.read_text(encoding="utf-8", errors="replace"))
    out = {}
    for k in kids(sch, "hierarchical_label") if sch else ():
        shape = next((c[1] for c in k[1:] if isinstance(c, list) and c and c[0] == "shape"), None)
        out.setdefault(k[1], shape)
    return out


def standalone(spec: dict, refs: set[str], crossing: set[str], paths) -> tuple[dict, dict]:
    """The sheet's own spec, and ``{net on the sheet: the design's name}`` of its interface."""
    parts = [{k: v for k, v in p.items() if k != "sheet"} for p in spec["parts"]
             if p["ref"] in refs]
    nets, taken, iface = [], set(), {}
    cut = []
    for n in spec["nets"]:
        nodes = [x for x in n["nodes"] if x[0] in refs]
        if nodes:
            cut.append((n["name"], nodes))
    short = collections.Counter(short_name(name, paths) for name, _n in cut)
    for name, nodes in cut:
        s = short_name(name, paths)
        mine = s if short[s] == 1 and s not in taken else name
        taken.add(mine)
        nets.append({"name": mine, "nodes": nodes})
        if name in crossing:
            iface[mine] = name
    return {"parts": parts, "nets": nets, "_lib_symbols": spec.get("_lib_symbols") or {}}, iface


def interface_on(sheet: Path, iface: dict) -> dict:
    """``{net: [(label kind, x across the drawing 0..1)]}`` for the interface nets."""
    sch = root_of(sheet.read_text(encoding="utf-8"))
    xs = []
    for s in kids(sch, "symbol"):
        at = next((c for c in s[1:] if isinstance(c, list) and c and c[0] == "at"), None)
        if at:
            xs.append(float(at[1]))
    labs = []
    for kind in ("label", "global_label", "hierarchical_label"):
        for k in kids(sch, kind):
            at = next((c for c in k[1:] if isinstance(c, list) and c and c[0] == "at"), None)
            if at:
                labs.append((k[1], kind, float(at[1])))
                xs.append(float(at[1]))
    lo, hi = (min(xs), max(xs)) if xs else (0.0, 1.0)
    span = (hi - lo) or 1.0
    power = {prop(s, "Value") for s in kids(sch, "symbol")
             if (prop(s, "Reference") or "").startswith("#")}
    out = {}
    for net in iface:
        found = [(kind, round((x - lo) / span, 2)) for name, kind, x in labs if name == net]
        if not found and net in power:
            found = [("power", None)]
        out[net] = found
    return out


def erc_errors(sheet: Path) -> dict:
    from silkrein.core.cli import find_kicad_cli
    erc = sheet.with_suffix(".erc.json")
    subprocess.run([find_kicad_cli(), "sch", "erc", "--format", "json", "--severity-error",
                    "-o", str(erc), str(sheet)], capture_output=True, timeout=300, check=False)
    try:
        return dict(collections.Counter(v["type"] for s in json.loads(erc.read_text())["sheets"]
                                        for v in s["violations"]))
    except (OSError, ValueError):
        return {"erc": "not run"}


def run_rule(work: Path, item: dict) -> dict:
    sys.path.insert(0, item["score_dir"])
    import score  # the #366 branch's score.py
    folder = work / item["id"]
    said = score.score(work / "_rule", 120.0, folder)
    sheet = work / "_rule" / item["id"] / "rule.kicad_sch"
    if said.get("result") == "drawn" and sheet.is_file():
        said["interface"] = interface_on(sheet, item["iface"])
    return said


def run_search(work: Path, item: dict) -> dict:
    from silkrein.authoring.authoring.project_builder import build_project
    from silkrein.core.authoring.netlist_partition import check_netlist_partition
    sys.path.insert(0, item["score_dir"])
    import score
    folder = work / item["id"]
    spec = json.loads((folder / "spec.json").read_text())
    out = work / "_search" / item["id"]
    out.mkdir(parents=True, exist_ok=True)
    said = {"id": item["id"], "parts": len({p["ref"] for p in spec["parts"]})}
    t0 = time.monotonic()
    try:
        res = build_project(spec, out, project_name="search", sheet_layout="search",
                            build_budget_seconds=600, strict_footprints=False,
                            preserve_edits=False, extra_lib_symbols=spec["_lib_symbols"])
        said["seconds"] = round(time.monotonic() - t0, 1)
        sheet = out / "search.kicad_sch"
        nets = [(n["name"], [tuple(x) for x in n["nodes"]]) for n in spec["nets"]]
        bb = res.get("build_budget") or {}
        said.update({"result": "drawn", "drawn_by": (res.get("sheet_layout") or {}).get("drawn_by"),
                     "netlist_ok": check_netlist_partition(sheet, nets).get("ok"),
                     "build_netlist_ok": (res.get("netlist_partition") or {}).get("ok"),
                     "erc": erc_errors(sheet),
                     "cut_short": bb.get("cut_short") or bb.get("deadline_hit")
                     or (res.get("sheet_layout") or {}).get("cut_short"),
                     "build_budget": bb,
                     "owner_faults": score.owner_faults(sheet, spec),
                     "interface": interface_on(sheet, item["iface"])})
    except Exception as e:  # noqa: BLE001 -- a crash is a result
        said.update({"result": "crashed", "seconds": round(time.monotonic() - t0, 1),
                     "why": f"{type(e).__name__}: {e}"[:300]})
    return said


def one(engine: str, work: Path, item: dict) -> dict:
    sys.path.insert(0, ".")
    import kicad_mcp  # noqa: F401
    load = os.getloadavg()
    said = (run_rule if engine == "rule" else run_search)(work, item)
    return {**said, "engine": engine, "project": item["project"], "sheet": item["sheet"],
            "human_shapes": item["shapes"], "load_before": load, "load_after": os.getloadavg()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("measure", type=Path)
    ap.add_argument("roots", type=Path)
    ap.add_argument("work", type=Path)
    ap.add_argument("--engine", choices=("rule", "search"), required=True)
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--score-dir", type=Path, required=True)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--items", type=Path, help="reuse an items file an earlier run wrote")
    a = ap.parse_args()
    if a.items:
        items = [i for i in json.loads(a.items.read_text()) if not a.only or i["id"] in a.only]
        for said in map(partial(one, a.engine, a.work), items):
            print(json.dumps(said, default=str), flush=True)
        return
    sys.path.insert(0, ".")
    import kicad_mcp  # noqa: F401, I001  -- before any silkrein import
    from silkrein.schematic.authoring.sch_to_spec import sch_to_spec
    roots = {p["project"]: Path(p["root"]) for p in json.loads(a.roots.read_text())}
    items = []
    for line in a.measure.read_text().splitlines():
        m = json.loads(line)
        if not m.get("ok"):
            continue
        root = roots[m["project"]]
        spec = sch_to_spec(root)["spec"]
        crossing = set(m["crossing_names"])
        seen = set()
        for s in sorted(m["sheets"], key=lambda r: r["sheet"]):
            if not 1 <= s["parts"] <= MAX_PARTS or s["file"] in seen:
                continue
            seen.add(s["file"])
            refs = {r for r, sh in m["partition"]["human"].items() if sh == s["sheet"]}
            alone, iface = standalone(spec, refs, crossing, m["paths"])
            sid = sheet_id(m["project"], s["sheet"])
            (a.work / sid).mkdir(parents=True, exist_ok=True)
            (a.work / sid / "spec.json").write_text(json.dumps(alone))
            items.append({"id": sid, "project": m["project"], "sheet": s["sheet"],
                          "iface": iface, "score_dir": str(a.score_dir),
                          "shapes": {k: v for k, v in human_shapes(root.parent / s["file"]).items()
                                     if k in iface}})
    if a.only:
        items = [i for i in items if i["id"] in a.only]
    (a.work / f"items_{a.engine}.json").write_text(json.dumps(items, indent=1))
    with ProcessPoolExecutor(a.jobs) as pool:
        for said in pool.map(partial(one, a.engine, a.work), items):
            print(json.dumps(said, default=str), flush=True)


if __name__ == "__main__":
    main()
