#!/usr/bin/env python3
"""Routed-wiring render: hand-routed GOLD vs the auto-routed ALGORITHM board,
**one panel per copper layer** so each layer's routing is visible (a composite
overlays them and the GND-plane flood hides the rest).

The placement metrics are route-free; this actually ROUTES the algorithm's
placement (the standard m5 flow: pin/SW escapes + return vias → Freerouting → the
recipe's local power-island pours → refill → DRC) and renders EACH copper layer
(F.Cu / In*.Cu / B.Cu) next to the hand-routed gold's same layers, so the wiring
can be eyeballed per layer — in particular the GND return the layer-gated
`decouple` metric scores (the ams1117 C1 GND leg).

Layout: per board, a grid — rows = {GOLD, ALGORITHM}, columns = copper layers.
Caption carries the routability (unconnected + DRC, 0 = floor) and the VIN-decoupler
GND leg, so the number and the copper line up.

Needs Freerouting (FR 2.2.4 + JDK 25 — set FREEROUTING_JAVA). ~30-60 s per route.

Usage:  .venv/bin/python3 scripts/render_routed_wiring.py [name ...]
"""
from __future__ import annotations

import json
import math
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
if str(PKG) not in sys.path:
    sys.path.insert(0, str(PKG))

from kicad_mcp import sexpr                                          # noqa: E402
from kicad_mcp.analysis.pdn import _parse_pads                      # noqa: E402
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
DPI = 300
PAD = 28
GAP = 24
_PANEL_H = 560
_GND = {"GND", "PGND", "AGND", "VSS"}


def _font(size: int):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"):
        if Path(p).is_file():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


_CELL_H = 360            # per-layer cell height


def _cell(img, label):
    """A single copper-layer image scaled to the common height with a small label."""
    f = _font(20)
    bar = 30
    if img.height != _CELL_H:
        img = img.resize((round(img.width * _CELL_H / img.height), _CELL_H))
    w = max(img.width, int(ImageDraw.Draw(Image.new("RGB", (1, 1)))
                          .textlength(label, font=f)) + 12)
    out = Image.new("RGB", (w, img.height + bar), "white")
    out.paste(img, ((w - img.width) // 2, bar))
    ImageDraw.Draw(out).text((6, 4), label, fill=(70, 70, 70), font=f)
    return out


def _grid(title, sub, accent, rows):
    """``rows`` = list of (row_label, [(layer_label, PIL.Image), ...]). Lay them in
    a grid with a title bar + accent stripe; per-cell layer images already labelled."""
    fT, fR = _font(30), _font(22)
    cells = [[_cell(im, ll) for (ll, im) in cols] for (_rl, cols) in rows]
    row_h = [max(c.height for c in r) if r else 0 for r in cells]
    rl_w = max(int(ImageDraw.Draw(Image.new("RGB", (1, 1)))
                   .textlength(rl, font=fR)) for (rl, _c) in rows) + 16
    body_w = max((sum(c.width + GAP for c in r) for r in cells), default=0)
    bar = 96
    W = rl_w + body_w + 2 * PAD
    H = bar + sum(row_h) + GAP * len(rows) + 2 * PAD
    out = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(out)
    d.rectangle([0, 0, W, 6], fill=accent)
    d.text((12, 14), title, fill="black", font=fT)
    d.text((12, 56), sub, fill=(60, 60, 60), font=fR)
    y = bar + PAD
    for (rl, _cols), r, h in zip(rows, cells, row_h):
        d.text((6, y + h // 2 - 12), rl, fill="black", font=fR)
        x = rl_w + PAD
        for c in r:
            out.paste(c, (x, y))
            x += c.width + GAP
        y += h + GAP
    return out


def _vin_gnd_leg(pcb, bound, spec):
    """The VIN/V+ decoupler's GND-pad → nearest device GND pin (mm) — the leg the
    layer-gated decouple metric scores; None if not resolvable."""
    pads = {k: v.world_at for k, v in _parse_pads(sexpr.load(Path(pcb))).items()}
    netof = {(str(r), str(pd)): n["name"]
             for n in spec.get("nets", []) for (r, pd) in n.get("nodes", [])}
    ic = bound.ic_ref
    dev_gnd = [pads[(ic, pd)] for (r, pd), nm in netof.items()
               if r == ic and nm.rsplit("/", 1)[-1].upper() in _GND and (ic, pd) in pads]
    for bc in bound.companions:
        if bc.role != "decouple":
            continue
        gp = next((pads[(bc.ref, pd)] for (r, pd), nm in netof.items()
                   if r == bc.ref and nm.rsplit("/", 1)[-1].upper() in _GND
                   and (bc.ref, pd) in pads), None)
        if gp and dev_gnd:
            return min(math.dist(gp, d) for d in dev_gnd), bc.ref
    return None, None


def _route(spec, bound, recipe, placed, out_pcb):
    """Route a placed board through the m5 flow; return (dist_from_floor0, detail)."""
    circ = parse_spec(spec, strict=True)
    return ps.m5_routability(placed, bound, circ, recipe, out_pcb=out_pcb,
                             timeout_s=240.0)


def main(names):
    out_dir = category_render_dir("pcb", "routed-wiring")
    rows, index = [], [
        "# Routed wiring — hand GOLD vs auto-routed ALGORITHM\n",
        "Left = hand-routed gold · Right = the algorithm's placement routed through "
        "the standard m5 flow (escapes + return vias → Freerouting → local power "
        "pours → DRC). dist = unconnected + DRC errors (0 = floor).\n",
        "The caption carries the VIN-decoupler GND leg (cap GND pad → device GND "
        "pin) the layer-gated `decouple` metric now scores.\n"]
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for name in names:
            spec = json.loads((CORPUS / name / "spec.json").read_text())
            bound = bind_recipe(parse_spec(spec, strict=True), library_recipe(name))[0]
            recipe = library_recipe(name)
            rec_d = json.loads((LIB / f"{name}.json").read_text())
            good = CORPUS / name / "good_placement.kicad_pcb"

            res = build_project(spec, td / name, project_name=name,
                                place_board=True, layout_recipes=[rec_d])
            placed = Path(res["files"]["pcb"])
            routed = td / f"{name}.routed.kicad_pcb"
            dist, det = _route(spec, bound, recipe, placed, routed)
            if dist is None:
                print(f"  {name}: route did not run ({det.get('reason')}) — "
                      f"rendering the placed board instead")
                routed = placed

            # per-layer copper for both boards.
            g_layers = render_pcb(good, td / f"{name}_g.png", dpi=DPI, crop=True,
                                  per_layer=True).get("layers", {})
            a_layers = render_pcb(routed, td / f"{name}_a.png", dpi=DPI, crop=True,
                                  per_layer=True).get("layers", {})
            order = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
            layers = [ly for ly in order if ly in g_layers or ly in a_layers]

            def _cols(lp):
                return [(ly, Image.open(lp[ly])) for ly in layers if ly in lp]

            g_leg, g_ref = _vin_gnd_leg(good, bound, spec)
            a_leg, a_ref = _vin_gnd_leg(routed, bound, spec)
            sa = score_layout_considerations(routed, bound,
                                             parse_spec(spec, strict=True), part=name)
            dists = "" if dist is None else f"routed dist={dist} (unc {det.get('unconnected')}/DRC {det.get('drc_errors')})"
            gl = f"GND leg {g_leg:.1f}mm" if g_leg is not None else ""
            al = f"GND leg {a_leg:.1f}mm" if a_leg is not None else ""
            sub = (f"per copper layer · {dists} · ALGO rule-compliance "
                   f"{sa.placement_mean:.0%} · VIN-decap {g_ref}: gold {gl} / algo {al}")
            grid = _grid(f"{name} — routed wiring (gold vs algorithm)", sub,
                         (40, 160, 90),
                         [(f"GOLD ({g_ref} {gl})", _cols(g_layers)),
                          (f"ALGO ({a_ref} {al})", _cols(a_layers))])
            cp = out_dir / f"{name}_routed_wiring.png"
            grid.save(cp)
            rows.append(grid)
            index.append(f"## {name}\n{sub}\n\n![{name}]({cp.name})\n")
            print(f"  {name}: {cp}  ({dists})")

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
    main(sys.argv[1:] or NON_SWITCHER)
