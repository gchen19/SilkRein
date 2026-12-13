"""SR-1642 pre-measure: share of drawn wire / defects on wire trees whose span exceeds tscircuit's cap."""
import re, json, glob, os, sys, warnings
warnings.filterwarnings("ignore")
from kicad_mcp import schematic_inspect as si
CAP = float(sys.argv[1]) if len(sys.argv) > 1 else 12.7
W = re.compile(r'\(wire\s*\(pts\s*\(xy ([\d.\-]+) ([\d.\-]+)\)\s*\(xy ([\d.\-]+) ([\d.\-]+)\)\s*\)')
D = os.environ["TS1642_CTL"]
def on_seg(p, s, eps=0.05):
    (x, y), (a, b, c, d) = p, s
    return (min(a, c) - eps <= x <= max(a, c) + eps) and (min(b, d) - eps <= y <= max(b, d) + eps) and (abs(a - c) < eps or abs(b - d) < eps)
rows = []
for f in sorted(glob.glob(D + "/*.kicad_sch")):
    txt = open(f).read()
    segs = [tuple(map(float, m)) for m in W.findall(txt)]
    n = len(segs); parent = list(range(n))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]; i = parent[i]
        return i
    for i in range(n):
        for j in range(i + 1, n):
            si_, sj = segs[i], segs[j]
            if any(on_seg(p, sj) for p in ((si_[0], si_[1]), (si_[2], si_[3]))) or any(on_seg(p, si_) for p in ((sj[0], sj[1]), (sj[2], sj[3]))):
                parent[find(i)] = find(j)
    trees = {}
    for i in range(n): trees.setdefault(find(i), []).append(segs[i])
    tot = long_mm = 0.0; long_trees = 0; long_segs = []
    for t in trees.values():
        xs = [v for s in t for v in (s[0], s[2])]; ys = [v for s in t for v in (s[1], s[3])]
        L = sum(abs(s[2] - s[0]) + abs(s[3] - s[1]) for s in t); tot += L
        if (max(xs) - min(xs)) + (max(ys) - min(ys)) > CAP:
            long_mm += L; long_trees += 1; long_segs += t
    r = si.score_schematic_report(f, lens="production")
    lh = [v for tier in ("lethal", "hard") for v in r["violations"].get(tier, [])] if isinstance(r["violations"], dict) else [v for v in r["violations"] if v.get("tier") in ("lethal", "hard", "LETHAL", "HARD")]
    on_long = sum(1 for v in lh if v.get("location") and any(on_seg(tuple(v["location"]), s, 0.6) for s in long_segs))
    rows.append(dict(fixture=os.path.basename(f)[:-10], lex=r["lex"], wire_mm=round(tot, 1), long_mm=round(long_mm, 1), trees=len(trees), long_trees=long_trees, lh=len(lh), lh_on_long=on_long))
    print(json.dumps(rows[-1]), flush=True)
T = lambda k: sum(r[k] for r in rows)
print("TOTAL wire_mm", round(T("wire_mm")), "long_mm", round(T("long_mm")), f"share {T('long_mm')/T('wire_mm'):.1%}", "trees", T("trees"), "long_trees", T("long_trees"), "L+H", T("lh"), "on_long", T("lh_on_long"))
