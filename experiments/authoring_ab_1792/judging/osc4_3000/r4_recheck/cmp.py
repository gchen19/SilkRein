import json,sys,os,math
from collections import Counter
H="/home/user/tmp/i3000/r4rc"; import sys
def load(arms,n):
    for a in arms:
        p=f"{H}/{a}/{n}/res.json"
        if os.path.exists(p): return json.load(open(p))
def flat(d,l):
    c=Counter()
    for t,ks in d.get(l+"_kinds",{}).items():
        for k,v in ks.items(): c[(t[0].upper(),k)]+=v
    return c
def run(title,names,ba,ha):
    print("##",title); tot=Counter()
    for n in names:
        b,h=load(ba,n),load(ha,n)
        if not b or not h: print(n,"MISSING",bool(b),bool(h)); continue
        osc=[v for v in h.get("production_viol",{}).get("hard",[]) if v[0]=="critical_attach_far" and ("oscillator" in v[2] or "load_cap" in v[2])]
        oscb=[v for v in b.get("production_viol",{}).get("hard",[]) if v[0]=="critical_attach_far" and ("oscillator" in v[2] or "load_cap" in v[2])]
        print(f"| {n} | {b['ok']}/{h['ok']} | {b.get('production')} -> {h.get('production')} | {b.get('eyeball')} -> {h.get('eyeball')} | osc {len(oscb)}->{len(osc)} | erc {b.get('erc')} / {h.get('erc')} | part {(b.get('netlist_partition') or {}).get('ok')}/{(h.get('netlist_partition') or {}).get('ok')} | sheets {b['sheets']==h['sheets']} | {h['error'] or ''}")
        for l in("production","eyeball"):
            cb,ch=flat(b,l),flat(h,l)
            up={f"{k[0]}:{k[1]}":f"{cb[k]}->{ch[k]}" for k in sorted(set(cb)|set(ch)) if ch[k]>cb[k] and k[0] in("LHS" if l=="eyeball" else "LH")}
            dn={f"{k[0]}:{k[1]}":f"{cb[k]}->{ch[k]}" for k in sorted(set(cb)|set(ch)) if ch[k]<cb[k] and k[0] in "LH"}
            print("    ",l,"UP",up,"DOWN",dn)
        for i,t in enumerate("LH"):
            for l in("production","eyeball"): tot[l,t,"b"]+=b[l][i]; tot[l,t,"h"]+=h[l][i]
    print(dict(tot))
names=sys.argv[3].split(",") if len(sys.argv)>3 else [l.strip().split("=")[1] for l in open("/home/user/tmp/i3000/r4/tune31.txt")]
run(sys.argv[1]+" -> "+sys.argv[2],names,sys.argv[1].split("+"),sys.argv[2].split("+"))
