#!/usr/bin/env python3
"""Reveal the CONNECTIONS, hand vs algorithm: direct-line (ratsnest) and, with
``--route``, the actual autorouter copper.

The placement renders show *where* parts sit; this shows *what connects to what*
and how far the wires have to run — the real test of whether a placement routes
well. For each board it draws both the hand GOLD and the algorithm placement:

* **ratsnest** (always): each part as a pad-bbox, each net's pads joined by their
  minimum spanning tree (the shortest set of direct links that connects the net),
  coloured power / GND / signal. Title shows the **total ratsnest length** (sum of
  all MST edges = the lower-bound wire the placement commits to — lower is better)
  and the per-class split.
* **routed** (``--route``): run the autorouter on each board and render the copper.

Usage:  .venv/bin/python3 scripts/render_connections.py [name ...] [--route]
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
if str(PKG) not in sys.path:
    sys.path.insert(0, str(PKG))

from kicad_mcp.authoring import build_project          # noqa: E402
from kicad_mcp.authoring.recipes import library_recipe  # noqa: E402
from kicad_mcp.analysis.pdn import _parse_pads          # noqa: E402
from kicad_mcp import sexpr                              # noqa: E402
from kicad_mcp.render_dir import category_render_dir     # noqa: E402

CORPUS = PKG / "tests/datasets/hand_authored_references"
LIB = PKG / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library"
NON_SWITCHER = ["ams1117", "lm2662", "lmr33630"]

GND = {"GND", "PGND", "AGND", "VSS", "DGND", "GNDA", "GNDD"}
PWR = {"VIN", "VOUT", "VCC", "VBUS", "PMID", "VSYS", "SYS", "SW", "BOOT",
       "V+", "CAP+", "N_CAPP", "N_CAPM"}


def _net_class(name: str) -> str:
    u = (name or "").upper()
    if u in GND:
        return "gnd"
    if u in PWR or any(u.startswith(p) for p in ("V", "SW", "BOOT", "PMID", "CAP")):
        return "pwr"
    return "sig"


_COLOR = {"gnd": "#888888", "pwr": "#d62728", "sig": "#1f77b4"}


def _mst_len(pts):
    """Prim's MST total edge length over a small point set; also returns edges."""
    import math
    if len(pts) < 2:
        return 0.0, []
    inside = {0}
    edges = []
    total = 0.0
    while len(inside) < len(pts):
        best = None
        for i in inside:
            for j in range(len(pts)):
                if j in inside:
                    continue
                d = math.dist(pts[i], pts[j])
                if best is None or d < best[0]:
                    best = (d, i, j)
        total += best[0]
        edges.append((pts[best[1]], pts[best[2]]))
        inside.add(best[2])
    return total, edges


def _poured_nets(doc) -> set:
    """Net names that are POURED (a copper zone) — connected by the plane, NOT by
    point-to-point traces, so their ratsnest MST is not real wire."""
    out = set()
    for z in sexpr.find_all(doc, "zone"):
        for s in z:
            if isinstance(s, list) and s and str(s[0]) == "net_name" and len(s) >= 2:
                out.add(str(s[1]))
    return out


def _board_data(pcb: Path, spec: dict):
    doc = sexpr.load(pcb)
    pads = {k: v.world_at for k, v in _parse_pads(doc).items()}
    poured = _poured_nets(doc)
    by_ref: dict[str, list] = {}
    for (ref, _pad), w in pads.items():
        by_ref.setdefault(ref, []).append(w)
    nets = []
    for n in spec.get("nets", []):
        pts = [pads[(str(r), str(p))] for r, p in n["nodes"]
               if (str(r), str(p)) in pads]
        if len(pts) >= 2:
            ln, edges = _mst_len(pts)
            nets.append((n["name"], _net_class(n["name"]), ln, edges,
                         n["name"] in poured))
    return by_ref, nets


def _draw(ax, by_ref, nets, title):
    # part pad-bboxes + labels
    for ref, ws in by_ref.items():
        xs = [w[0] for w in ws]
        ys = [w[1] for w in ws]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        ax.add_patch(Rectangle((x0 - 0.3, y0 - 0.3), (x1 - x0) + 0.6,
                               (y1 - y0) + 0.6, fill=True, fc="#f0e6f6",
                               ec="#b39ddb", lw=0.8, zorder=1))
        ax.text((x0 + x1) / 2, (y0 + y1) / 2, ref, ha="center", va="center",
                fontsize=7, color="#5e35b1", zorder=4)
        for w in ws:
            ax.plot(w[0], w[1], ".", ms=3, color="#7e57c2", zorder=3)
    # ratsnest MST edges per net. Poured nets (a plane connects them) are drawn
    # faded + dashed — they're NOT point-to-point wire, so they don't count toward
    # the routed-wire total.
    for _name, cls, _ln, edges, poured in nets:
        for (a, b) in edges:
            ax.plot([a[0], b[0]], [a[1], b[1]],
                    ":" if poured else "-", lw=1.0 if poured else 1.3,
                    color=_COLOR[cls], alpha=0.25 if poured else 0.85, zorder=2)
    ax.set_title(title, fontsize=10)
    ax.set_aspect("equal")
    ax.invert_yaxis()        # KiCad y-down
    ax.axis("off")


def _totals(nets):
    """Routed-wire total = nets that route as TRACES (not poured), split by class;
    plus the poured length reported separately (plane, not real wire)."""
    by = {"gnd": 0.0, "pwr": 0.0, "sig": 0.0}
    poured_len = 0.0
    for _n, cls, ln, _e, poured in nets:
        if poured:
            poured_len += ln
        else:
            by[cls] += ln
    return sum(by.values()), by, poured_len


def main(names, route=False):
    out_dir = category_render_dir("pcb", "connections")
    index = ["# Connections: hand (gold) vs algorithm\n",
             "Ratsnest = each net's minimum spanning tree (shortest direct links). "
             "Title shows TOTAL ratsnest length (lower = less wire the placement "
             "commits to) + power/GND/signal split. Red=power, gray=GND, blue=signal.\n"]
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for name in names:
            spec = json.loads((CORPUS / name / "spec.json").read_text())
            rec = json.loads((LIB / f"{name}.json").read_text())
            res = build_project(spec, td / name, project_name=name,
                                place_board=True, layout_recipes=[rec])
            algo = Path(res["files"]["pcb"])
            gold = CORPUS / name / "good_placement.kicad_pcb"
            fig, axes = plt.subplots(1, 2, figsize=(13, 6))
            for ax, pcb, tag in ((axes[0], gold, "HAND (gold)"),
                                 (axes[1], algo, "ALGORITHM")):
                bref, nets = _board_data(pcb, spec)
                tot, by, poured = _totals(nets)
                _draw(ax, bref, nets,
                      f"{name} — {tag}\ntraced wire {tot:.1f}mm "
                      f"(pwr {by['pwr']:.1f} / sig {by['sig']:.1f} / gnd-traced {by['gnd']:.1f})"
                      f"  ·  plane(poured) {poured:.1f}mm")
            fig.tight_layout()
            p = out_dir / f"{name}_connections.png"
            fig.savefig(p, dpi=130)
            plt.close(fig)
            index.append(f"## {name}\n![{name}]({p.name})\n")
            print(f"  {name}: {p}")

    if route:
        _render_routed(names, out_dir, index)
    (out_dir / "INDEX.md").write_text("\n".join(index))
    print(f"\nWrote {out_dir}/INDEX.md")


def _render_routed(names, out_dir, index):
    """Autoroute each board (algorithm placement) and render the copper."""
    from kicad_mcp.rendering import render_pcb
    from kicad_mcp.authoring.recipes import placement_suite as ps
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.recipes import bind_recipe
    index.append("## routed (autorouter copper)\n")
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for name in names:
            spec = json.loads((CORPUS / name / "spec.json").read_text())
            rec = library_recipe(name)
            circ = parse_spec(spec, strict=True)
            bound = bind_recipe(circ, rec)[0]
            res = build_project(spec, td / name, project_name=name,
                                place_board=True, layout_recipes=[name])
            pcb = Path(res["files"]["pcb"])
            routed = td / f"{name}.routed.kicad_pcb"
            unc, det = ps.m5_routability(pcb, bound, circ, rec, out_pcb=routed)
            if unc is None:
                print(f"  {name}: route skipped ({det.get('reason')})")
                continue
            png = out_dir / f"{name}_routed.png"
            render_pcb(routed, png, dpi=300, crop=True)
            index.append(f"### {name} routed — unconnected={unc}\n![{name} routed]({png.name})\n")
            print(f"  {name} routed: unconnected={unc} -> {png}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    route = "--route" in sys.argv
    main(args or NON_SWITCHER, route=route)
