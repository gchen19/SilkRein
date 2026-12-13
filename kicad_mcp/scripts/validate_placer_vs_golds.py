#!/usr/bin/env python3
"""Validate the current placer against the non-switcher GOLD corpus.

Runs ``build_project(place_board=True)`` — the real placer — for each flexible
non-switcher gold (ams1117 / lm2662 / lmr33630) and scores the result against
the hand-placed GOOD board via the placement suite. Reports M1-M4 plus the
literal design intent for these boards: **decap-to-IC proximity** (the gold keeps
bypass caps hard against the pins; M2 is the gold-free proxy, and per-companion
IC distance makes it concrete).

This is a measurement/report tool, not a gate. Usage:
    .venv/bin/python3 scripts/validate_placer_vs_golds.py [name ...]
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.authoring.recipes import placement_suite as ps
from kicad_mcp.scratch_dir import scratch_dir

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "tests/datasets/hand_authored_references"
LIB = ROOT / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library"

# The user-placed flexible golds (decaps-close, not datasheet-figure-faithful).
NON_SWITCHER = ["ams1117", "lm2662", "lmr33630"]
_AT = re.compile(r"\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)")


def _ctx(name: str) -> dict:
    cdir = CORPUS / name
    spec = json.loads((cdir / "spec.json").read_text())
    bound = bind_recipe(parse_spec(spec, strict=True), library_recipe(name))[0]
    good = cdir / "good_placement.kicad_pcb"
    gold = ps.derive_gold(good, bound, spec, part=name, source=f"{name} GOOD")
    # IC anchor = last (at ...) before U1's reference property
    seg = good.read_text().split('(property "Reference" "U1"')[0]
    m = list(_AT.finditer(seg))[-1]
    return {"name": name, "spec": spec, "bound": bound, "good": good,
            "gold": gold, "ic": (float(m.group(1)), float(m.group(2)))}


def _ic_xy(text: str) -> tuple[float, float]:
    seg = text.split('(property "Reference" "U1"')[0]
    m = list(_AT.finditer(seg))[-1]
    return (float(m.group(1)), float(m.group(2)))


def _companion_distances(text: str, ic: tuple[float, float]) -> dict[str, float]:
    """Footprint-anchor distance from each non-U1 part to the IC anchor (mm)."""
    out: dict[str, float] = {}
    for seg in text.split("(footprint ")[1:]:
        m = re.search(r'\(property "Reference" "([^"]+)"', seg)
        a = _AT.search(seg)
        if not (m and a):
            continue
        ref = m.group(1)
        if ref == "U1":
            continue
        x, y = float(a.group(1)), float(a.group(2))
        out[ref] = math.hypot(x - ic[0], y - ic[1])
    return out


def _build_placer(c: dict, *, place_intent: bool, tag: str) -> Path:
    # Built board: scored in-process, the report on stdout is the artifact (SR-885).
    td = scratch_dir(prefix=f"placer_{c['name']}_{tag}_")
    rec = json.loads((LIB / f"{c['name']}.json").read_text())
    res = build_project(c["spec"], td / "p", project_name=c["name"],
                        place_board=True, layout_recipes=[rec],
                        place_intent=place_intent)
    return Path(res["files"]["pcb"])


def _fmt(s: ps.SuiteScore) -> str:
    v = s.values()
    return (f"M1={v['m1_pose_mm']:6.3f}  M2={v['m2_tightness']:6.3f}  "
            f"M3={v['m3_orient']:.3f}  M4={v['m4_arrange']:.3f}  "
            f"M6={v['m6_pin_gap_mm']:.3f}  M7={v['m7_loop_mm']:.3f}")


def main(names: list[str]) -> None:
    for name in names:
        c = _ctx(name)
        gold_text = c["good"].read_text()
        gic = _ic_xy(gold_text)
        gold_d = _companion_distances(gold_text, gic)

        sg = ps.score_suite(c["good"], c["bound"], c["spec"], c["gold"])
        placer = _build_placer(c, place_intent=True, tag="intent")
        sp = ps.score_suite(placer, c["bound"], c["spec"], c["gold"])
        placer_off = _build_placer(c, place_intent=False, tag="d1")
        sp_off = ps.score_suite(placer_off, c["bound"], c["spec"], c["gold"])
        pic = _ic_xy(placer.read_text())
        placer_d = _companion_distances(placer.read_text(), pic)

        print(f"\n========== {name} ({len(gold_d)} companions) ==========")
        print(f"  GOLD (self)        {_fmt(sg)}")
        print(f"  placer intent=ON   {_fmt(sp)}")
        print(f"  placer intent=OFF  {_fmt(sp_off)}")
        # M2 is the decap-proximity proxy (lower=tighter). Report the gap to gold.
        dm2 = sp.m2_tightness - sg.m2_tightness
        verdict = "TIGHTER-or-equal" if dm2 <= 1e-3 else f"LOOSER by {dm2:.3f}"
        print(f"  --> M2 vs gold: placer {sp.m2_tightness:.3f} vs gold "
              f"{sg.m2_tightness:.3f}  ({verdict})")
        gmean = sum(gold_d.values()) / len(gold_d) if gold_d else 0
        pmean = sum(placer_d.values()) / len(placer_d) if placer_d else 0
        print(f"  --> mean decap→IC: gold {gmean:.2f}mm  placer {pmean:.2f}mm")
        # per-companion proximity (the literal 'keep decaps close' intent)
        for ref in sorted(gold_d, key=lambda r: gold_d[r]):
            g = gold_d[ref]
            p = placer_d.get(ref)
            ps_s = f"{p:5.2f}" if p is not None else "  n/a"
            flag = ""
            if p is not None and p > g + 1.0:
                flag = f"  <-- +{p-g:.2f}mm looser"
            print(f"      {ref:4s}  gold {g:5.2f}mm   placer {ps_s}mm{flag}")


if __name__ == "__main__":
    main(sys.argv[1:] or NON_SWITCHER)
