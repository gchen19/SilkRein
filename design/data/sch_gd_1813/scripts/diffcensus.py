import json, sys
from pathlib import Path
B = json.loads(Path(sys.argv[1]).read_text()); A = json.loads(Path(sys.argv[2]).read_text())
LENS = ("default", "selector", "eyeball")
tot = {l: ([0,0,0,0],[0,0,0,0]) for l in LENS}
moved = {l: [] for l in LENS}
floor_moved = []; rescue_moved = []
for fx in sorted(B):
    b, a = B[fx], A[fx]
    if "error" in b or "error" in a:
        print(f"ERR {fx} {b.get('error')} / {a.get('error')}"); continue
    for l in LENS:
        for i in range(4):
            tot[l][0][i] += b[l]["lex"][i]; tot[l][1][i] += a[l]["lex"][i]
        if b[l]["digest"] != a[l]["digest"]:
            moved[l].append(fx)
    if b["eyeball"]["floor_tier"] != a["eyeball"]["floor_tier"] or b["eyeball"]["floor_counts"] != a["eyeball"]["floor_counts"]:
        floor_moved.append((fx, b["eyeball"]["floor_counts"], a["eyeball"]["floor_counts"],
                            b["eyeball"]["floor_tier"], a["eyeball"]["floor_tier"]))
    if b["eyeball"]["rescue_counts"] != a["eyeball"]["rescue_counts"]:
        rescue_moved.append((fx, b["eyeball"]["rescue_counts"], a["eyeball"]["rescue_counts"]))
print("=== corpus lex sums (lethal, hard, soft, cosmetic) ===")
for l in LENS:
    print(f"{l:9s} before={tot[l][0]} after={tot[l][1]}  "
          f"delta={[tot[l][1][i]-tot[l][0][i] for i in range(4)]}  moved_digests={len(moved[l])}")
for l in LENS:
    if moved[l]:
        print(f"\n--- {l}: fixtures whose VERDICT LIST moved ({len(moved[l])}) ---")
        for fx in moved[l]:
            print(f"  {fx:26s} {B[fx][l]['lex']} -> {A[fx][l]['lex']}")
print(f"\n=== legibility FLOOR counts moved: {len(floor_moved)} ===")
for fx, bc, ac, bt, at in floor_moved:
    print(f"  {fx:26s} {bc} {bt} -> {ac} {at}")
print(f"\n=== RESCUE counts moved (eyeball ink-ON view; the ladder's own frame is ink-OFF): {len(rescue_moved)} ===")
for fx, bc, ac in rescue_moved:
    print(f"  {fx:26s} {bc} -> {ac}")
# per-kind census of the kinds in play
print("\n=== per-kind totals (eyeball lens) ===")
for lens in ("default", "eyeball"):
    for tag, D in (("before", B), ("after", A)):
        c = {}
        for fx in D:
            if "error" in D[fx]: continue
            for h in D[fx][lens]["hits"]:
                c[f"{h['tier']}:{h['kind']}"] = c.get(f"{h['tier']}:{h['kind']}", 0) + 1
        print(f"  {lens:8s} {tag:6s} {dict(sorted(c.items()))}")
