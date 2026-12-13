"""Overlay diagnose() defect LOCATIONS onto a rendered schematic — the eyeball-review companion.

A bare schematic PNG tells you a cluster has, say, "4 lethal / 1 hard" but not WHERE — and a
``cluster_bbox_overlap`` or a wire-through-a-resistor is near-impossible to spot by scanning the whole
sheet. This marks every violation at its exact mm location so review is a glance, not a hunt.

The map is exact: ``render_schematic`` draws the full sheet, so sheet mm (x, y) -> pixel (x·s, y·s)
with ``s = dpi/25.4`` and the sheet origin at pixel (0, 0). Markers: red circle = lethal, orange box =
hard (``cluster_bbox_overlap`` drawn at its real W×H parsed from the description), faint yellow dot =
soft. Cosmetic is omitted by default (too many; it's noise for a defect hunt). A numbered legend is
burned into the bottom margin and written to ``<png>.defects.txt``.

Library use (the common path — you already have geom/spec in hand):

    from annotate_schematic_defects import annotate_schematic
    res = annotate_schematic(sch_path, spec, out_png, dpi=150)   # renders + overlays; returns lex+legend

Or overlay onto an already-rendered PNG given the diagnose() violations:

    from annotate_schematic_defects import overlay_defects
    overlay_defects(png_path, diag["violations"], dpi=150)

CLI:

    python kicad_mcp/scripts/annotate_schematic_defects.py <sch.kicad_sch> <spec.json> [--out P] [--dpi 150]
"""
from __future__ import annotations

import re
from pathlib import Path

_TIER_COLOR = {"lethal": (220, 30, 30), "hard": (235, 130, 0), "soft": (210, 190, 0)}
_WH_RE = re.compile(r"by\s+([\d.]+)\s*[×x]\s*([\d.]+)\s*mm")


def _font(size, bold=False):
    from PIL import ImageFont
    for name in (("DejaVuSans-Bold.ttf",) if bold else ()) + ("DejaVuSans.ttf",):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def overlay_defects(png_path, violations, *, dpi: int = 150, include_soft: bool = True,
                    include_cosmetic: bool = False):
    """Draw markers for each violation onto ``png_path`` IN PLACE. Returns the legend
    ``[(n, tier, kind, description), ...]`` (only the numbered = non-soft entries). Also writes
    ``<png_path>.defects.txt``. ``violations`` is the ``diagnose()`` list (dicts with tier/kind/
    location/description)."""
    from PIL import Image, ImageDraw

    png_path = Path(png_path)
    scale = dpi / 25.4
    im = Image.open(png_path).convert("RGB")
    d = ImageDraw.Draw(im)
    fnum, fleg = _font(15, bold=True), _font(12)
    legend = []
    n = 0
    for v in violations:
        tier = v.get("tier")
        if tier == "cosmetic" and not include_cosmetic:
            continue
        loc = v.get("location")
        if not loc:
            continue
        px, py = loc[0] * scale, loc[1] * scale
        col = _TIER_COLOR.get(tier, (120, 120, 120))
        if tier == "soft":
            if include_soft:
                d.ellipse([px - 5, py - 5, px + 5, py + 5], outline=col, width=2)
            continue
        n += 1
        m = _WH_RE.search(v.get("description", "") or "") if v.get("kind") == "cluster_bbox_overlap" else None
        if m:
            w, h = float(m.group(1)) * scale / 2, float(m.group(2)) * scale / 2
            d.rectangle([px - w, py - h, px + w, py + h], outline=col, width=3)
        else:
            r = 20
            d.ellipse([px - r, py - r, px + r, py + r], outline=col, width=3)
        d.text((px + 6, py - 22), str(n), fill=col, font=fnum)
        legend.append((n, tier, v.get("kind"), (v.get("description", "") or "")[:90]))
    # legend panel along the bottom margin
    if legend:
        ly = im.height - 14 * (len(legend) + 1) - 8
        d.rectangle([8, ly - 6, im.width - 8, im.height - 6], fill=(248, 248, 240), outline=(0, 0, 0))
        for i, (num, tier, kind, desc) in enumerate(legend):
            d.text((14, ly + i * 14), f"{num}. [{tier}] {kind} — {desc}",
                   fill=_TIER_COLOR.get(tier, (120, 120, 120)), font=fleg)
    im.save(png_path)
    Path(str(png_path) + ".defects.txt").write_text(
        "\n".join(f"{num}. [{tier}] {kind} — {desc}" for num, tier, kind, desc in legend) + "\n")
    return legend


def annotate_schematic(sch_path, spec, out_png, *, dpi: int = 150, include_soft: bool = True):
    """Render ``sch_path`` to ``out_png`` and overlay its diagnose() defects. ``spec`` is the parsed
    spec (or spec dict — passed straight to ``diagnose``). Returns ``{lex, legend, png}``."""
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.rendering import render_schematic

    sch_path, out_png = Path(sch_path), Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    diag = diagnose(sch_path, spec)
    render_schematic(sch_path, out_png, dpi=dpi)
    legend = overlay_defects(out_png, diag["violations"], dpi=dpi, include_soft=include_soft)
    return {"lex": tuple(diag["lex"]), "legend": legend, "png": str(out_png)}


def _main(argv=None):
    import argparse
    import json

    from kicad_mcp.authoring.pcb_writer import parse_spec

    ap = argparse.ArgumentParser(description="Overlay diagnose() defects onto a rendered schematic.")
    ap.add_argument("sch", help="path to the .kicad_sch")
    ap.add_argument("spec", help="path to the circuit spec .json (for net/defect resolution)")
    ap.add_argument("--out", default=None, help="output PNG (default: <sch>.annotated.png)")
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--no-soft", action="store_true", help="omit faint soft-tier dots")
    a = ap.parse_args(argv)
    spec = parse_spec(json.loads(Path(a.spec).read_text()), strict=False)
    out = Path(a.out) if a.out else Path(a.sch).with_suffix(".annotated.png")
    res = annotate_schematic(a.sch, spec, out, dpi=a.dpi, include_soft=not a.no_soft)
    print(f"lex={res['lex']}  marked={len(res['legend'])}  ->  {res['png']}")
    for num, tier, kind, desc in res["legend"]:
        print(f"  {num}. [{tier}] {kind} — {desc}")


if __name__ == "__main__":
    _main()
