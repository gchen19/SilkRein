#!/usr/bin/env python3
"""Three-panel PCB render: the SAME placement under two scoring lenses.

The datasheet-considerations work (design/datasheet_considerations_scoring_scope_
2026-06-23.md) swaps the placement GATE from gold-resemblance (M1-M4 — "does it
look like the hand board") to rule-compliance ("does it realise the datasheet's
written considerations"). This render makes the swap visible per board:

  1. HAND (gold)        — the reference layout.
  2. CURRENT SCORING    — the algorithm's `build_project(place_board=True)` board
                          judged by the CURRENT gate (M1-M4 gold-resemblance). The
                          algo placement reads as "off" (M1 pose drift) because it
                          does not reproduce the hand FIGURE.
  3. PHASE D SCORING    — the SAME algo board judged by the rule-compliance gate
                          (`score_layout_considerations`). The same placement scores
                          high: it realises the datasheet RULES (loop / decouple /
                          isolation / path / node) even though it doesn't match the
                          figure — which is exactly why gold-resemblance is the
                          wrong gate and Phase D flips it.

Panels 2 and 3 are the same board image on purpose: Phase D changes the SCORING
LENS, not (yet) the placer. The story is "one placement, two verdicts."

Usage:  .venv/bin/python3 scripts/render_scoring_lenses.py [name ...]
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
if str(PKG) not in sys.path:
    sys.path.insert(0, str(PKG))

from kicad_mcp.authoring import build_project                       # noqa: E402
from kicad_mcp.authoring.pcb_writer import parse_spec               # noqa: E402
from kicad_mcp.authoring.recipes import (bind_recipe,               # noqa: E402
                                         library_recipe,
                                         score_layout_considerations)
from kicad_mcp.authoring.recipes import placement_suite as ps       # noqa: E402
from kicad_mcp.rendering import render_pcb                          # noqa: E402
from kicad_mcp.render_dir import category_render_dir                # noqa: E402

CORPUS = PKG / "tests/datasets/hand_authored_references"
LIB = PKG / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library"
NON_SWITCHER = ["ams1117", "lm2662", "lmr33630"]
# switcher golds: name → (recipe-json stem, test module that registers the real
# footprint/symbol). The switcher considerations are per-part calibrated
# (design/switcher_considerations_calibration_2026-06-23); the legend now covers
# all 6. Default (non-switcher) ⇒ stem == name, no registration.
SWITCHER = {
    "bq25622": ("bq25622", "test_bq25622_genuine"),
    "tps25810": ("tps25810", "test_tps25810_genuine"),
    "tps61235": ("tps61235_2layer", "test_sw_inner_layer"),
}
ALL_BOARDS = NON_SWITCHER + list(SWITCHER)
DPI = 300
PAD = 28
GAP = 24
_PANEL_H = 560


def _font(size: int):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"):
        if Path(p).is_file():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def _ctx(name):
    stem, lib_symbols = name, None
    if name in SWITCHER:
        stem, mod_name = SWITCHER[name]
        tests = str(PKG / "tests")
        if tests not in sys.path:
            sys.path.insert(0, tests)
        mod = __import__(mod_name)
        mod._register()
        lib_symbols = getattr(mod, "LIB_SYMBOLS", None)
    spec = json.loads((CORPUS / name / "spec.json").read_text())
    bound = bind_recipe(parse_spec(spec, strict=True), library_recipe(stem))[0]
    good = CORPUS / name / "good_placement.kicad_pcb"
    gold = ps.derive_gold(good, bound, spec, part=name, source=f"{name} GOLD")
    return {"spec": spec, "bound": bound, "good": good, "gold": gold,
            "stem": stem, "lib_symbols": lib_symbols}


def _resemblance(name, c, pcb) -> str:
    """The CURRENT gate — gold-resemblance suite (M1 pose is the headline)."""
    s = ps.score_suite(pcb, c["bound"], c["spec"], c["gold"]).values()
    return (f"M1 pose={s['m1_pose_mm']:.2f}mm  M3 facing={s['m3_orient']:.0%}  "
            f"M4 struct={s['m4_arrange']:.0%}  M6 gap={s['m6_pin_gap_mm']:.2f}mm")


def _rules(name, c, pcb):
    """The PHASE D gate — rule-compliance. Returns ``(subtitle, legend)`` where the
    legend spells out WHAT WAS SCORED FROM THE DATASHEET: each transcribed guideline
    with its datasheet citation, measured value, and pass mark."""
    s = score_layout_considerations(pcb, c["bound"],
                                    parse_spec(c["spec"], strict=True), part=name)
    place = [x for x in s.checks if x.tier == "placement" and x.applicable]
    pm = s.placement_mean or 0.0
    sub = f"rule-compliance={pm:.0%} — datasheet guidelines scored:"
    legend = []
    for x in place:
        mark = "✓" if x.satisfied else "✗"
        mv = "" if x.measured is None else f" {x.measured:g}{x.unit}"
        cite = (x.cite or "").split(" — ")[0].split("(")[0].strip()[:34]
        legend.append((f"{mark} rule {x.rule} {x.type}{mv}", cite))
    return sub, legend


def _panel(img: Image.Image, title: str, sub: str, accent, legend=None) -> Image.Image:
    f, fs, fl = _font(30), _font(20), _font(18)
    bar = 96
    if img.height != _PANEL_H:
        img = img.resize((round(img.width * _PANEL_H / img.height), _PANEL_H))
    d0 = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    foot = 0
    if legend:
        foot = 30 + 24 * len(legend)
    tw = max([d0.textlength(title, font=f), d0.textlength(sub, font=fs)]
             + [d0.textlength(f"{a}   {b}", font=fl) for a, b in (legend or [])])
    w = max(img.width, int(tw) + 24)
    out = Image.new("RGB", (w, img.height + bar + foot), "white")
    out.paste(img, ((w - img.width) // 2, bar))
    d = ImageDraw.Draw(out)
    d.rectangle([0, 0, w, 6], fill=accent)        # accent stripe per lens
    d.text((12, 14), title, fill="black", font=f)
    d.text((12, 56), sub, fill=(60, 60, 60), font=fs)
    if legend:
        y = bar + img.height + 6
        d.text((12, y), "guideline (measured) → from datasheet:", fill=(110, 110, 110), font=fl)
        y += 26
        for a, b in legend:
            ok = a.startswith("✓")
            d.text((12, y), a, fill=((30, 130, 60) if ok else (180, 40, 40)), font=fl)
            d.text((360, y), b, fill=(90, 90, 90), font=fl)
            y += 24
    return out


def _strip(panels) -> Image.Image:
    h = max(p.height for p in panels)
    w = sum(p.width for p in panels) + GAP * (len(panels) - 1) + 2 * PAD
    out = Image.new("RGB", (w, h + 2 * PAD), "white")
    x = PAD
    for i, p in enumerate(panels):
        out.paste(p, (x, PAD))
        x += p.width
        if i < len(panels) - 1:
            ImageDraw.Draw(out).line([(x + GAP // 2, PAD), (x + GAP // 2, h + PAD)],
                                     fill=(210, 210, 210), width=2)
        x += GAP
    return out


_HAND = (40, 110, 200)       # blue
_CURRENT = (200, 90, 40)     # orange — the gate we are leaving
_PHASE_D = (40, 160, 90)     # green — the gate we are moving to


def main(names):
    out_dir = category_render_dir("pcb", "scoring-lenses")
    rows = []
    index = ["# One placement, two verdicts — current gate vs Phase D\n",
             "**1 HAND** (gold reference) · **2 CURRENT SCORING** = the algo board "
             "judged by gold-resemblance (M1-M4) · **3 PHASE D** = the SAME algo "
             "board judged by rule-compliance (`score_layout_considerations`).\n",
             "The algo placement reads as 'off' under M1 pose-drift (it doesn't "
             "reproduce the hand FIGURE) yet scores high on rule-compliance (it "
             "realises the datasheet RULES) — the case for the gate swap.\n"]
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for name in names:
            c = _ctx(name)
            rec = json.loads((LIB / f"{c['stem']}.json").read_text())
            res = build_project(c["spec"], td / name, project_name=name,
                                place_board=True, layout_recipes=[rec],
                                extra_lib_symbols=c["lib_symbols"])
            algo = Path(res["files"]["pcb"])
            g_png, a_png = td / f"{name}_gold.png", td / f"{name}_algo.png"
            render_pcb(c["good"], g_png, dpi=DPI, crop=True)
            render_pcb(algo, a_png, dpi=DPI, crop=True)
            p1 = _panel(Image.open(g_png), f"1 · {name} — HAND (gold)",
                        _resemblance(name, c, c["good"]), _HAND)
            p2 = _panel(Image.open(a_png), f"2 · {name} — CURRENT SCORING",
                        _resemblance(name, c, algo), _CURRENT)
            rsub, rlegend = _rules(name, c, algo)
            p3 = _panel(Image.open(a_png), f"3 · {name} — PHASE D (rule-compliance)",
                        rsub, _PHASE_D, legend=rlegend)
            strip = _strip([p1, p2, p3])
            sp = out_dir / f"{name}_scoring_lenses.png"
            strip.save(sp)
            rows.append(strip)
            index.append(f"## {name}\n![{name}]({sp.name})\n")
            print(f"  {name}: {sp}")

    if rows:
        w = max(r.width for r in rows)
        H = sum(r.height for r in rows) + GAP * (len(rows) - 1)
        allimg = Image.new("RGB", (w, H), "white")
        y = 0
        for r in rows:
            allimg.paste(r, (0, y))
            y += r.height + GAP
        allimg.save(out_dir / "all_boards.png")
        index.insert(3, "## all boards\n![all](all_boards.png)\n")
    (out_dir / "INDEX.md").write_text("\n".join(index))
    print(f"\nWrote {out_dir}/INDEX.md")


if __name__ == "__main__":
    arg = sys.argv[1:]
    if arg == ["all"]:
        arg = ALL_BOARDS
    main(arg or NON_SWITCHER)
