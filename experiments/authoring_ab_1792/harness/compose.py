"""SR-1798 — build blind side-by-side judge pairs (the SR-1774 protocol).

usage: compose.py <arms.json> <out_dir>
arms.json: {"<circuit>": {"<arm>": "<project_dir with _eval/>", ...}, ...}

Schematic pairs: every unordered pair of arms that have a schematic (A, B, C).
PCB pairs: every unordered pair of arms that have a board (A, B, C, D).
Plus one identical control pair per (circuit, modality). Seeded order and sides;
arms are never named in an image. Writes pair_NN.png, the side-swapped pair_NN_m.png,
and key.json (never shown to a judge).
"""
import itertools, json, os, random, sys
from PIL import Image, ImageDraw

SEED = 17981792
MAXW = 1500  # per side


def sch_panel(d):
    s = json.load(open(f"{d}/_eval/summary.json"))
    pages = [Image.open(p).convert("RGB") for p in s["sch_pages"]]
    w = max(p.width for p in pages)
    im = Image.new("RGB", (w, sum(p.height for p in pages) + 20 * (len(pages) - 1)), "white")
    y = 0
    for p in pages:
        im.paste(p, (0, y)); y += p.height + 20
    return im


def pcb_panel(d):
    base = f"{d}/_eval/pcb"
    layers = [Image.open(f"{base}{sfx}.png").convert("RGB") for sfx in ("", "_F_Cu", "_B_Cu") if os.path.exists(f"{base}{sfx}.png")]
    w = max(p.width for p in layers)
    im = Image.new("RGB", (w, sum(p.height for p in layers) + 30 * (len(layers) - 1)), "white")
    y = 0
    for p in layers:
        im.paste(p, (0, y)); y += p.height + 30
    return im


def pcb_stack(d):
    """The judged PCB side image since SR-2540/SR-2541/SR-2544: evaluate.py's labelled panel stack
    (front view + every copper layer). `pcb_panel` above is the rounds 1-4 three-panel stack."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import pcb_stimulus
    path = f"{d}/_eval/pcb_stack.png"
    if not os.path.exists(path):
        raise SystemExit(f"REFUSED: {path} is missing — re-run evaluate.py (or pcb_stimulus.py) on {d}")
    pcb_stimulus.require_stack(path)
    return Image.open(path).convert("RGB")


def pair_image(left, right, same_scale, maxw=MAXW):
    if same_scale:  # PCB: one mm-per-pixel for both sides, so board size is visible
        k = min(1.0, maxw / max(left.width, right.width))
        left, right = [p.resize((int(p.width * k), int(p.height * k))) for p in (left, right)]
    else:
        left, right = [p.resize((maxw, int(p.height * maxw / p.width))) if p.width > maxw else p for p in (left, right)]
    h = max(left.height, right.height) + 60
    im = Image.new("RGB", (left.width + right.width + 60, h), "white")
    dr = ImageDraw.Draw(im)
    im.paste(left, (0, 60)); im.paste(right, (left.width + 60, 60))
    dr.text((10, 10), "LEFT", fill="black"); dr.text((left.width + 70, 10), "RIGHT", fill="black")
    dr.line([(left.width + 30, 0), (left.width + 30, h)], fill="black", width=3)
    return im


if __name__ == "__main__":
    arms, out = json.load(open(sys.argv[1])), sys.argv[2]
    os.makedirs(out, exist_ok=True)
    rng = random.Random(SEED)
    items = []
    for circuit, amap in sorted(arms.items()):
        for modality, want in (("schematic", {"A", "B", "Br", "C"}), ("pcb", {"A", "B", "Br", "C", "D", "D2"})):  # Br, D2 = supplementary (deviations, see RESULTS.md)
            present = [a for a in sorted(amap) if a in want]
            for a, b in itertools.combinations(present, 2):
                items.append((circuit, modality, a, b))
            c = rng.choice(present)
            items.append((circuit, modality, c, c))  # identical control
    rng.shuffle(items)
    key = {}
    for i, (circuit, modality, a, b) in enumerate(items, 1):
        left, right = (a, b) if rng.random() < 0.5 else (b, a)
        panel = sch_panel if modality == "schematic" else pcb_panel
        L, R = panel(arms[circuit][left]), panel(arms[circuit][right])
        if a == b:  # SR-1810: jitter the control so a pixel diff cannot identify it (SR-1798 judges did)
            j = R.resize((int(R.width * 0.975), int(R.height * 0.975)))
            R = Image.new("RGB", (R.width, R.height), "white")
            R.paste(j, (7 + rng.randrange(8), 5 + rng.randrange(8)))
        pid = f"pair_{i:02d}"
        pair_image(L, R, modality == "pcb").save(f"{out}/{pid}.png")
        pair_image(R, L, modality == "pcb").save(f"{out}/{pid}_m.png")
        key[pid] = {"circuit": circuit, "modality": modality, "left": left, "right": right, "control": a == b}
    json.dump(key, open(f"{out}/key.json", "w"), indent=1)
    print(len(key), "pairs ->", out)
