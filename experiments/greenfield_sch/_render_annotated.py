"""Re-render each corpus cluster with DEFECT LOCATIONS highlighted for review (default vs oracle).

Thin corpus driver over the reusable overlay tool ``kicad_mcp/scripts/annotate_schematic_defects.py``
(see the ``annotate-defects`` skill). Builds each cluster's geom, serializes, then renders+overlays.
"""
from __future__ import annotations
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "kicad_mcp" / "scripts"))

from kicad_mcp.render_dir import category_render_dir
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize
from annotate_schematic_defects import annotate_schematic

import _eval_corpus as EC
import _oracle as O

OUT = category_render_dir("schematic", "greenfield-session15-review-annotated")
FIX = (("cluster_u2", "U2"), ("cluster_u3", "U3"), ("cluster_u4", "U4"), ("cluster_u5", "U5"))


def build(spec, ic, strategy, name):
    geom, parts, cat, *_ = EC._build_geom(spec, ic, strategy)
    sch = OUT / f"{name}.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **EC.SER_KW))
    res = annotate_schematic(sch, parse_spec(spec, strict=False), OUT / f"{name}.png", dpi=150)
    print(f"  {name}: lex={res['lex']}  marked={len(res['legend'])}")


print(f"OUT -> {OUT}")
for cl, ic in FIX:
    spec = EC._load(cl)
    build(spec, ic, {}, f"{ic}_default")
    best, *_ = O.best_strategy(
        lambda s: EC._build_geom(spec, ic, s)[:3], EC.STRATEGIES,
        parse_spec(spec, strict=False), netlist_spec=spec,
        label=lambda s: ",".join(f"{k}={v}" for k, v in s.items()),
        exempt=EC._bank_exempt(spec, ic))   # match the eval's shipped winner (banked-soft trade)
    build(spec, ic, best, f"{ic}_oracle")
