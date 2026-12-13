"""SR-1814 — blind judging sets for arm E on the sealed SR-1777 TEST set.

    python build_judging.py --out judging/test [--split test]

Pairs per fixture (when both sides exist): E–R, E–H, R–H. Plus 2 JITTERED
identical controls per batch (R vs R re-rendered at a different DPI with a small
pad, so a pixel diff cannot find them — SR-1810's lesson). Seeded order and sides,
arms never named, <= 36 images per batch, and J2 gets the side-swapped copy
(`pair_NN_m.png`). The judge prompt is SR-1810's `prompts/judge_schematic.md`
verbatim, plus a per-batch trailer with the paths. key.json is never shown to a
judge.

Arm sources:
  E  runs/<split>/<name>/build/<name>.kicad_sch       (agent-posed, parity-exact)
  R  ../sealed_large_1777/emits_R/<name>/<name>.kicad_sch   (default emit)
  H  ../sealed_large_1777/reference.py crop of the designer's sheet
"""
import argparse
import json
import random
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
SL = HERE.parent / "sealed_large_1777"
SEED = 1814
MAXW = 1500
PER_BATCH = 36
DPI = 120


def render_sch(sch: Path, png: Path, dpi=DPI) -> Path:
    if not png.exists():
        from kicad_mcp.rendering import render_schematic
        render_schematic(str(sch), str(png), crop=True, dpi=dpi)
    return png


def render_h(name: str, png: Path, src_root: Path) -> Path:
    if not png.exists():
        sys.path.insert(0, str(SL))
        import reference
        reference.DPI = DPI
        prov = json.loads((SL / "fixtures" / name / "provenance.json").read_text())
        reference.render(reference.svg_for(prov, src_root, SL / "data" / "svg_cache"),
                         reference.crop_box(prov, src_root), png)
    return png


def pair_image(lp, rp, path, jitter=False):
    left, right = Image.open(lp).convert("RGB"), Image.open(rp).convert("RGB")
    left, right = [p.resize((MAXW, int(p.height * MAXW / p.width))) if p.width > MAXW else p
                   for p in (left, right)]
    if jitter:
        pad = Image.new("RGB", (right.width + 6, right.height + 4), "white")
        pad.paste(right, (4, 2))
        right = pad
    h = max(left.height, right.height) + 60
    im = Image.new("RGB", (left.width + right.width + 60, h), "white")
    dr = ImageDraw.Draw(im)
    im.paste(left, (0, 60))
    im.paste(right, (left.width + 60, 60))
    dr.text((10, 10), "LEFT", fill="black")
    dr.text((left.width + 70, 10), "RIGHT", fill="black")
    dr.line([(left.width + 30, 0), (left.width + 30, h)], fill="black", width=3)
    im.save(path)


def ok_rows(path: Path) -> set:
    if not path.exists():
        return set()
    return {r["name"] for r in map(json.loads, path.read_text().splitlines()) if r.get("parity")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--split", default="test")
    ap.add_argument("--src-root", type=Path, default=Path("/home/user/SilkRoute"))
    a = ap.parse_args()
    sealed = json.loads((SL / "sealed.json").read_text())
    names = sorted(u["name"] for u in sealed["usable"] if u["split"] == a.split)
    r_ok = ok_rows(SL / "data" / f"arm_R_{a.split}.jsonl")
    e_ok = ok_rows(HERE / "data" / f"arm_E_{a.split}.jsonl")
    sheets = a.out / "sheets"
    sheets.mkdir(parents=True, exist_ok=True)
    png = {}
    for n in names:
        if n in r_ok:
            png[(n, "R")] = render_sch(SL / "emits_R" / n / f"{n}.kicad_sch", sheets / f"{n}__R.png")
        if n in e_ok:
            png[(n, "E")] = render_sch(HERE / "runs" / a.split / n / "build" / f"{n}.kicad_sch",
                                       sheets / f"{n}__E.png")
        png[(n, "H")] = render_h(n, sheets / f"{n}__H.png", a.src_root)
    rng = random.Random(SEED)
    items = []
    for n in names:
        for x, y in (("E", "R"), ("E", "H"), ("R", "H")):
            items.append((n, x, y))          # a missing side is resolved in analysis
    rng.shuffle(items)
    nb = -(-len(items) // (PER_BATCH - 2))
    ctrl_pool = [n for n in names if (n, "R") in png]
    judge_prompt = (HERE / "prompts" / "judge_schematic.md").read_text()
    for b in range(nb):
        chunk = items[b * (PER_BATCH - 2):(b + 1) * (PER_BATCH - 2)]
        chunk += [(n, "R", "Rj") for n in rng.sample(ctrl_pool, 2)]
        rng.shuffle(chunk)
        bdir = a.out / f"b{b + 1}"
        bdir.mkdir(parents=True, exist_ok=True)
        key = {}
        for i, (n, x, y) in enumerate(chunk, 1):
            pid = f"pair_{i:02d}"
            if y == "Rj":
                rj = render_sch(SL / "emits_R" / n / f"{n}.kicad_sch", sheets / f"{n}__Rj.png", dpi=DPI - 4)
                sides = [(x, png[(n, "R")]), ("R", rj)]
                kind = "control"
            else:
                if (n, x) not in png or (n, y) not in png:
                    key[pid] = {"fixture": n, "kind": f"{x}-{y}", "missing": [s for s in (x, y) if (n, s) not in png]}
                    continue
                sides = [(x, png[(n, x)]), (y, png[(n, y)])]
                kind = f"{x}-{y}"
            if rng.random() < 0.5:
                sides.reverse()
            key[pid] = {"fixture": n, "kind": kind, "LEFT": sides[0][0], "RIGHT": sides[1][0]}
            pair_image(sides[0][1], sides[1][1], bdir / f"{pid}.png", jitter=(kind == "control"))
            pair_image(sides[1][1], sides[0][1], bdir / f"{pid}_m.png", jitter=(kind == "control"))
        (bdir / "key.json").write_text(json.dumps(key, indent=1))
        shown = [p for p in key if "LEFT" in key[p]]
        for jn, m in (("J1", False), ("J2", True), ("J3", False)):
            imgs = "\n".join(str((bdir / (f"{p}_m.png" if m else f"{p}.png")).resolve()) for p in shown)
            (bdir / f"prompt_{jn}.txt").write_text(
                judge_prompt + f"\n\nYour answer file: {(bdir / f'{jn}.json').resolve()}\n"
                f"Your reasons file: {(bdir / f'{jn}.reasons.json').resolve()}\n"
                f"Use the pair id from each file name (e.g. pair_07). Read EVERY image "
                f"below with the Read tool:\n{imgs}\n")
    print(len(items), "pairs +", 2 * nb, "controls in", nb, "batches ->", a.out)


if __name__ == "__main__":
    main()
