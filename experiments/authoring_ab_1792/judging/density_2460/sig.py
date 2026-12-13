import sys, glob, os
from kicad_mcp.authoring.authored_split_gate import label_collisions
for root in sys.argv[1:]:
    for d in sorted(glob.glob(root + "/*/")):
        proj = os.path.basename(d.rstrip("/"))
        for f in sorted(glob.glob(d + "*.kicad_sch")):
            st = os.path.basename(f)[:-10]
            if st == proj: continue
            m = label_collisions(f)
            print(f"{root.split('/')[-2]}/{root.split('/')[-1]} {proj}/{st}: {m['count']} {m['kinds']}")
