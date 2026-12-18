"""#130 — render the sheets the census / ballot check names, with each instance circled.

usage (repo root): PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python \
    experiments/redundant_names_130/eyeball.py LABEL SHEET.kicad_sch[:X,Y[:X2,Y2]] ...

Each SHEET is rendered full-page (``render_schematic``, 150 dpi) into
``renders/schematic/<date>/LABEL/``. Every detector instance on the sheet is drawn on a
zoomed crop: a red circle on the redundant item and a blue square on the item it duplicates.
With no instance, the optional ``:X,Y[:X2,Y2]`` points (mm) are circled instead (used for
the closest same-name pairs on separate runs). Crops are ``<stem>_zoom<i>.png``.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

DPI = 150
HALF_MM = (40.0, 28.0)


def px(v: float) -> int:
    return round(v / 25.4 * DPI)


# importing kicad_mcp puts this checkout's packages/*/src on sys.path
importlib.import_module("kicad_mcp")


def main():
    from kicad_mcp.render_dir import category_render_dir
    from PIL import Image, ImageDraw
    from silkroute.core.rendering import render_schematic
    from silkroute.schematic.authoring.sch.redundant_names import redundant_names_of_sch


    out = category_render_dir("schematic", sys.argv[1])
    for arg in sys.argv[2:]:
        path, *pts = arg.split(":")
        sch = Path(path)
        png = out / f"{sch.stem}.png"
        r = render_schematic(sch, png, dpi=DPI)
        if not r.get("ok"):
            print("RENDER FAILED", sch, r)
            continue
        found = redundant_names_of_sch(sch)
        marks = [(f["item"]["at"], f["kept"]["at"], f"{f['subtype']} {f['net']} {f['path_mm']}")
                 for f in found]
        if not marks and pts:
            p = [tuple(map(float, s.split(","))) for s in pts]
            marks = [(p[0], p[-1], "probe")]
        img = Image.open(png).convert("RGB")
        for i, (a, b, text) in enumerate(marks):
            d = ImageDraw.Draw(img := img.copy())
            d.ellipse([px(a[0]) - 18, px(a[1]) - 18, px(a[0]) + 18, px(a[1]) + 18], outline="red", width=3)
            d.rectangle([px(b[0]) - 14, px(b[1]) - 14, px(b[0]) + 14, px(b[1]) + 14], outline="blue", width=3)
            cx, cy = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            box = (px(cx - HALF_MM[0]), px(cy - HALF_MM[1]), px(cx + HALF_MM[0]), px(cy + HALF_MM[1]))
            zoom = out / f"{sch.stem}_zoom{i}.png"
            img.crop(box).save(zoom)
            print(zoom.relative_to(out.parents[2]), text)


if __name__ == "__main__":
    main()
