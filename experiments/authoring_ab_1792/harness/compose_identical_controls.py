"""SR-2108 — pixel-identical controls: the LEFT side of a committed control pair composed with ITSELF.

usage: compose_identical_controls.py <batch_dir> <out_dir> PAIR_ID [PAIR_ID ...]
Round-4 controls are jittered (compose.py shrinks one side to 97.5 %), so a judge that notices the shrink
counts as a false preference. This arm removes the jitter: any preference here is position bias or
confabulation, nothing else. Writes <out>/<pid>.png, <pid>_m.png (the same image: the sides are equal) and
manifest.json in judge_api.py's layout. The pair ids are given explicitly — key.json is not read.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from compose import pair_image  # noqa: E402
from judge_api import PAIR_TOP_PX, find_divider  # noqa: E402
import pcb_stimulus  # noqa: E402


def main(batch_dir, out, pids):
    from PIL import Image
    os.makedirs(out, exist_ok=True)
    manifest = json.loads(Path(batch_dir, "manifest.json").read_text())
    for pid in pids:
        im = Image.open(Path(batch_dir, f"{pid}.png")).convert("RGB")
        x0, _ = find_divider(im)
        left = im.crop((0, PAIR_TOP_PX, x0, im.height))
        pair = pair_image(left, left.copy(), manifest[pid] == "pcb")
        for name in (f"{pid}.png", f"{pid}_m.png"):
            if manifest[pid] == "pcb":   # SR-2540: keep the stimulus record judge_api.py requires
                meta = pcb_stimulus.require_pair(Path(batch_dir, f"{pid}.png"))
                pcb_stimulus.save_png(pair, Path(out, name), {**meta, "RIGHT": meta["LEFT"]})
            else:
                pair.save(Path(out, name))
    json.dump({p: manifest[p] for p in pids}, open(Path(out, "manifest.json"), "w"), indent=1)
    print(len(pids), "identical controls ->", out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3:])
