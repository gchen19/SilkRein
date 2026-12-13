import sys
import kicad_mcp.sexpr as S
def tag(n): 
    return str(n[0]) if isinstance(n,list) and n else None
def walk(n,t):
    if isinstance(n,list):
        if tag(n)==t: yield n
        for c in n: yield from walk(c,t)
def kids(n,t): return [c for c in n if isinstance(c,list) and tag(c)==t]
mode,path=sys.argv[1],sys.argv[2]
d=S.load(path)
if mode=='sch':
    lib=kids(d,'lib_symbols')[0]
    for sym in kids(lib,'symbol'):
        print('##',sym[1])
        for p in walk(sym,'pin'):
            at=kids(p,'at')[0]; nm=kids(p,'name')[0][1]; nu=kids(p,'number')[0][1]; ln=kids(p,'length')[0][1]
            print(f'   {nu}:{nm} at({at[1]},{at[2]}) ang{at[3]} len{ln} {p[1]}')
    for s in kids(d,'symbol'):
        ref=[p[2] for p in kids(s,'property') if p[1]=='Reference'][0]
        print(ref, kids(s,'lib_id')[0][1], kids(s,'at')[0][1:], kids(s,'mirror'))
else:
    for fp in kids(d,'footprint'):
        ref=[p[2] for p in kids(fp,'property') if p[1]=='Reference'][0]
        print('##',ref,fp[1],kids(fp,'at')[0][1:])
        xs=[];ys=[]
        for g in walk(fp,'fp_rect'), walk(fp,'fp_line'), walk(fp,'fp_poly'):
            for e in g:
                if 'CrtYd' in str(kids(e,'layer')):
                    for pt in list(walk(e,'start'))+list(walk(e,'end'))+list(walk(e,'xy')):
                        xs.append(float(pt[1]));ys.append(float(pt[2]))
        if xs: print('   crtyd',min(xs),min(ys),max(xs),max(ys))
        for p in kids(fp,'pad'):
            at=kids(p,'at')[0]; sz=kids(p,'size')[0]; net=kids(p,'net')
            print(f'   pad {p[1]} at{at[1:]} size{sz[1:]} {net[0][1:] if net else ""}')
