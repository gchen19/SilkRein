from __future__ import annotations
import json, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
R = Path(sys.argv[1])
HERE = Path(__file__).parent
V = json.loads((HERE / "verdicts_1802.json").read_text())
try:
    F = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 17)
except OSError:
    F = ImageFont.load_default()
CELL, COLS, LBL = 430, 4, 26

def sheet(names, labels, out, cols=COLS):
    rows = (len(names) + cols - 1) // cols
    W, H = cols * CELL, rows * (CELL + LBL)
    canv = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(canv)
    for i, (n, lab) in enumerate(zip(names, labels)):
        p = R / n
        if not p.is_file():
            continue
        im = Image.open(p).convert("RGB")
        im.thumbnail((CELL - 6, CELL - 6), Image.LANCZOS)
        cx, cy = (i % cols) * CELL, (i // cols) * (CELL + LBL)
        canv.paste(im, (cx + (CELL - im.width) // 2, cy + LBL + (CELL - LBL - im.height) // 2))
        d.text((cx + 4, cy + 4), lab, fill="black", font=F)
        d.rectangle([cx, cy, cx + CELL - 1, cy + CELL + LBL - 1], outline=(190, 190, 190))
    canv.save(R / out)
    print(out, canv.size)

for verd in ("PHANTOM", "BORDERLINE", "REAL"):
    idx = [(i, r) for i, r in enumerate(V, 1) if r["verdict"] == verd]
    names = [f"hard{i:02d}_{r['fixture']}_{r['caption'].replace('[','').replace('] ','_').replace(' ','_')}.boxed.png"
             for i, r in idx]
    labels = [f"{r['fixture'][:20]} {r['caption'].split('] ')[-1][:8]} ink={r.get('ink_mm2',0):.3f}"
              for i, r in idx]
    for k in range(0, len(names), 16):
        sheet(names[k:k+16], labels[k:k+16], f"MONTAGE_{verd}_{k//16}.png")

nm = json.loads((HERE / "nearmiss_ink_1802.json").read_text())
nm = [r for r in nm if "caption_box" in r]
sheet([f"graze_{r['fixture']}.boxed.png" for r in nm],
      [f"{r['fixture'][:18]} {r['scorer_area']:.3f}->ink {r['caption_body_ink_mm2']:.4f}" for r in nm],
      "MONTAGE_NEARMISS.png", cols=5)
sf = json.loads((HERE / "soft_ink_1802.json").read_text())
names, labels = [], []
for k, r in enumerate(sf, 1):
    if "svg_ink_mm2" not in r: continue
    names.append(f"soft{k:02d}_{r['fixture']}.boxed.png")
    labels.append(f"{r['fixture'][:18]} {r['scorer_area']:.2f}->ink {r['svg_ink_mm2']:.3f}")
sheet(names, labels, "MONTAGE_SOFT.png")
