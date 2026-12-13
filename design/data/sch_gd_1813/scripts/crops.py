"""SR-1813 eyeball crops: one 2400-dpi crop per promoted / control finding."""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path
from PIL import Image
from kicad_mcp.render_dir import category_render_dir
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

SCH = Path(sys.argv[1]).resolve()
OUT = category_render_dir("schematic", "1813-ink-tier")
DPI = 2400; PX = DPI / 25.4; PAD = 2.2
PDFD = OUT / "pdf"; PDFD.mkdir(exist_ok=True)
KINDS = {"annotation_over_foreign_body", "annotation_stack_illegible",
         "annotation_over_annotation", "sub_threshold_graze"}


def pdf_for(fx):
    p = PDFD / f"{fx}.pdf"
    if not p.is_file():
        subprocess.run(["kicad-cli", "sch", "export", "pdf", "-o", str(p),
                        str(SCH / f"{fx}.kicad_sch")], check=True, capture_output=True)
    return p


def crop(fx, cx, cy, name):
    x0, y0 = cx - PAD, cy - PAD
    subprocess.run(["pdftoppm", "-r", str(DPI), "-png", "-x", str(int(x0*PX)),
                    "-y", str(int(y0*PX)), "-W", str(int(2*PAD*PX)),
                    "-H", str(int(2*PAD*PX)), "-f", "1", "-l", "1",
                    str(pdf_for(fx)), str(OUT / name)], check=True, capture_output=True)
    got = sorted(OUT.glob(f"{name}-*.png"))
    if not got: return
    img = Image.open(got[0]).convert("RGB"); got[0].unlink()
    img.resize((img.width*3, img.height*3), Image.LANCZOS).save(OUT / f"{name}.png")


rows = []
for fx in sys.argv[2:]:
    p = SCH / f"{fx}.kicad_sch"
    d = diagnose(p, parse_spec(load_spec(fx), strict=False))
    n = 0
    for v in d["violations"]:
        if v["kind"] not in KINDS: continue
        if v["kind"] == "sub_threshold_graze" and "body" not in v["description"]: continue
        lx, ly = v["location"]; n += 1
        name = f"{fx}__{v['tier']}_{v['kind']}_{n}"
        crop(fx, lx, ly, name)
        rows.append((fx, v["tier"], v["kind"], round(v["overlap_area_mm2"],4),
                     (round(lx,1), round(ly,1)), v["description"], name + ".png"))
(OUT / "INDEX.md").write_text(
    "# SR-1813 — ink-tiered annotation findings, 2400 dpi crops (3x LANCZOS)\n\n"
    "| fixture | tier | kind | area field | @ | description | crop |\n|---|---|---|---|---|---|---|\n"
    + "\n".join(f"| {a} | {b} | {c} | {e} | {f} | {g} | `{h}` |" for a,b,c,e,f,g,h in rows) + "\n")
for r in rows: print(r[:5], r[6])
print("OUT", OUT)
