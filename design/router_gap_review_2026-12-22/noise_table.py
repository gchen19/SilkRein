import json,statistics as st
from collections import defaultdict
R={}
for l in open(__import__('pathlib').Path(__file__).with_name('sweep_rows.jsonl')):
    r=json.loads(l); R[(r['board'],r['engine'],r['tag'])]=r
def fl(r): return r["unconnected"]+max(0,r["net_new_errors"]) if r.get("ok") else None
EPS=['base','R:eps1','R:eps2','R:eps3']
B=sorted({b for b,e,t in R if t=='R:eps1' and b[:2]!='x:'})
for e in('krt','fr','trouting','gridless'):
    be=wo=n=inert=0; cl0=cl1=0; rng=[]
    for b in B:
        c=[fl(R[(b,e,t)]) for t in EPS if (b,e,t) in R and fl(R[(b,e,t)]) is not None]
        if not c: continue
        rng.append((min(c),max(c))); b0=R[(b,e,'base')]
        K=[(t,r) for (bb,ee,t),r in R.items() if bb==b and ee==e and t not in EPS and t!='confirm_pour' and t[:3]!='gp_' and t[:4]!='hist' or (bb==b and ee==e and t=='hist2')]
        K=[(t,r) for t,r in K if fl(r) is not None]
        for t,r in K:
            n+=1; f=fl(r); be+=f<min(c); wo+=f>max(c); inert+=(r['vias'],r['track_mm'],f)==(b0['vias'],b0['track_mm'],fl(b0))
        cl0+=min(c)==0; cl1+=min([fl(r) for t,r in K]+c)==0
    print(e,'cells',n,'better',be,'worse',wo,'inside',n-be-wo,'identical to base',inert,'jitter ranges',rng,'| boards clean best-of-jitter',cl0,'best of all arms',cl1,'of',len(rng))
print('engine spread'); 
for b in B: print(b[:24],{e:fl(R[(b,e,'base')]) for e in('fr','krt','trouting','gridless') if (b,e,'base') in R})
V=defaultdict(list)
for b in B:
    r={e:R[(b,e,'base')] for e in('fr','krt','trouting','gridless') if fl(R.get((b,e,'base'),{}) or {}) is not None}
for t in ['viacost20','viacost50','viacost300']:
    x=[R[(b,'krt',t)] for b in B]; y=[R[(b,'krt','base')] for b in B]; print(t,[(a['vias'],c['vias']) for a,c in zip(x,y)],[round(a['track_mm']/c['track_mm'],2) for a,c in zip(x,y)],[(fl(a),fl(c)) for a,c in zip(x,y)])
for t in ['via4','via15','via40']:
    b_=[b for b in B if (b,'trouting',t) in R]; x=[R[(b,'trouting',t)] for b in b_]; y=[R[(b,'trouting','base')] for b in b_]; print(t,[(a['vias'],c['vias']) for a,c in zip(x,y)],[(fl(a),fl(c)) for a,c in zip(x,y)])
for e in ('krt','fr','trouting','gridless'):
    for t in ('grid0.1','R:clr+20%','R:width_min','R:width+30%','R:via_min'):
        c=[(fl(R[(b,e,'base')]),fl(R[(b,e,t)])) for b in B if (b,e,t) in R and fl(R[(b,e,'base')]) is not None]
        if c: print(e,t,c)
