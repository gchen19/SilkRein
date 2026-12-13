#!/usr/bin/env python3
"""End-to-end driver: emit the GENUINE BQ25622 board (recipe + unconstrained
baseline), render it to PNG, and grade it against bq25622.json with full build
context (so the pipeline-context handlers call the real graders).

Run from this folder with the package importable:
    PYTHONPATH=<repo>/kicad_mcp python3 run_bq_end_to_end.py

PCB-only path: we stub build_sch (only used for a sheet UUID) so we don't need
KiCad's stock symbol libraries — build_pcb emits from the netlist + footprint
catalog directly. (Since the package split the stub below no longer takes
effect: ``build_project`` lives in ``silkroute.authoring`` and calls the real
schematic writer, so the run also emits a real ``bq.kicad_sch`` — SR-3419.)
"""
from __future__ import annotations
import json, os, re, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2] / "kicad_mcp"   # repo-root/kicad_mcp (portable)
HERE = Path(__file__).parent
DS = REPO / "tests/datasets/phase17_bq25622"
FP = "WQFN-HR18__RYK_TEX"
LIB = "BQ25622RYKR:BQ25622RYKR"
OUTDIR = HERE / "bq_board"
OUTDIR.mkdir(exist_ok=True)

import kicad_mcp.authoring as A          # noqa: E402
from kicad_mcp.authoring import build_project, pcb_writer  # noqa: E402
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry  # noqa: E402
from kicad_mcp.footprints.parse import parse_kicad_mod  # noqa: E402
from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe  # noqa: E402
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig  # noqa: E402

# --- stub the schematic step (PCB path doesn't need symbols) ----------------
def _stub_build_sch(circuit, sch_path, **kw):
    Path(sch_path).write_text('(kicad_sch (version 20250114) (generator "stub"))\n')
    return {"sheet_uuid": "00000000-0000-0000-0000-000000000000",
            "path": str(sch_path), "lock_path": str(Path(sch_path).with_suffix(".lock.json")),
            "part_count": 0, "net_count": 0, "preserved_refs": [], "placed_refs": []}
A.build_sch = _stub_build_sch

def _register():
    if FP in pcb_writer.FOOTPRINT_CATALOG:
        return
    entry, warns = footprint_to_catalog_entry(parse_kicad_mod(DS / "footprints.pretty" / f"{FP}.kicad_mod"))
    pcb_writer.FOOTPRINT_CATALOG[FP] = entry
    pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT.setdefault(FP, "Connector_Generic:Conn_01x18")

def _symbol():
    t = (DS / "BQ25622RYKR.kicad_sym").read_text()
    s = t.find('(symbol "BQ25622RYKR"'); d = 0; i = s; ins = False; esc = False
    while i < len(t):
        c = t[i]
        if esc: esc = False
        elif c == "\\" and ins: esc = True
        elif c == '"': ins = not ins
        elif not ins:
            if c == "(": d += 1
            elif c == ")":
                d -= 1
                if d == 0: blk = t[s:i + 1]; break
        i += 1
    return {LIB: re.sub(r'\(symbol\s+"BQ25622RYKR"', f'(symbol "{LIB}"', blk, count=1)}

def _spec():
    return {
        "board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
        "parts": [
            {"ref": "U1", "value": "BQ25622RYKR", "footprint": FP, "symbol": LIB},
            {"ref": "L1", "value": "2.2uH", "footprint": "1206"},
            {"ref": "C1", "value": "10uF", "footprint": "0805"},
            {"ref": "C2", "value": "22uF", "footprint": "1206"},
            {"ref": "C3", "value": "1uF", "footprint": "0603"},
            {"ref": "C4", "value": "10uF", "footprint": "0805"},
            {"ref": "C5", "value": "22uF", "footprint": "1206"},
            {"ref": "C6", "value": "1uF", "footprint": "0603"},
            {"ref": "C7", "value": "10uF", "footprint": "0805"},
            {"ref": "C8", "value": "100nF", "footprint": "0402"},
            {"ref": "R1", "value": "10k", "footprint": "0402"},
            {"ref": "R2", "value": "10k", "footprint": "0402"},
        ],
        "nets": [
            {"name": "VBUS", "nodes": [["U1", "18"], ["C3", "1"]]},
            {"name": "PMID", "nodes": [["U1", "17"], ["C1", "1"], ["C2", "1"]]},
            {"name": "SW", "nodes": [["U1", "16"], ["L1", "1"], ["C8", "1"]]},
            {"name": "BTST", "nodes": [["U1", "1"], ["C8", "2"]]},
            {"name": "SYS", "nodes": [["U1", "9"], ["L1", "2"], ["C4", "1"], ["C5", "1"]]},
            {"name": "REGN", "nodes": [["U1", "2"], ["C6", "1"]]},
            {"name": "BAT", "nodes": [["U1", "8"], ["C7", "1"]]},
            {"name": "SDA", "nodes": [["U1", "12"], ["R1", "1"]]},
            {"name": "SCL", "nodes": [["U1", "13"], ["R2", "1"]]},
            {"name": "VPULL", "nodes": [["R1", "2"], ["R2", "2"]]},
            {"name": "GND", "nodes": [["U1", "15"], ["C1", "2"], ["C2", "2"], ["C3", "2"],
                                      ["C4", "2"], ["C5", "2"], ["C6", "2"], ["C7", "2"]]},
        ],
    }

def render(pcb_path, png_path):
    """Minimal board view: edge cuts, pads, vias (GND highlighted), tracks."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Polygon as MplPoly
    sys.path.insert(0, str(HERE))
    import grade_against_ground_truth as G
    txt = Path(pcb_path).read_text()
    pcb = G.parse_pcb(txt)
    fig, ax = plt.subplots(figsize=(7, 7))
    # edge cuts
    for m in re.finditer(r'\(gr_rect\s*\(start ([-\d.]+) ([-\d.]+)\)\s*\(end ([-\d.]+) ([-\d.]+)\)[^)]*?Edge\.Cuts', txt):
        x0, y0, x1, y1 = map(float, m.groups())
        ax.add_patch(MplPoly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], closed=True,
                             fill=False, edgecolor="black", lw=1.5))
    # tracks (faint, by layer)
    lyc = {"F.Cu": "#c0392b", "B.Cu": "#2c3e50", "In1.Cu": "#16a085", "In2.Cu": "#8e44ad", "In3.Cu": "#d35400"}
    for s in pcb["segments"]:
        pass  # segments lack endpoints in G.parse; skip lines, dots below tell the story
    # pads
    for ref, fp in pcb["footprints"].items():
        for pad in fp["pads"]:
            poly = G.pad_world_poly(fp, pad)
            gnd = pad["net"] and pad["net"].rsplit("/", 1)[-1].upper() in G.GROUND_ALIASES
            ax.add_patch(MplPoly(poly, closed=True, facecolor="#e67e22" if gnd else "#bbbbbb",
                                 edgecolor="#444", lw=0.3, alpha=0.9))
        if ref.upper().startswith("U"):
            x, y = fp["at"]; ax.text(x, y, ref, ha="center", va="center", fontsize=7, weight="bold")
    # vias: GND red (the stitch field), others grey
    for v in pcb["vias"]:
        gnd = v["net"].rsplit("/", 1)[-1].upper() in G.GROUND_ALIASES
        ax.plot(v["x"], v["y"], "o", ms=3.2, mfc=("#c0392b" if gnd else "#7f8c8d"),
                mec="white", mew=0.3)
    ax.set_aspect("equal"); ax.invert_yaxis(); ax.axis("off")
    ax.set_title(f"BQ25622 recipe board — {len(pcb['vias'])} vias "
                 f"({sum(v['net'].rsplit('/',1)[-1].upper() in G.GROUND_ALIASES for v in pcb['vias'])} GND), "
                 f"{len(pcb['zones'])} zones, {len(pcb['layers'])} layers", fontsize=9)
    fig.tight_layout(); fig.savefig(png_path, dpi=160, bbox_inches="tight")
    print("rendered ->", png_path)

def main():
    _register()
    syms = _symbol()
    spec = _spec()
    circ = parse_spec(spec, strict=True)
    # The DATASHEET-FAITHFUL recipe (phase17 E1): inductor-with-SYS (§11 pt5),
    # 4-layer PGND-on-In1+B stack, BTST cap on the back (§11 pt6). The default
    # 'bq25622' recipe is the non-faithful In2+B stack — grade the golden one.
    bound = bind_recipe(circ, library_recipe("bq25622_golden"))[0]
    r = build_project(spec, OUTDIR / "recipe", project_name="bq", place_board=True,
                      layout_recipes=["bq25622_golden"], extra_lib_symbols=syms,
                      return_vias=True, wide_net_vias=True,
                      placer=BoardPlacerConfig(backside_opposite=True))
    b = build_project(spec, OUTDIR / "base", project_name="bq", place_board=True,
                      extra_lib_symbols=syms)
    recipe_pcb = Path(r["files"]["pcb"]); baseline_pcb = Path(b["files"]["pcb"])
    print("recipe pcb  ->", recipe_pcb)
    print("baseline pcb->", baseline_pcb)
    render(recipe_pcb, OUTDIR / "bq25622_recipe_board.png")

    sys.path.insert(0, str(HERE))
    import grade_against_ground_truth as G
    rubric = json.loads((HERE / "bq25622.json").read_text())
    # Grade by a path relative to this folder, so the stored results JSON names
    # ``bq_board/recipe/bq.kicad_pcb`` and not the checkout it was made in (SR-3419).
    os.chdir(HERE)
    G.grade(rubric, Path(os.path.relpath(recipe_pcb, HERE)),
            build={"bound": bound, "circ": circ,
                   "recipe_pcb": str(recipe_pcb), "baseline_pcb": str(baseline_pcb)})

if __name__ == "__main__":
    main()
