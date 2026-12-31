"""SR-2108 — blind pairs from two trees of rendered drawings (the per-PR judge pass).

usage: compose_pairs.py <out_dir> --modality schematic|pcb [--controls K] [--seed N] [--batch 22]
                        NAME_A=<dir> NAME_B=<dir>

Each dir holds <fixture>.png. Every fixture present in both becomes one pair with a seeded random side
(so a judge cannot learn "left is the new one"), plus K pixel-identical controls (SR-2108: the round-4
jittered controls were counted as judge errors when a judge noticed the 2.5 % shrink; identical sides
make any preference a position bias or a confabulation, nothing else). Writes batchN/<pid>.png, the
side-swapped <pid>_m.png and manifest.json in judge_api.py's layout, and <out>/key.json — the sealed
side assignment, which no judge (and no runner) reads; unseal it with judge_report.py.

--modality pcb (SR-2540): every side image must be a pcb_stimulus.py panel stack (evaluate.py's
_eval/pcb_stack.png). Anything else — the bare composite rounds 5-7 sent — is refused, because
judge_pcb.md describes the stack. Each pair PNG records both sides' panel lists.

--salience-floor (SR-3584, schematic pairs, OFF by default since SR-3598): when given, each real pair's
visible difference is measured first (salience.py: the share of the drawing's ink that changed at
whole-sheet viewing scale, after registering the two crops). A pair below the floor is NOT judged: it is
left out of every batch, recorded in key.json as below_salience with its measure, its composite written
to below_salience/ for the eyeball, and judge_report.py scores it TIE. Bare --salience-floor uses
salience.FLOOR; --salience-floor N sets it. It is off by default because ballot 3 (SR-3598) put all 39
single-defect pairs below the floor (0.003-0.045) while the human saw 33 and the judge agreed on 32:
ink-changed does not separate a defect a reader sees from a nudge nobody sees (SR-3432, 0.001-0.035).
Use it only for a study that is about whole-layout change. --no-salience-floor is kept as the explicit
form of the default.

--panel-width N (#1006): a side wider than this is reduced to it (default 1500). A sheet of 16 parts or
more is 2000-3500 px wide at 150 dpi, and at 1500 its texts cannot be read; give a width no sheet
reaches, and judge with judge_api.py --tiles, which sends full-size crops with the reduced pair.

--controls K is capped at the fixture count (one control per fixture, one arm each). With
--controls-both-arms the shortfall is drawn from the (fixture, arm) sides not used yet, so a
two-fixture set can carry four controls; off by default so earlier seeds reproduce their keys.
"""
import argparse
import json
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from compose import MAXW, pair_image  # noqa: E402
import pcb_stimulus  # noqa: E402
import salience  # noqa: E402


def split_by_salience(items, arms, floor):
    """(items to judge, [(fixture, arm, arm, measure) below the floor], {fixture: measure} of the judged
    real pairs); controls are always judged."""
    keep, below, measured = [], [], {}
    for f, x, y in items:
        if x == y:
            keep.append((f, x, y))
            continue
        m = salience.measure(Path(arms[x], f"{f}.png"), Path(arms[y], f"{f}.png"))
        m["floor"] = floor
        if m["score"] < floor:
            below.append((f, x, y, m))
        else:
            measured[f] = m
            keep.append((f, x, y))
    return keep, below, measured


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out")
    ap.add_argument("--modality", required=True, choices=("schematic", "pcb"))
    ap.add_argument("--controls", type=int, default=4)
    ap.add_argument("--controls-both-arms", action="store_true",
                    help="when K exceeds the fixture count, also use each fixture's other arm as a control")
    ap.add_argument("--seed", type=int, default=2108)
    ap.add_argument("--batch", type=int, default=22, help="pairs per batch dir")
    ap.add_argument("--salience-floor", type=float, nargs="?", const=salience.FLOOR, default=None,
                    help=f"opt in: schematic pairs below this salience score are TIE, not judged "
                    f"(bare flag = {salience.FLOOR}; off by default, SR-3598)")
    ap.add_argument("--no-salience-floor", dest="salience_floor", action="store_const", const=None,
                    help="judge every pair, however small its difference (the default)")
    ap.add_argument("--panel-width", type=int, default=MAXW, help="schematic pairs: widest side, in px")
    ap.add_argument("arms", nargs=2, metavar="NAME=DIR")
    a = ap.parse_args(argv)
    from PIL import Image

    arms = dict(s.split("=", 1) for s in a.arms)
    (na, da), (nb, db) = arms.items()
    sa, sb = set(p.stem for p in Path(da).glob("*.png")), set(p.stem for p in Path(db).glob("*.png"))
    common = sorted(sa & sb)
    # SR-2436: a stem on one side only is not an error, it is a finding — for a hierarchical set it
    # means the partition changed (a page the planner no longer emits, or a new one), which is not a
    # legibility pair (RESULTS_MULTISHEET_2389.md, protocol step 2). Say so rather than drop it silently.
    for name, only in ((na, sorted(sa - sb)), (nb, sorted(sb - sa))):
        if only:
            print(f"unpaired, only in {name}: {' '.join(only)}")
    if not common:
        raise SystemExit(f"no fixture rendered in both {da} and {db}")
    rng = random.Random(a.seed)
    items = [(f, na, nb) for f in common]
    for f in rng.sample(common, min(a.controls, len(common))):
        arm = rng.choice((na, nb))
        items.append((f, arm, arm))
    n_controls = min(a.controls, len(common))
    if a.controls_both_arms and a.controls > len(common):   # the (fixture, arm) sides not used yet, seeded
        used = {(f, x) for f, x, y in items if x == y}
        spare = [(f, arm) for f in common for arm in (na, nb) if (f, arm) not in used]
        for f, arm in rng.sample(spare, min(a.controls - len(common), len(spare))):
            items.append((f, arm, arm))
            n_controls += 1
    key, n, below, measured = {}, 0, [], {}
    if a.salience_floor is not None and a.modality == "schematic":
        items, below, measured = split_by_salience(items, arms, a.salience_floor)
        if not any(x != y for _, x, y in items):     # nothing real to judge: controls would check nothing
            items, n_controls = [], 0
    rng.shuffle(items)

    for i in range(0, len(items), a.batch):
        bi = i // a.batch + 1
        bdir = Path(a.out, f"batch{bi}")
        bdir.mkdir(parents=True, exist_ok=True)
        manifest = {}
        for f, x, y in items[i:i + a.batch]:
            n += 1
            pid = f"b{bi}_pair_{n:02d}"
            left, right = (x, y) if rng.random() < 0.5 else (y, x)
            L = Image.open(Path(arms[left], f"{f}.png")).convert("RGB")
            R = L.copy() if left == right else Image.open(Path(arms[right], f"{f}.png")).convert("RGB")
            if a.modality == "pcb":
                ml, mr = (pcb_stimulus.require_stack(Path(arms[s], f"{f}.png")) for s in (left, right))
                pcb_stimulus.save_png(pair_image(L, R, True), bdir / f"{pid}.png", pcb_stimulus.pair_meta(ml, mr))
                pcb_stimulus.save_png(pair_image(R, L, True), bdir / f"{pid}_m.png", pcb_stimulus.pair_meta(mr, ml))
            else:
                pair_image(L, R, False, a.panel_width).save(bdir / f"{pid}.png")
                pair_image(R, L, False, a.panel_width).save(bdir / f"{pid}_m.png")
            manifest[pid] = a.modality
            key[pid] = {"batch": bi, "fixture": f, "modality": a.modality, "left": left, "right": right,
                        "control": left == right}
            if left != right and f in measured:
                key[pid]["salience"] = measured[f]
        (bdir / "manifest.json").write_text(json.dumps(manifest, indent=1))
    for i, (f, x, y, m) in enumerate(below, 1):
        pid = f"s_pair_{i:02d}"
        left, right = (x, y) if rng.random() < 0.5 else (y, x)
        bdir = Path(a.out, "below_salience")
        bdir.mkdir(parents=True, exist_ok=True)
        with Image.open(Path(arms[left], f"{f}.png")) as L, Image.open(Path(arms[right], f"{f}.png")) as R:
            pair_image(L.convert("RGB"), R.convert("RGB"), False, a.panel_width).save(
                bdir / f"{pid}.png")
        key[pid] = {"batch": None, "fixture": f, "modality": a.modality, "left": left, "right": right,
                    "control": False, "below_salience": True, "salience_floor": a.salience_floor, "salience": m}
    if below:
        print(f"{len(below)} pair(s) below the salience floor {a.salience_floor:g}: scored TIE, not judged "
              f"({', '.join(f for f, *_ in below)})")
    Path(a.out, "key.json").write_text(json.dumps(key, indent=1))
    print(f"{len(common)} fixtures -> {len(items)} pairs ({n_controls} identical controls) in "
          f"{(len(items) + a.batch - 1) // a.batch} batches -> {a.out}")


if __name__ == "__main__":
    main()
