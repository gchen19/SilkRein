"""Blind board pairs with no silkscreen on either side, so that a vote is about placement alone.
Every part's reference is drawn by this script in the middle of the part, the same way on both sides.
usage: compose_nosilk.py BOARDS OUT     BOARDS/<brief>/{cli,mcp,cascade,floorplan}/ holds a KiCad project; writes OUT/{p,q}/batch*/ and OUT.key.json"""
import json
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import measure as M

HERE = Path(__file__).resolve().parent
ARMS = ("cascade", "floorplan", "mcp")
BRIEFS = sorted(p.stem for p in (HERE / "briefs").glob("*.md"))
BOXES = """import json,sys,pcbnew
o={}
for f in pcbnew.LoadBoard(sys.argv[1]).GetFootprints():
    c=f.GetCourtyard(f.GetLayer()).BBox()
    if c.GetWidth()<=0: c=f.GetBoundingBox(False)
    o[f.GetReference()]=[v/1e6 for v in (c.GetLeft(),c.GetTop(),c.GetRight(),c.GetBottom())]
print("@@"+json.dumps(o))"""
DPMM, MARGIN = 400 / 25.4, 4

def draw(d, tmp, netlist):
    """The board of project folder d: pads, courtyards, outline, holes and ratsnest; no silkscreen, and no copper fill,
    which only one of the boards has."""
    tmp.mkdir(parents=True, exist_ok=True); pcb = next(d.glob("*.kicad_pcb"))
    rc, o, e = M.run([M.KPY, HERE / "geom.py", pcb, netlist])
    rc2, o2, e2 = M.run([M.KPY, "-c", BOXES, pcb])
    if rc or rc2:
        raise RuntimeError(e + e2)
    g, boxes = json.loads(o[o.index("{"):]), json.loads(o2.split("@@")[1])
    M.make(tmp / "pcb.pdf", ["kicad-cli", "pcb", "export", "pdf", "--mode-single", "-l", "F.Mask,F.Courtyard,Edge.Cuts", "-o", tmp / "pcb.pdf", pcb])
    M.make(tmp / "pcb.png", ["pdftoppm", "-r", "400", "-png", "-singlefile", tmp / "pcb.pdf", tmp / "pcb"])
    left, top, right, bottom = g["edge_abs"]
    px = lambda x, y: ((x - left + MARGIN) * DPMM, (y - top + MARGIN) * DPMM)
    im = Image.new("RGB", tuple(int(v) for v in px(right + MARGIN, bottom + MARGIN)), "white")
    im.paste(Image.open(tmp / "pcb.png").convert("RGB"), (-int((left - MARGIN) * DPMM), -int((top - MARGIN) * DPMM)))
    dr = ImageDraw.Draw(im)
    for x1, y1, x2, y2, rail in g["rats"]:
        dr.line([*px(x1, y1), *px(x2, y2)], fill="#e08000" if rail else "#1040d0", width=3)
    for ref, (a, b, c, e) in boxes.items():
        w, h = (c - a) * DPMM, (e - b) * DPMM
        size = max(15, min(34, int(min(max(w, h) / (0.62 * len(ref)), min(w, h) * 0.8))))
        dr.text(px((a + c) / 2, (b + e) / 2), ref, fill="black", anchor="mm", font=ImageFont.load_default(size), stroke_width=3, stroke_fill="white")
    k = min(1.0, 1900 / max(im.size)); return im.resize((int(im.width * k), int(im.height * k)))

if __name__ == "__main__":
    root, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    jobs = [(b, a) for b in BRIEFS for a in ("cli", *ARMS)]
    with ThreadPoolExecutor(4) as ex:
        pics = dict(zip(jobs, ex.map(lambda j: draw(root / j[0] / j[1], out.parent / "tmp" / "_".join(j), HERE / "netlists" / f"{j[0]}.xml"), jobs)))
    rng, key = random.Random(2911), {}
    pairs = [(b, a) for b in BRIEFS for a in ARMS]; batches = [[] for _ in range(4)]
    for i, p in enumerate(pairs):
        batches[(i // 3 + i % 3) % 4].append(p)  # the pairs of one brief go to different judges
    for i, b in enumerate(("b2_sensor", "b4_lipo", "b6_motor", "b8_relay")):
        batches[i].append((b, "control"))
    for i, batch in enumerate(batches):
        rng.shuffle(batch)
        for n, (brief, arm) in enumerate(batch):
            flip = rng.random() < .5
            for judge in ("p", "q"):
                sides = ["cli", "cli" if arm == "control" else arm]
                if flip != (judge == "q"):
                    sides.reverse()
                d = out / judge / f"batch{i}" / f"pair{n}"; d.mkdir(parents=True, exist_ok=True)
                for name, s in zip("AB", sides):
                    pics[brief, s].save(d / f"{name}1.png")
                (d / "BRIEF.md").write_text((HERE / "briefs" / f"{brief}.md").read_text())
                key[f"{judge}/batch{i}/pair{n}"] = {"kind": "pcb", "arm": arm, "brief": brief, "A": sides[0], "B": sides[1]}
    out.with_suffix(".key.json").write_text(json.dumps(key, indent=1)); print(len(key), "pair views,", [len(b) for b in batches], "per batch")
