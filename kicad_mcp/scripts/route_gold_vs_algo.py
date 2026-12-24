#!/usr/bin/env python3
"""Head-to-head routability: GOLD placement vs ALGORITHM placement, SAME flow.

To compare fairly, the gold's *relative* placement is transplanted into a fresh
recipe board (same pours / outline / escapes the algorithm's build gets), then
BOTH boards are routed through the identical `m5_routability` pipeline (SW escapes
+ return vias → Freerouting → local power pours → DRC). The number is distance
from floor 0 = unconnected_items + DRC_errors (lower = better).

This isolates PLACEMENT: same recipe scaffolding, only the part positions differ
(algorithm's placer vs the hand's gold). Heavy (a full FR route per board).

Usage:  .venv/bin/python3 scripts/route_gold_vs_algo.py [name ...]
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
if str(PKG) not in sys.path:
    sys.path.insert(0, str(PKG))

from kicad_mcp.authoring import build_project                       # noqa: E402
from kicad_mcp.authoring.pcb_writer import parse_spec                # noqa: E402
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe  # noqa: E402
from kicad_mcp.authoring.recipes import placement_suite as ps        # noqa: E402
from kicad_mcp.authoring.recipes.ground_truth_runner import parse_pcb  # noqa: E402
from kicad_mcp.authoring.pcb.route_feedback import _set_footprint_at  # noqa: E402
from kicad_mcp.cli import KiCadCli                                    # noqa: E402
from silkrein.core.run_report import require_report  # noqa: E402
from kicad_mcp.rendering import render_pcb                            # noqa: E402
from kicad_mcp.render_dir import category_render_dir                  # noqa: E402
from PIL import Image, ImageDraw, ImageFont                           # noqa: E402

CORPUS = PKG / "tests/datasets/hand_authored_references"
NON_SWITCHER = ["ams1117", "lm2662", "lmr33630"]


def _font(sz):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",):
        if Path(p).is_file():
            return ImageFont.truetype(p, sz)
    return ImageFont.load_default()


def _panel(png: Path, title: str, sub: str, h: int = 560) -> Image.Image:
    img = Image.open(png)
    if img.height != h:
        img = img.resize((round(img.width * h / img.height), h))
    f, fs = _font(30), _font(24)
    d0 = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    w = max(img.width, int(max(d0.textlength(title, font=f),
                               d0.textlength(sub, font=fs))) + 24)
    out = Image.new("RGB", (w, h + 84), "white")
    out.paste(img, ((w - img.width) // 2, 84))
    d = ImageDraw.Draw(out)
    d.text((12, 6), title, fill="black", font=f)
    d.text((12, 46), sub, fill=(70, 70, 70), font=fs)
    return out


def _side_by_side(left: Image.Image, right: Image.Image) -> Image.Image:
    h = max(left.height, right.height)
    out = Image.new("RGB", (left.width + right.width + 72, h + 56), "white")
    out.paste(left, (28, 28))
    out.paste(right, (left.width + 44, 28))
    return out


def _transplant_gold(algo_text: str, gold_pcb: Path, ic_ref: str) -> str:
    """Rewrite the algo board's footprint anchors to the GOLD's RELATIVE layout
    (gold anchors translated so the gold IC lands on the algo IC), preserving the
    algo board's outline + pours. Returns the new board text."""
    algo_fps = parse_pcb(algo_text)["footprints"]
    gold_fps = parse_pcb(gold_pcb.read_text())["footprints"]
    a_ic, g_ic = algo_fps[ic_ref]["at"], gold_fps[ic_ref]["at"]
    out = algo_text
    for ref, fp in gold_fps.items():
        if ref not in algo_fps:
            continue
        nx = a_ic[0] + (fp["at"][0] - g_ic[0])
        ny = a_ic[1] + (fp["at"][1] - g_ic[1])
        out = _set_footprint_at(out, ref, nx, ny, float(fp.get("rot", 0.0)))
    return out


def _route(pcb: Path, bound, circ, rec, cli) -> "tuple":
    """m5_routability on a COPY (m5 mutates its input by stamping escapes).
    Returns (unc, det, routed_pcb_path)."""
    work = pcb.with_name(pcb.stem + ".route.kicad_pcb")
    shutil.copy(pcb, work)
    routed = work.with_suffix(".routed.kicad_pcb")
    unc, det = ps.m5_routability(work, bound, circ, rec, out_pcb=routed, cli=cli)
    return unc, det, routed


def _strip_zones(text: str) -> str:
    """Remove every ``(zone …)`` block (paren-balanced, quote-aware) so the router
    must route GND/power as TRACES instead of dropping a via to a plane."""
    out, i = [], 0
    while True:
        j = text.find("(zone", i)
        if j < 0:
            out.append(text[i:])
            break
        out.append(text[i:j])
        depth, k, instr = 0, j, False
        while k < len(text):
            c = text[k]
            if c == '"' and text[k - 1] != "\\":
                instr = not instr
            elif not instr:
                if c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                    if depth == 0:
                        k += 1
                        break
            k += 1
        i = k
    return "".join(out)


def _route_no_plane(pcb: Path, cli, backend) -> "tuple":
    """Strip all pours and autoroute directly (no plane, no via-to-plane GND) so
    the placement's TRACE routability is measured honestly. Returns (unc, det,
    routed)."""
    from kicad_mcp.autorouter import autoroute
    work = pcb.with_name(pcb.stem + ".noplane.kicad_pcb")
    work.write_text(_strip_zones(pcb.read_text()))
    routed = work.with_suffix(".routed.kicad_pcb")
    out = autoroute(work, backend, options={"threads": 1, "passes": 25},
                    timeout_s=300.0, out_pcb=routed)
    if not out.get("ok"):
        return None, {"ok": False, "reason": out.get("reason")}, None
    rep = require_report(cli.drc(routed, report_path=routed.with_suffix(".drc.json"),
                                 schematic_parity=False, rules_from=routed))
    unc = rep.get("unconnected_items", []) or []
    errs = [v for v in rep.get("violations", []) if v.get("severity") == "error"]
    return len(unc) + len(errs), {"ok": True, "unconnected": len(unc),
                                  "drc_errors": len(errs)}, routed


def main(names, render=False, no_plane=False):
    cli = KiCadCli()
    backend = None
    if no_plane:
        from kicad_mcp.autorouter import FreeroutingJarBackend
        backend = FreeroutingJarBackend()
    out_dir = category_render_dir("pcb", "route-head-to-head") if render else None
    index = ["# Routed copper: gold placement vs algorithm placement (same flow)\n",
             "Both placements routed through the identical recipe flow "
             "(escapes → Freerouting → pours → DRC). Caption = floor-0 distance "
             "(unconnected + DRC errors). Open ratsnest = unrouted nets.\n"]
    print(f"{'board':12} {'GOLD place':>16} {'ALGO place':>16}   verdict")
    print("-" * 60)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for name in names:
            spec = json.loads((CORPUS / name / "spec.json").read_text())
            rec = library_recipe(name)
            circ = parse_spec(spec, strict=True)
            bound = bind_recipe(circ, rec)[0]
            res = build_project(spec, td / name, project_name=name,
                                place_board=True, layout_recipes=[name])
            algo = Path(res["files"]["pcb"])
            goldp = td / f"{name}.goldplace.kicad_pcb"
            goldp.write_text(_transplant_gold(algo.read_text(),
                                              CORPUS / name / "good_placement.kicad_pcb",
                                              bound.ic_ref))
            if no_plane:
                # honest TRACE routability: no GND plane crutch (no via-to-plane).
                g_unc, g_det, g_routed = _route_no_plane(goldp, cli, backend)
                a_unc, a_det, a_routed = _route_no_plane(algo, cli, backend)
            else:
                cli.refill_zones(goldp, rules_from=goldp)
                g_unc, g_det, g_routed = _route(goldp, bound, circ, rec, cli)
                a_unc, a_det, a_routed = _route(algo, bound, circ, rec, cli)
            def fmt(u, d):
                return "skip" if u is None else f"{u} (unc {d.get('unconnected')}/drc {d.get('drc_errors')})"
            verdict = "—"
            if g_unc is not None and a_unc is not None:
                verdict = ("ALGO better" if a_unc < g_unc else
                           "GOLD better" if g_unc < a_unc else "tie")
            print(f"{name:12} {fmt(g_unc, g_det):>16} {fmt(a_unc, a_det):>16}   {verdict}")

            if render and g_unc is not None and a_unc is not None:
                gp, ap = td / f"{name}_goldrouted.png", td / f"{name}_algorouted.png"
                render_pcb(g_routed, gp, dpi=320, crop=True)
                render_pcb(a_routed, ap, dpi=320, crop=True)
                comp = _side_by_side(
                    _panel(gp, f"{name} — GOLD placement routed",
                           f"floor-0 dist {g_unc}  ({fmt(g_unc, g_det)})"),
                    _panel(ap, f"{name} — ALGORITHM placement routed",
                           f"floor-0 dist {a_unc}  ({fmt(a_unc, a_det)})"))
                p = out_dir / f"{name}_route_head_to_head.png"
                comp.save(p)
                index.append(f"## {name} — gold {g_unc} vs algo {a_unc} ({verdict})\n"
                             f"![{name}]({p.name})\n")
                print(f"             -> {p}")
    if render:
        (out_dir / "INDEX.md").write_text("\n".join(index))
        print(f"\nWrote {out_dir}/INDEX.md")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    main(args or NON_SWITCHER, render="--render" in sys.argv,
         no_plane="--no-plane" in sys.argv)
