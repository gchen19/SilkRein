"""SR-2577 — the PCB fab-legal veto, in one place, with the round it changed in.

In a round, when exactly one board of a PCB pair is fab-legal, that board wins the pair
before the blind panel is read. What "fab-legal" means depends on the round:

* rounds 1-7 (recorded; every ``analyze*.py`` up to ``analyze_r7.py`` carries this rule
  inline and stays as it was committed): the netlist is exact AND KiCad's DRC has 0
  errors AND 0 unconnected items.
* round ``EXTENDED_FROM_ROUND`` (8) onward — the owner's decision on SR-2577, 2026-11-16:
  the above AND ``validate_against_fab`` has 0 violations AND ``check_placement`` has 0
  pad conflicts AND 0 courtyard overlaps.

The round is an explicit argument everywhere: nothing here has a default round, so a
round-7 re-run cannot pick up the new rule and a round-8 analysis cannot forget it
(``tests/test_fab_veto_2577.py`` holds both). Past rounds are annotated, not re-scored:
``veto_sweep.py`` and ``RESULTS_FAB_VETO_2577.md``.

Two things the extended rule does on purpose:

1. **An unmeasured check is not a pass.** A column that is missing (a ruler raised, or the
   summary predates SR-2546) fails the board with "not measured".
2. **A courtyard overlap counts when KiCad's exact test confirms it.**
   ``placement.courtyard_overlaps`` compares the bounding box of each courtyard, so a
   capacitor in the corner notch of a QFN courtyard reads as an overlap that is not one
   (round 7's Opus rp2040_min: C7 and C11 beside U1, 0.37 mm clear; SR-2779). ``record`` runs
   KiCad's ``courtyards_overlap`` with the rule forced to ``error`` and classes every
   reported pair ``real`` / ``bbox_artefact`` / ``not_assessable`` (a part with no drawn
   courtyard). The veto counts ``real``. When a summary carries no such record the raw
   column is used as it stands.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

EXTENDED_FROM_ROUND = 8
LEGALITY_COLUMNS = ("fab.violations", "placement.courtyard_overlaps", "placement.pad_conflicts")
_REF_RE = re.compile(r"\b([A-Z]+\d+)\b")


def _round(round_no) -> int:
    if isinstance(round_no, bool) or not isinstance(round_no, int) or round_no < 1:
        raise ValueError(f"round_no must be the round's number (an int >= 1), got {round_no!r}")
    return round_no


def failed_checks(summary: dict, round_no: int) -> list[str]:
    """Why ``summary`` (one arm's ``_eval/summary.json``) is not fab-legal in round
    ``round_no``; empty when it is. A missing project (``{}``) fails."""
    extended = _round(round_no) >= EXTENDED_FROM_ROUND
    out = []
    if not summary.get("netlist_exact"):
        out.append("netlist not exact")
    if summary.get("drc_errors", 1) != 0:
        out.append(f"drc_errors {summary.get('drc_errors', 'not measured')}")
    if summary.get("unconnected", 1) != 0:
        out.append(f"unconnected {summary.get('unconnected', 'not measured')}")
    if not extended:
        return out
    cols = summary.get("layout_columns") or {}
    confirmed = ((summary.get("fab_veto") or {}).get("courtyard_overlaps") or {}).get("real")
    for col in LEGALITY_COLUMNS:
        v = cols.get(col)
        if col == "placement.courtyard_overlaps" and v is not None and confirmed is not None:
            v = confirmed
        if isinstance(v, bool) or not isinstance(v, int):
            out.append(f"{col} not measured")
        elif v:
            out.append(f"{col} {v}")
    return out


def fab_legal(summary: dict, round_no: int) -> bool:
    return not failed_checks(summary, round_no)


def veto(left: dict, right: dict, round_no: int):
    """``"left"`` / ``"right"`` when exactly one side is fab-legal, else ``None``."""
    a, b = fab_legal(left, round_no), fab_legal(right, round_no)
    return None if a == b else "left" if a else "right"


# ---------------- the courtyard confirmation (needs kicad-cli and kicad_mcp) ----------------
def kicad_courtyards(pcb, work) -> dict:
    """KiCad's ``courtyards_overlap`` on a copy of ``pcb`` whose project has that rule
    forced to ``error`` (a project may carry it at ``ignore``; with no project file KiCad's
    default is ``error``). ``pairs`` are the reference pairs it names."""
    pcb, work = Path(pcb), Path(work)
    work.mkdir(parents=True, exist_ok=True)
    copy = work / pcb.name
    shutil.copy(pcb, copy)
    pro, was = pcb.with_suffix(".kicad_pro"), "default (no project file)"
    if pro.exists():
        j = json.loads(pro.read_text())
        sev = j.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rule_severities", {})
        was = sev.get("courtyards_overlap", "default")
        sev["courtyards_overlap"] = "error"
        (work / pro.name).write_text(json.dumps(j))
    rep = work / "drc_courtyards.json"
    rep.unlink(missing_ok=True)
    r = subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "-o", str(rep), str(copy)],
                       capture_output=True, text=True, timeout=900)
    if not rep.exists():
        raise RuntimeError(f"kicad-cli pcb drc wrote no report for {copy}: {r.stderr[-300:]}")
    v = [x for x in json.loads(rep.read_text())["violations"] if x["type"] == "courtyards_overlap"]
    pairs = sorted(sorted({m for it in x["items"] for m in _REF_RE.findall(it["description"])}) for x in v)
    return {"project_severity": was, "count": len(v), "pairs": pairs}


def classify_overlap(refs, sources, kicad_pairs) -> str:
    """One ``check_placement`` courtyard overlap. ``sources``: each part's
    ``courtyard_source`` ("pads" = the board has no courtyard for it)."""
    if "pads" in sources:
        return "not_assessable"
    return "real" if sorted(refs) in [sorted(p) for p in kicad_pairs] else "bbox_artefact"


def record(pcb, spec: dict, workdir) -> dict:
    """What ``evaluate.py`` writes as ``summary.json["fab_veto"]["courtyard_overlaps"]``:
    every ``check_placement`` courtyard overlap of ``pcb``, classed against KiCad's exact
    test. An overlap KiCad names that ``check_placement`` did not list is ``real`` too."""
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board
    from kicad_mcp.tools import placement as PL
    p = PL.check_placement(str(pcb), spec, run_drc=False)
    if p.get("ok") is False:
        raise RuntimeError(str(p.get("reason") or p.get("error")))
    src = {ref: part.courtyard_source for ref, part in read_placed_board(pcb).parts.items()}
    k = kicad_courtyards(pcb, workdir)
    pairs = [{"refs": sorted(o["refs"]), "depth_mm": o.get("depth_mm"),
              "class": classify_overlap(o["refs"], [src.get(x) for x in o["refs"]], k["pairs"])}
             for o in p.get("courtyard_overlaps", [])]
    listed = [x["refs"] for x in pairs]
    pairs += [{"refs": q, "depth_mm": None, "class": "real"} for q in k["pairs"] if q not in listed]
    out = {c: sum(x["class"] == c for x in pairs) for c in ("real", "bbox_artefact", "not_assessable")}
    return {**out, "pairs": pairs, "kicad_project_severity": k["project_severity"],
            "parts_without_drawn_courtyard": sum(s == "pads" for s in src.values())}
