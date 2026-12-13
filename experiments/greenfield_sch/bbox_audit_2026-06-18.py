"""BBox faithfulness audit (2026-06-18).

Motivation: before deriving motif spacing from `body_world_bbox`, prove the bbox
actually covers the rendered component at every rotation. KiCad symbol geometry
is notoriously loose, so we overlay the COMPUTED bbox on a real render and eyeball
coverage.

Lays out a grid: one row per symbol kind, one column per rotation (0/90/180/270).
Overlays TWO rectangles per part:
  RED   = body_world_bbox       (body graphics only — what parse_body_bbox returns)
  BLUE  = body + pin-tip extent  (the real connectable glyph extent)

Run from kicad_mcp/ with its venv:
  .venv/bin/python ../experiments/greenfield_sch/bbox_audit_2026-06-18.py
"""
from __future__ import annotations

from pathlib import Path
from dataclasses import replace

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for, _lib_id
from kicad_mcp.authoring.sch_gd.ir import Geometry
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch.geometry import body_world_bbox, pin_world_position
from kicad_mcp.rendering import render_schematic

OUT = Path(__file__).parent / "renders" / "bbox-audit-2026-06-18"
OUT.mkdir(parents=True, exist_ok=True)

# --- gather lib_symbols for the kinds we want from across the corpus ---------
SRC = {
    "Device:R": "bq25622_charger",
    "Device:C": "bq25622_charger",
    "Device:LED": "bq25622_charger",
    "Device:Crystal": "crystal_load_caps",
    "Connector_Generic:Conn_01x03": "dual_ic_star_ground",
    "BQ25622RYKR:BQ25622RYKR": "bq25622",
}
lib_symbols: dict = {}
for spec_name in set(SRC.values()):
    ls = golden.load_spec(spec_name).get("_lib_symbols", {})
    lib_symbols.update(ls)

KINDS = list(SRC.keys())
ROTS = [0.0, 90.0, 180.0, 270.0]
# generous, uncrowded spacing on A2 so every cell can be cropped cleanly
PAPER = "A2"
PAGE_W, PAGE_H = 594.0, 420.0
COL_X = {0.0: 70.0, 90.0: 200.0, 180.0: 330.0, 270.0: 460.0}
ROW_Y = {k: 50.0 + i * 60.0 for i, k in enumerate(KINDS)}

# --- synthesize a flat spec: one part per (kind, rotation) -------------------
parts_spec = []
n = 0
for kind in KINDS:
    for rot in ROTS:
        n += 1
        parts_spec.append({
            "ref": f"X{n}",
            "value": kind.split(":")[-1],
            "symbol": kind,
            "footprint": "0402",
            "sheet": "main",
            "at_mm": [COL_X[rot], ROW_Y[kind]],
        })
spec = {"_lib_symbols": lib_symbols, "parts": parts_spec, "nets": []}

circuit = parse_spec(spec, strict=False)
catalog = _catalog_for(circuit, lib_symbols)
parts = {p.ref: p for p in circuit.parts}

# apply rotations (parse_spec ignores per-part rotation in our flat spec)
geom = Geometry(sheet="/")
idx = 0
for kind in KINDS:
    for rot in ROTS:
        idx += 1
        ref = f"X{idx}"
        parts[ref] = replace(parts[ref], at_mm=(COL_X[rot], ROW_Y[kind]),
                             rotation_deg=rot)
        geom.part_poses[ref] = ((COL_X[rot], ROW_Y[kind]), rot)

sch = serialize(geom, parts, catalog, paper=PAPER, center_on_page=False,
                subsystem_boxes=False, destack_annotations=True)

# --- compute overlays + a measurement table ---------------------------------
def pin_incl_bbox(part, lid):
    x0, y0, x1, y1 = body_world_bbox(part, lid, catalog)
    xs, ys = [x0, x1], [y0, y1]
    for pad in catalog.pin_numbers(lid):
        px, py = pin_world_position(part, pad, catalog)
        xs.append(px); ys.append(py)
    return (min(xs), min(ys), max(xs), max(ys))

def rect(x0, y0, x1, y1, color, uid):
    return (
        f'\t(rectangle\n'
        f'\t\t(start {x0:.4f} {y0:.4f})\n\t\t(end {x1:.4f} {y1:.4f})\n'
        f'\t\t(stroke (width 0.2) (type default) (color {color} 1))\n'
        f'\t\t(fill (type none))\n'
        f'\t\t(uuid "00000000-0000-0000-0000-{uid:012d}")\n\t)\n'
    )

overlays = []
rows = []
uid = 0
for kind in KINDS:
    for rot in ROTS:
        idx_ref = [r for r in parts if geom.part_poses[r][0] == (COL_X[rot], ROW_Y[kind])][0]
        p = parts[idx_ref]
        lid = _lib_id(p)
        bx0, by0, bx1, by1 = body_world_bbox(p, lid, catalog)
        px0, py0, px1, py1 = pin_incl_bbox(p, lid)
        uid += 1; overlays.append(rect(bx0, by0, bx1, by1, "255 0 0", uid))   # body=red
        uid += 1; overlays.append(rect(px0, py0, px1, py1, "0 0 255", uid))   # +pins=blue
        rows.append((kind.split(":")[-1], int(rot),
                     bx1 - bx0, by1 - by0, px1 - px0, py1 - py0))

# inject before the final ')'
cut = sch.rstrip().rfind(")")
sch = sch[:cut] + "".join(overlays) + sch[cut:]

sch_path = OUT / "bbox_audit.kicad_sch"
sch_path.write_text(sch)
r = render_schematic(sch_path, OUT / "bbox_audit.png", dpi=200)
print("render:", r.get("ok"), r.get("png_path"), r.get("width_px"), "x", r.get("height_px"))

print(f"\n{'kind':14}{'rot':>5}{'body WxH':>18}{'body+pin WxH':>20}")
for kind, rot, bw, bh, pw, ph in rows:
    print(f"{kind:14}{rot:>5}{bw:>9.2f}x{bh:<8.2f}{pw:>10.2f}x{ph:<9.2f}")

# one clean horizontal strip per kind (all 4 rotations) for visual verification
from PIL import Image
im = Image.open(r["png_path"])
W, H = im.size
sx, sy = W / PAGE_W, H / PAGE_H
for kind in KINDS:
    cy = ROW_Y[kind]
    half = 34.0  # mm above/below the row centre
    box = (0, int((cy - half) * sy), W, int((cy + half) * sy))
    name = kind.split(":")[-1]
    im.crop(box).save(OUT / f"strip_{name}.png")
print("strips:", [k.split(':')[-1] for k in KINDS])
