"""SR-1753: per net, segments by layer vs vias; and for every via, which nets' segment ends land on it."""
import collections, sys
from kicad_mcp import sexpr
doc = sexpr.load(sys.argv[1]); root = doc[0] if sexpr.tag_of(doc[0]) == "kicad_pcb" else doc
def kid(n, tag):
    return next((c for c in n if isinstance(c, list) and sexpr.tag_of(c) == tag), None)
def net_of(n):
    c = kid(n, "net"); return str(c[-1]).strip('"') if c else None
def pt(n, tag):
    c = kid(n, tag); return (round(float(c[1]), 3), round(float(c[2]), 3))
vias = [(pt(n, "at"), net_of(n)) for n in root if isinstance(n, list) and sexpr.tag_of(n) == "via"]
segs = [(pt(n, "start"), pt(n, "end"), net_of(n), str(kid(n, "layer")[1]).strip('"'))
        for n in root if isinstance(n, list) and sexpr.tag_of(n) == "segment"]
layers = collections.defaultdict(set); nvia = collections.Counter(n for _, n in vias)
for s, t, n, l in segs: layers[n].add(l)
print("nets with segments on >1 layer but ZERO vias of their own:")
for n, ls in sorted(layers.items()):
    if len(ls) > 1 and nvia[n] == 0: print(f"  {n}: layers {sorted(ls)}")
ends = collections.defaultdict(set)
for s, t, n, l in segs:
    ends[s].add(n); ends[t].add(n)
mis = collections.Counter()
for p, vn in vias:
    others = ends.get(p, set()) - {vn}
    for o in others: mis[(vn, o)] += 1
print("vias whose centre is a segment END of a DIFFERENT net (via net -> segment net):")
for (vn, o), k in mis.most_common(12): print(f"  via {vn:12s} <- {o:28s} x{k}")
print("total vias", len(vias), "segments", len(segs))
