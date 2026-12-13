"""Render lever-on (and lever-off, for compare) sch_gd output for eyeballing.

PYTHONHASHSEED=0 PYTHONPATH=<orient>/kicad_mcp python3 scripts/_orient_render.py <fixture> [off]
Renders to kicad_mcp/renders/orient-2026-06-02/<fixture>-<mode>.png, then crops the
content bbox and upscales ~3x LANCZOS for legibility.
"""
import json
import sys
from pathlib import Path

from PIL import Image

from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd import serialize as ser
from kicad_mcp import rendering

REPO = Path(__file__).resolve().parents[1]
FIX = REPO / "kicad_mcp" / "tests" / "datasets" / "hand_authored_references"
OUT = REPO / "kicad_mcp" / "renders" / "orient-2026-06-02"


def _autocrop_upscale(png: Path, scale: float = 4.0):
    # Crop to the BLUE subsystem box / green wires (the circuit), then upscale.
    # The page frame + title block are red (~132,0,0); caps are also dark red, so
    # to bound the circuit we key on GREEN (wires) and BLUE (subsystem box + refs)
    # and CYAN (pin text) — the connective content — plus near-black.
    im = Image.open(png).convert("RGB")
    px = im.load()
    W, H = im.size
    minx, miny, maxx, maxy = W, H, 0, 0
    step = 1
    for y in range(0, H, step):
        for x in range(0, W, step):
            r, g, b = px[x, y]
            green = g > 90 and r < g - 30 and b < g - 30
            blue = b > 90 and r < b - 30 and g < b - 10
            cyan = g > 90 and b > 90 and r < 90
            if green or blue or cyan:
                minx = min(minx, x); miny = min(miny, y)
                maxx = max(maxx, x); maxy = max(maxy, y)
    if maxx > minx and maxy > miny:
        pad = 40
        box = (max(0, minx - pad), max(0, miny - pad),
               min(W, maxx + pad), min(H, maxy + pad))
        im = im.crop(box)
    im = im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
    im.save(png)


def render(name, mode):
    OUT.mkdir(parents=True, exist_ok=True)
    spec = json.loads((FIX / name / "spec.json").read_text())
    kw = {"connection_aware_orient": True} if mode == "on" else {}
    res = _run_once(spec, **kw)
    sch = OUT / f"{name}-{mode}.kicad_sch"
    ser.serialize_to_file(res.geometry, res.parts, res.catalog, sch, center_on_page=True)
    # kicad-cli needs a .kicad_pro alongside
    (sch.with_suffix(".kicad_pro")).write_text('{"board":{},"meta":{"version":1}}')
    png = OUT / f"{name}-{mode}.png"
    r = rendering.render_schematic(sch, png, dpi=150)
    if not r.get("ok"):
        print(name, mode, "RENDER FAIL", r.get("reason"))
        return
    _autocrop_upscale(png)
    print(name, mode, "->", png)


if __name__ == "__main__":
    name = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "on"
    render(name, mode)
