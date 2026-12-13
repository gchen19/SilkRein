"""SR-1777 — render the human references: each fixture's ORIGINAL drawing (the
whole source sheet, or the carved block's crop of it), for the judges.

These are the designer's sheets, not pipeline emits, so rendering them does not
break the TEST seal. Still, look at TEST references only when a pre-registered
test needs them.

    python reference.py --src-root ~/SilkRoute [--split dev]
    -> kicad_mcp/renders/schematic/<date>/1777-reference/<split>/<name>.png
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from kicad_mcp import sexpr
from kicad_mcp.authoring.sch_extractor import _parse_lib_symbol_pins
from kicad_mcp.render_dir import category_render_dir

from carve import extents, placed_symbols

HERE = Path(__file__).resolve().parent
MARGIN_MM = 12.0
DPI = 150


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def svg_for(prov: dict, src_root: Path, cache: Path) -> Path:
    pro = src_root / prov["project"]
    d = cache / _norm(pro.stem)
    if not d.exists():
        d.mkdir(parents=True)
        subprocess.run(["kicad-cli", "sch", "export", "svg", "-e", "-o", str(d),
                        str(pro.with_suffix(".kicad_sch"))], check=True,
                       capture_output=True, timeout=900)
    name = prov["sheet_name"].strip("/")
    want = _norm(pro.stem + ("-" + name.replace("/", "-") if name else ""))
    for f in d.glob("*.svg"):
        if _norm(f.stem) == want:
            return f
    raise FileNotFoundError(f"no SVG for {prov['project']} {prov['sheet_name']} in {d}")


def crop_box(prov: dict, src_root: Path) -> tuple[float, float, float, float]:
    sch = src_root / prov["sheet_file"]
    path = prov["instance_path"]
    syms = placed_symbols(sch, path if path != "/" else "")
    lib_pins = _parse_lib_symbol_pins(sexpr.first(sexpr.load(sch), "lib_symbols"))
    refs = set(prov["refs"])
    boxes = [extents(s, lib_pins) for s in syms if s["ref"] in refs]
    return (min(b[0] for b in boxes) - MARGIN_MM, min(b[1] for b in boxes) - MARGIN_MM,
            max(b[2] for b in boxes) + MARGIN_MM, max(b[3] for b in boxes) + MARGIN_MM)


def render(svg: Path, box, out: Path) -> None:
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    txt = svg.read_text()
    txt = re.sub(r'width="[^"]*mm" height="[^"]*mm" viewBox="[^"]*"',
                 f'width="{w:.3f}mm" height="{h:.3f}mm" viewBox="{x0:.3f} {y0:.3f} {w:.3f} {h:.3f}"',
                 txt, count=1)
    tmp = out.with_suffix(".svg")
    tmp.write_text(txt)
    subprocess.run(["rsvg-convert", "-d", str(DPI), "-p", str(DPI), "-b", "white",
                    "-o", str(out), str(tmp)], check=True, timeout=300)
    tmp.unlink()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src-root", type=Path, required=True)
    ap.add_argument("--split", choices=("dev", "test", "all"), default="dev")
    ap.add_argument("--svg-cache", type=Path, default=HERE / "data" / "svg_cache")
    a = ap.parse_args()
    manifest = json.loads((HERE / "manifest.json").read_text())
    base = category_render_dir("schematic", "1777-reference")
    for r in manifest["fixtures"]:
        if a.split != "all" and r["split"] != a.split:
            continue
        prov = json.loads((HERE / "fixtures" / r["name"] / "provenance.json").read_text())
        out = base / r["split"] / f"{r['name']}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        render(svg_for(prov, a.src_root, a.svg_cache), crop_box(prov, a.src_root), out)
        print(out)


if __name__ == "__main__":
    main()
