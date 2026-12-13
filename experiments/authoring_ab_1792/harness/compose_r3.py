"""SR-1810 — build the round-3 blind pairs from an EXPLICIT pair list (PREREGISTRATION_R3.md
+ amendment 1), not all combinations. Same panels, scaling, sides and jittered controls as
compose.py; split into batches of at most 40 images per judge.

usage: compose_r3.py <arms.json> <out_dir>
arms.json: {"<circuit>": {"<arm>": "<project dir with _eval/>"}, "_pairs": [[circuit, modality, a, b], ...],
            "_forfeit": [[circuit, modality, arm, reason], ...]}
"""
import json, os, random, sys
from PIL import Image
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from compose import sch_panel, pcb_panel, pair_image  # noqa: E402  (compose.py's __main__ work is guarded below)

SEED = 18101792
cfg, out = json.load(open(sys.argv[1])), sys.argv[2]
rng = random.Random(SEED)
items = [tuple(p) for p in cfg["_pairs"]]
for circuit in sorted(k for k in cfg if not k.startswith("_")):
    for modality in ("schematic", "pcb"):
        present = sorted({a for c, m, a, b in items if c == circuit and m == modality} |
                         {b for c, m, a, b in items if c == circuit and m == modality})
        if present:
            c = rng.choice(present)
            items.append((circuit, modality, c, c))
rng.shuffle(items)
batches = [items[i:i + 40] for i in range(0, len(items), 40)]
if len(batches) > 1:  # balance the batches
    n = (len(items) + 1) // 2
    batches = [items[:n], items[n:]]
key = {}
for bi, batch in enumerate(batches, 1):
    bdir = f"{out}/batch{bi}"
    os.makedirs(bdir, exist_ok=True)
    manifest = {}
    for i, (circuit, modality, a, b) in enumerate(batch, 1):
        left, right = (a, b) if rng.random() < 0.5 else (b, a)
        panel = sch_panel if modality == "schematic" else pcb_panel
        L, R = panel(cfg[circuit][left]), panel(cfg[circuit][right])
        if a == b:
            j = R.resize((int(R.width * 0.975), int(R.height * 0.975)))
            R = Image.new("RGB", (R.width, R.height), "white")
            R.paste(j, (7 + rng.randrange(8), 5 + rng.randrange(8)))
        pid = f"b{bi}_pair_{i:02d}"
        pair_image(L, R, modality == "pcb").save(f"{bdir}/{pid}.png")
        pair_image(R, L, modality == "pcb").save(f"{bdir}/{pid}_m.png")
        manifest[pid] = modality
        key[pid] = {"batch": bi, "circuit": circuit, "modality": modality, "left": left, "right": right, "control": a == b}
    json.dump(manifest, open(f"{bdir}/manifest.json", "w"), indent=1)
json.dump(key, open(f"{out}/key.json", "w"), indent=1)
json.dump(cfg.get("_forfeit", []), open(f"{out}/forfeits.json", "w"), indent=1)
print(len(key), "pairs in", len(batches), "batches ->", out)
