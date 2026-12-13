import re
_W=re.compile(r'\(wire\s*\(pts\s*\(xy ([\d.\-]+) ([\d.\-]+)\)\s*\(xy ([\d.\-]+) ([\d.\-]+)\)\s*\)')
def wire_stats(txt):
    segs=[(float(a),float(b),float(c),float(d)) for a,b,c,d in _W.findall(txt)]
    L=sum(abs(c-a)+abs(d-b) for a,b,c,d in segs)
    # inter-segment crossings (proper X) between axis-aligned segs
    H=[(min(a,c),max(a,c),b) for a,b,c,d in segs if abs(b-d)<1e-6]
    V=[(a,min(b,d),max(b,d)) for a,b,c,d in segs if abs(a-c)<1e-6]
    X=sum(1 for x0,x1,y in H for x,y0,y1 in V if x0+1e-6<x<x1-1e-6 and y0+1e-6<y<y1-1e-6)
    dup=len(segs)-len({(min(a,c),min(b,d),max(a,c),max(b,d)) for a,b,c,d in segs})
    return {"wire_mm":round(L,1),"segs":len(segs),"x":X,"dup":dup}
