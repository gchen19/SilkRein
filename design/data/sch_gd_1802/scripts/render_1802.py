"""SR-1802 step 5 -- eyeball evidence. One high-DPI crop per caption-ruler finding
(plus the 5 body x caption near-misses and the 14 SOFT stacks), each in two
flavours: RAW (exactly what KiCad draws) and BOXED (the same crop with the
scorer's caption bbox in red and the wire obstacle bbox in blue, so the
over-modelled box is visible next to the ink it claims to cover)."""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).parent))
HERE = Path(__file__).parent
SCH = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()
DPI = 2400
PX = DPI / 25.4
PAD = 1.6
OUT.mkdir(parents=True, exist_ok=True)
PDF = HERE / "pdf"
PDF.mkdir(exist_ok=True)


def pdf_for(fx: str) -> Path:
    p = PDF / f"{fx}.pdf"
    if not p.is_file():
        subprocess.run(["kicad-cli", "sch", "export", "pdf", "-o", str(p),
                        str(SCH / f"{fx}.kicad_sch")], check=True, capture_output=True)
    return p


def crop(fx: str, win, name: str, boxes=()):
    x0, y0, x1, y1 = win
    px = int(x0 * PX); py = int(y0 * PX)
    w = max(8, int((x1 - x0) * PX)); h = max(8, int((y1 - y0) * PX))
    pre = HERE / "crops" / name
    pre.parent.mkdir(exist_ok=True)
    subprocess.run(["pdftoppm", "-r", str(DPI), "-png", "-x", str(px), "-y", str(py),
                    "-W", str(w), "-H", str(h), "-f", "1", "-l", "1",
                    str(pdf_for(fx)), str(pre)], check=True, capture_output=True)
    got = sorted(pre.parent.glob(f"{name}-*.png"))
    if not got:
        return None
    img = Image.open(got[0]).convert("RGB")
    got[0].unlink()
    scale = 3
    img = img.resize((img.width * scale, img.height * scale), Image.LANCZOS)
    raw = OUT / f"{name}.raw.png"
    img.save(raw)
    if boxes:
        d = ImageDraw.Draw(img)
        for (bx0, by0, bx1, by1), col in boxes:
            d.rectangle([((bx0 - x0) * PX * scale, (by0 - y0) * PX * scale),
                         ((bx1 - x0) * PX * scale, (by1 - y0) * PX * scale)],
                        outline=col, width=3)
        img.save(OUT / f"{name}.boxed.png")
    return raw


index = ["# SR-1802 ink-verify crops", "",
         "Every crop is `kicad-cli sch export pdf` at 2400 dpi, 3x LANCZOS.",
         "`*.raw.png` is what KiCad draws; `*.boxed.png` adds the scorer's",
         "caption bbox (RED) and the wire-obstacle bbox (BLUE).", ""]

verdicts = json.loads((HERE / "verdicts_1802.json").read_text())
index += ["## The 47/48 HARD `label_over_annotation` (wire x caption)", "",
          "| # | fixture | caption | verdict | scorer mm2 | svg ink mm2 | clearance mm | crop |",
          "|---|---|---|---|---|---|---|---|"]
for i, r in enumerate(verdicts, 1):
    cb = r["caption_box"]; wb = r.get("wire_box", cb)
    win = (min(cb[0], wb[0]) - PAD, min(cb[1], wb[1]) - PAD,
           max(cb[2], wb[2]) + PAD, max(cb[3], wb[3]) + PAD)
    nm = f"hard{i:02d}_{r['fixture']}_{r['caption'].replace('[','').replace('] ','_').replace(' ','_')}"
    crop(r["fixture"], win, nm, boxes=((cb, (220, 0, 0)), (wb, (0, 60, 220))))
    index.append(f"| {i} | {r['fixture']} | `{r['caption']}` | **{r['verdict']}** | "
                 f"{r['scorer_area']:.4f} | {r.get('ink_mm2', float('nan')):.5f} | "
                 f"{r.get('pen_clearance_mm', float('nan')):+.4f} | `{nm}` |")
    print("crop", nm, flush=True)

nm_rows = json.loads((HERE / "nearmiss_ink_1802.json").read_text())
index += ["", "## The 5 body x caption grazes DEMOTED to cosmetic (< 0.5 mm2)", "",
          "| fixture | caption | body | scorer mm2 | svg ink mm2 | crop |", "|---|---|---|---|---|---|"]
for r in nm_rows:
    if "caption_box" not in r:
        continue
    cb, bb = r["caption_box"], r["body_box"]
    win = (min(cb[0], bb[0]) - PAD, min(cb[1], bb[1]) - PAD,
           max(cb[2], bb[2]) + PAD, max(cb[3], bb[3]) + PAD)
    nm = f"graze_{r['fixture']}"
    crop(r["fixture"], win, nm, boxes=((cb, (220, 0, 0)), (bb, (0, 140, 0))))
    index.append(f"| {r['fixture']} | `{r['caption']}` | {r['body']} | {r['scorer_area']:.4f} | "
                 f"{r['caption_body_ink_mm2']:.5f} | `{nm}` |")
    print("crop", nm, flush=True)

soft = json.loads((HERE / "soft_ink_1802.json").read_text())
rescore = json.loads((HERE / "rescore_1802.json").read_text())
index += ["", "## The 14 SOFT `annotation_over_annotation` stacks", "",
          "| fixture | pair | scorer mm2 | svg ink mm2 | clearance mm | crop |",
          "|---|---|---|---|---|---|"]
for k, r in enumerate(soft, 1):
    hit = next((h for h in rescore[r["fixture"]]["hits"]
                if h["kind"] == "annotation_over_annotation"
                and [i["name"] for i in h["items"]] == r["pair"]), None)
    if hit is None or "svg_ink_mm2" not in r:
        continue
    a, b = (i["bbox"] for i in hit["items"])
    win = (min(a[0], b[0]) - PAD, min(a[1], b[1]) - PAD,
           max(a[2], b[2]) + PAD, max(a[3], b[3]) + PAD)
    nm = f"soft{k:02d}_{r['fixture']}"
    crop(r["fixture"], win, nm, boxes=((a, (220, 0, 0)), (b, (0, 60, 220))))
    index.append(f"| {r['fixture']} | `{r['pair'][0]}` x `{r['pair'][1]}` | {r['scorer_area']:.3f} | "
                 f"{r['svg_ink_mm2']:.5f} | {r['min_pen_clearance_mm']:+.4f} | `{nm}` |")
    print("crop", nm, flush=True)

(OUT / "INDEX.md").write_text("\n".join(index) + "\n")
print("\nwrote", OUT)
