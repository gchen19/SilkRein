"""SR-1777 — blind pairwise judging sets (the kickoff §4 protocol).

    python judge_pairs.py --arm pin_aware --split dev --out data/judge_dev_pin_aware
    python judge_pairs.py --tally data/judge_dev_pin_aware

Per fixture where BOTH the arm and rec (parity.py's emit) passed parity: one
side-by-side composite, arms in a seeded random order and never named, plus a
mirrored copy for the second judge; ``n_identical`` rec-vs-rec controls are
shuffled in. Batches of <= 40. ``key.json`` resolves letters. TEST requires
``--prereg <committed file>`` (see README).
"""
from __future__ import annotations

import argparse
import json
import math
import random
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent

PROMPT = """You are judging schematic READABILITY. Each image shows two schematic
sheets of the SAME circuit side by side, labelled "Sheet A" (left) and
"Sheet B" (right). Decide which one an electrical engineer would rather read
and review. Criteria in priority order:
 1. connectivity that is misleading or hard to trace (wires through bodies or
    pins, wires/labels that look connected but are not, labels piled up);
 2. illegible text (reference/value text overlapping other text, wires or
    bodies);
 3. flow and organisation (parts near what they connect to, sensible
    orientation, no scattered parts, compact without crowding).
Say "tie" if there is no real difference. Do not guess which tool made which.
Read EVERY image file listed below with the Read tool. Then WRITE a JSON array
to {out} (use the Write tool), one object per image, in order:
  {{"pid": "r00", "prefer": "A"|"B"|"tie", "confidence": "low"|"medium"|"high",
    "reason": "<= 15 words"}}
Images: {images}
Reply with just "done" once the file is written."""


def composite(pngs, path_a, path_m):
    from PIL import Image, ImageDraw
    ims = [Image.open(p).convert("RGB") for p in pngs]
    for name, pair in ((path_a, ims), (path_m, ims[::-1])):
        h = max(im.height for im in pair) + 40
        w = sum(im.width for im in pair) + 60
        can = Image.new("RGB", (w, h), "white")
        dr = ImageDraw.Draw(can)
        x = 20
        for lab, im in zip("AB", pair):
            can.paste(im, (x, 36))
            dr.text((x, 8), f"Sheet {lab}", fill="black")
            x += im.width + 20
        dr.line([(pair[0].width + 30, 0), (pair[0].width + 30, h)], fill="gray", width=2)
        can.thumbnail((2400, 2400))
        can.save(name)


def render(sch: Path, png: Path) -> Path:
    if not png.exists():
        from kicad_mcp.rendering import render_schematic
        render_schematic(str(sch), str(png), crop=True, dpi=120)
    return png


def load_ok(path: Path) -> set:
    if not path.exists():
        return set()
    return {r["name"] for r in map(json.loads, path.read_text().splitlines()) if r.get("parity")}


def build(a) -> None:
    split = {r["name"]: r["split"] for r in json.loads((HERE / "manifest.json").read_text())["fixtures"]}
    if a.split == "test" and not (a.prereg and Path(a.prereg).exists()):
        raise SystemExit("TEST judging needs --prereg <committed pre-registration>")
    ok = load_ok(HERE / "data" / "parity.jsonl") & load_ok(HERE / "data" / f"arm_{a.arm}.jsonl")
    fxs = sorted(n for n in ok if split.get(n) == a.split)
    out = Path(a.out)
    sheets = out / "sheets"
    sheets.mkdir(parents=True, exist_ok=True)
    png = {}
    for fx in fxs:
        png[(fx, "rec")] = render(HERE / "emits" / fx / f"{fx}.kicad_sch", sheets / f"{fx}__rec.png")
        png[(fx, a.arm)] = render(HERE / f"emits_{a.arm}" / fx / f"{fx}.kicad_sch",
                                  sheets / f"{fx}__{a.arm}.png")
    rng = random.Random(a.seed)
    items = [(fx, a.arm) for fx in fxs]
    items += [(fx, "identical") for fx in rng.sample(fxs, min(a.n_identical, len(fxs)))]
    rng.shuffle(items)
    nb = math.ceil(len(items) / a.batch)
    for bi in range(nb):
        bdir = out / f"b{bi + 1}"
        bdir.mkdir(exist_ok=True)
        key = {}
        for j, (fx, arm) in enumerate(items[bi * a.batch:(bi + 1) * a.batch]):
            rid = f"r{j:02d}"
            if arm == "identical":
                order = ["rec", "rec"]
            else:
                order = [arm, "rec"]
                rng.shuffle(order)
            key[rid] = {"fixture": fx, "A": order[0], "B": order[1],
                        "kind": "identical" if arm == "identical" else arm}
            composite([png[(fx, order[0])], png[(fx, order[1])]],
                      bdir / f"{rid}.png", bdir / f"{rid}_m.png")
        (bdir / "key.json").write_text(json.dumps(key, indent=1))
        for jn, mirrored in (("J1", False), ("J2", True), ("J3", False)):
            imgs = [str((bdir / (f"{r}_m.png" if mirrored else f"{r}.png")).resolve()) for r in key]
            (bdir / f"prompt_{jn}.txt").write_text(
                PROMPT.format(out=(bdir / f"judge_{jn}.json").resolve(), images="\n".join(imgs)))
    print(len(items), "items in", nb, "batches ->", out)


def tally(d: Path) -> None:
    wins = {}
    ctrl = [0, 0]
    for bdir in sorted(d.glob("b*")):
        key = json.loads((bdir / "key.json").read_text())
        votes = {}
        for jf in sorted(bdir.glob("judge_J*.json")):
            mirrored = jf.stem.endswith("J2")
            for v in json.loads(jf.read_text()):
                p = v["prefer"]
                if mirrored and p in "AB":
                    p = "B" if p == "A" else "A"
                k = key[v["pid"]]
                arm = k[p] if p in "AB" else "tie"
                votes.setdefault(v["pid"], []).append(arm)
        for pid, vs in votes.items():
            k = key[pid]
            if k["kind"] == "identical":
                ctrl[0] += sum(1 for x in vs if x != "tie")
                ctrl[1] += len(vs)
                continue
            cand = k["A"] if k["A"] != "rec" else k["B"]
            nc, nr = vs.count(cand), vs.count("rec")
            res = cand if nc > nr else "rec" if nr > nc else "tie"
            wins.setdefault(res, []).append((k["fixture"], vs))
    w, l = len(wins.get(next((x for x in wins if x not in ("rec", "tie")), "_"), [])), len(wins.get("rec", []))
    t = len(wins.get("tie", []))
    from math import comb
    n = w + l
    p = sum(comb(n, i) for i in range(w, n + 1)) / 2 ** n if n else 1.0
    print(f"arm W={w} L={l} T={t}; one-sided sign p={p:.4f}; control false prefs {ctrl[0]}/{ctrl[1]}")
    for res, rows in wins.items():
        for fx, vs in rows:
            print(f"  {res:10s} {fx:60s} {vs}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm")
    ap.add_argument("--split", choices=("dev", "test"), default="dev")
    ap.add_argument("--out")
    ap.add_argument("--batch", type=int, default=40)
    ap.add_argument("--n-identical", type=int, default=3)
    ap.add_argument("--seed", type=int, default=1777)
    ap.add_argument("--prereg")
    ap.add_argument("--tally")
    a = ap.parse_args()
    if a.tally:
        tally(Path(a.tally))
    else:
        build(a)


if __name__ == "__main__":
    main()
