"""SR-3260 — two side measurements on the first build of a case (run after ``replay.py``).

    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python side_checks.py pinned CASE [CASE ...]
    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python side_checks.py board-keys CASE [CASE ...]

``pinned``      rebuilds with the selected combo (``results/run2``'s
                ``lever_selection.combo``) passed back as ``sch_gd_levers`` — no
                selection — and says whether the sheet is the selected build's, byte
                for byte. Writes ``results/pinned_combo.json``.
``board-keys``  rebuilds (combo pinned, so it is quick) with part ``at_mm`` moved, with
                ``rotation_deg`` turned 90 degrees, and with ``board.size_mm`` grown, and
                says which of them changes the emitted sheet. ⚠ Its ``at_mm`` row is NOT
                evidence that ``at_mm`` is ignored: ``_moved`` shifts every part by almost
                the same offset, which the schematic placer does not see, and the combo
                is pinned. Moving ONE part, or reordering them, does change the sheet
                (README, "Corrected"); ``moved_check.py`` is the real comparison.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def _first_build(cid: str):
    case = json.load(open(os.path.join(HERE, "cases", f"{cid}.json")))
    ref = json.load(open(os.path.join(HERE, "results", "run2", f"{cid}.json")))["builds"][0]
    return case["builds"][0], ref, ref["result"]["lever_selection"].get("combo") or {}


def _build(spec: dict, build: dict, combo: dict):
    from kicad_mcp.tools import authoring
    out = tempfile.mkdtemp(prefix="bl3260s_")
    cpu0 = sum(os.times()[:4])
    res = authoring.build_project(spec, out, **build["kwargs"], sch_gd_levers=combo)
    cpu = sum(os.times()[:4]) - cpu0
    text = open(os.path.join(out, build["kwargs"]["project_name"] + ".kicad_sch")).read()
    shutil.rmtree(out, ignore_errors=True)
    return res, cpu, text


def pinned(cids: list[str]) -> None:
    rows = []
    for cid in cids:
        build, ref, combo = _first_build(cid)
        res, cpu, text = _build(build["spec"], build, combo)
        sheet = build["kwargs"]["project_name"] + ".kicad_sch"
        rows.append({
            "case": cid, "combo": combo, "selected_cpu_s": ref["cpu_s"],
            "selected_passes": ref["probes"]["_stage_wire_hygiene"][0],
            "pinned_cpu_s": round(cpu, 1), "pinned_passes": res.get("pipeline_runs"),
            "ok": res.get("ok"), "load": round(os.getloadavg()[0], 1),
            "same_sheet_bytes":
                hashlib.sha256(text.encode()).hexdigest()[:16] == ref["files"][sheet]})
        print(json.dumps(rows[-1]), flush=True)
    with open(os.path.join(HERE, "results", "pinned_combo.json"), "w") as fh:
        json.dump(rows, fh, indent=1)


def _moved(spec: dict) -> None:
    for i, p in enumerate(spec["parts"]):
        if "at_mm" in p:
            p["at_mm"] = [p["at_mm"][0] + 1.5 + i * 0.25, p["at_mm"][1] + 2.0]


def _turned(spec: dict) -> None:
    for p in spec["parts"]:
        p["rotation_deg"] = (p.get("rotation_deg", 0) + 90) % 360


def _grown(spec: dict) -> None:
    if "size_mm" in spec.get("board", {}):
        spec["board"]["size_mm"] = [x + 10 for x in spec["board"]["size_mm"]]


def board_keys(cids: list[str]) -> None:
    for cid in cids:
        build, _ref, combo = _first_build(cid)
        _res, _cpu, base = _build(build["spec"], build, combo)
        print(cid)
        for label, change in (("at_mm moved", _moved), ("rotation_deg +90", _turned),
                              ("board.size_mm +10", _grown)):
            spec = copy.deepcopy(build["spec"])
            change(spec)
            _res, _cpu, text = _build(spec, build, combo)
            differ = sum(1 for a, b in zip(base.splitlines(), text.splitlines()) if a != b)
            print(f"  {label:18s} sheet identical: {text == base}  "
                  f"({differ} of {len(base.splitlines())} lines differ)", flush=True)


if __name__ == "__main__":
    {"pinned": pinned, "board-keys": board_keys}[sys.argv[1]](sys.argv[2:])
