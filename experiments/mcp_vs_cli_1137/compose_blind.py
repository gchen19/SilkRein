"""Blind pairs for the judges: neutral names, seeded sides, identical controls, a key kept apart.
usage: compose_blind.py RUNS REPLAY OUT   (RUNS/<brief>/{cli,mcp}/m, REPLAY/{cascade,floorplan,sch}/<brief>/m)"""
import json
import random
import sys
from pathlib import Path

from PIL import Image, ImageChops

RUNS, REP, OUT = map(Path, sys.argv[1:4])
B = ["b1_buck", "b2_sensor", "b3_photodiode", "b4_lipo", "b5_can", "b6_motor", "b7_esp32", "b8_relay"]
CMP = [("pcb", "cascade"), ("pcb", "floorplan"), ("pcb", "mcp"), ("sch", "replay"), ("sch", "mcp")]

def folder(brief, side):
    return {"cli": RUNS / brief / "cli/m", "mcp": RUNS / brief / "mcp/m", "replay": REP / "sch" / brief / "m"}.get(side, REP / side / brief / "m")

def crop(p):
    im = Image.open(p).convert("RGB")
    box = ImageChops.difference(im, Image.new("RGB", im.size, im.getpixel((2, 2)))).getbbox()
    return im.crop((max(0, box[0] - 15), max(0, box[1] - 15), box[2] + 15, box[3] + 15)) if box else im

def pictures(kind, brief, side):
    """A board is one picture; a schematic is one picture per page."""
    d = folder(brief, side); out = []
    for p in [d / "pcb_rats.png"] if kind == "pcb" else sorted(d.glob("draw*.png")):
        im = Image.open(p).convert("RGB") if kind == "pcb" else crop(p)
        k = min(1.0, 1900 / max(im.size)); out.append(im.resize((int(im.width * k), int(im.height * k))))
    return out

if __name__ == "__main__":
    rng, key = random.Random(1137), {}
    for i in range(8):
        jobs = [(k, a, B[(i + c) % 8]) for c, (k, a) in enumerate(CMP)] + ([("sch" if i % 4 else "pcb", "control", B[(i + 5) % 8])] if i % 2 == 0 else [])
        rng.shuffle(jobs)
        for n, (kind, arm, brief) in enumerate(jobs):
            flip = rng.random() < .5
            for judge in ("p", "q"):
                sides = ["cli", "cli" if arm == "control" else arm]
                if flip != (judge == "q"):
                    sides.reverse()
                d = OUT / judge / f"batch{i}" / f"pair{n}"; d.mkdir(parents=True, exist_ok=True)
                for name, s in zip("AB", sides):
                    for m, im in enumerate(pictures(kind, brief, s), 1):
                        im.save(d / f"{name}{m}.png")
                (d / "BRIEF.md").write_text((RUNS / brief / "BRIEF.md").read_text()); (d / "KIND").write_text(kind)
                key[f"{judge}/batch{i}/pair{n}"] = {"kind": kind, "arm": arm, "brief": brief, "A": sides[0], "B": sides[1]}
    OUT.with_suffix(".key.json").write_text(json.dumps(key, indent=1)); print(len(key), "pair views")
