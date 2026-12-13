"""SR-1802 positive control for the ink oracle: a KiCad sheet where the answer is
known by construction. Three wires over one text: (a) straight through the middle
of a glyph stem, (b) in the leading side bearing, (c) below the ink. Round-tripped
through kicad-cli, measured by the same shared_ink() the census uses."""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
from svg_ink import export_svg, parse_svg, shared_ink

HERE = Path(__file__).parent
sch = HERE / "control" / "ink_control.kicad_sch"
sch.parent.mkdir(exist_ok=True)

# "HELLO" at (100,100), size 1.27, justify left -> ink starts ~100.5
wires = [(103.0, 96.0, 103.0, 104.0),   # expect: THROUGH the second L's stem area
         (100.2, 96.0, 100.2, 104.0),   # expect: in the leading side bearing -> 0
         (98.0, 101.4, 112.0, 101.4)]   # expect: below the ink -> 0
body = "".join(
    f'\t(wire (pts (xy {a} {b}) (xy {c} {d}))\n'
    f'\t\t(stroke (width 0) (type default))\n'
    f'\t\t(uuid "10000000-0000-0000-0000-{i:012d}")\n\t)\n'
    for i, (a, b, c, d) in enumerate(wires))
sch.write_text(
    '(kicad_sch\n\t(version 20250114)\n\t(generator "ink_control_1802")\n'
    '\t(generator_version "0.1")\n'
    '\t(uuid "aaaaaaaa-0000-0000-0000-000000000000")\n\t(paper "A4")\n'
    '\t(lib_symbols)\n'
    '\t(text "HELLO"\n\t\t(at 100 100 0)\n'
    '\t\t(effects (font (size 1.27 1.27)) (justify left))\n'
    '\t\t(uuid "20000000-0000-0000-0000-000000000000")\n\t)\n'
    f'{body}'
    '\t(sheet_instances (path "/" (page "1")))\n)\n')

svg = export_svg(sch, HERE / "control")
doc = parse_svg(svg)
t = next(t for t in doc["texts"] if t["text"] == "HELLO")
print("HELLO ink bbox", [round(v, 4) for v in t["bbox"]], "pen", t["w"],
      "segs", len(t["segs"]))
for a, b, c, d in wires:
    seg = np.asarray([[[a, b], [c, d]]], float)
    m = shared_ink(seg, 0.1524, t["segs"], t["w"], 0.004)
    print(f"  wire ({a},{b})-({c},{d}): ink={m['ink_mm2']:.5f} "
          f"clear={m['pen_clearance_mm']:+.4f}")
