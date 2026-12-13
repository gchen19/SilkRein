from __future__ import annotations
import json, collections
from pathlib import Path

HERE = Path(__file__).parent
rows = json.loads((HERE / "ink_1802.json").read_text())
rescore = json.loads((HERE / "rescore_1802.json").read_text())
BORDERLINE_MM = 0.05          # ~ half a pixel at 300 dpi (0.085 mm)

def cause(r):
    if r["caption"] == "mcu" or (r.get("text_pen_mm") == 0.4):
        return "text_box FRAME bbox (ink_bbox ignored by the wire branch)"
    f = r["across_frac_ink"]
    ax = r["wire_axis"]
    if f < 0:
        return ("leading side bearing (box x0 is ~0.50 mm left of the first glyph)"
                if ax == "V" else "above the cap line (box y0 is ~0.16 mm over the ink)")
    if f > 1:
        return ("past the last glyph (box x1 overhangs the ink)" if ax == "V"
                else "below the baseline (box y1 is ~0.27 mm under the ink)")
    return "inter-glyph gap (centreline lands between two strokes)"

out = []
for r in rows:
    if "ink_mm2" not in r:
        out.append({**r, "verdict": "UNMEASURED"})
        continue
    if r["ink_mm2"] > 0:
        v = "REAL"
    elif r["pen_clearance_mm"] < BORDERLINE_MM:
        v = "BORDERLINE"
    else:
        v = "PHANTOM"
    out.append({**r, "verdict": v, "cause": cause(r) if v != "REAL" else ""})

(HERE / "verdicts_1802.json").write_text(json.dumps(out, indent=1))
c = collections.Counter(r["verdict"] for r in out)
print("TOTALS:", dict(c), "of", len(out))
print()
hdr = f"{'fixture':26s} {'caption':18s} {'ax':2s} {'scorer':>7s} {'svg_ink':>8s} {'clear':>7s} {'acr_ink':>7s} verdict"
print(hdr); print("-" * len(hdr))
for r in sorted(out, key=lambda r: (r["verdict"], -r.get("ink_mm2", 0), r["fixture"])):
    print(f"{r['fixture']:26s} {r['caption']:18s} {r.get('wire_axis','?'):2s} "
          f"{r['scorer_area']:7.4f} {r.get('ink_mm2',float('nan')):8.5f} "
          f"{r.get('pen_clearance_mm',float('nan')):+7.4f} {r.get('across_frac_ink',0):7.2f} "
          f"{r['verdict']:10s} {r.get('cause','')}")
print()
print("PHANTOM/BORDERLINE causes:")
for k, n in collections.Counter(r["cause"] for r in out if r["verdict"] in ("PHANTOM", "BORDERLINE")).most_common():
    print(f"  {n:3d}  {k}")
print()
print("REAL ink distribution (mm2):",
      sorted(round(r["ink_mm2"], 4) for r in out if r["verdict"] == "REAL"))
print("BORDERLINE clearances (mm):",
      sorted(round(r["pen_clearance_mm"], 4) for r in out if r["verdict"] == "BORDERLINE"))
# per fixture
pf = collections.Counter()
for r in out:
    pf[(r["fixture"], r["verdict"])] += 1
print()
print("per-fixture:")
fixt = sorted({r["fixture"] for r in out})
for f in fixt:
    print(f"  {f:26s} REAL={pf[(f,'REAL')]} BORDERLINE={pf[(f,'BORDERLINE')]} PHANTOM={pf[(f,'PHANTOM')]}")
