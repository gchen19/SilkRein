"""Keep the sheets that differ: changed_pairs.py <png_root> copies base/ and head/ PNGs to changed/{base,head},
leaving out a circuit whose two renders are pixel-identical (it can only tie; the skill judges changed sheets)."""
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageChops


def same(a, b):
    with Image.open(a) as x, Image.open(b) as y:
        return x.size == y.size and ImageChops.difference(x.convert("RGB"), y.convert("RGB")).getbbox() is None


root = Path(sys.argv[1])
sides = {side: {p.name for p in (root / side).glob("*.png")} for side in ("base", "head")}
if sides["base"] != sides["head"] or not sides["base"]:
    raise SystemExit(f"a sheet is missing on one side: only base {sorted(sides['base'] - sides['head'])}, "
                     f"only head {sorted(sides['head'] - sides['base'])}, {len(sides['base'])} base sheets")
shutil.rmtree(root / "changed", ignore_errors=True)
for base in sorted((root / "base").glob("*.png")):
    head = root / "head" / base.name
    if same(base, head):
        print(f"{base.stem}: identical on both sides, not a pair")
        continue
    for side in (base, head):
        target = root / "changed" / side.parent.name
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(side, target / side.name)
