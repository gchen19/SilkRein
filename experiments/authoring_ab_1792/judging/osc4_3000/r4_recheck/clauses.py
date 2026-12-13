import json,os
from collections import Counter
H="/home/user/tmp/i3000/r4rc"
names=[l.strip().split("=")[1] for f in ("../r4/tune31.txt","../r4/fresh4.txt") for l in open(f) if l.strip()]
def ld(a,n):
    p=f"{H}/{a}/{n}/res.json"; return json.load(open(p)) if os.path.exists(p) else None
def kinds(d,l,t):
    return Counter({k:v for k,v in d.get(l+"_kinds",{}).get(t,{}).items()})
fails={1:[],2:[],3:[],4:[]}
for n in names:
    b,h=ld("base",n),ld("head",n)
    if h is None or not h.get("ok"): fails[1].append((n,"head not ok")); continue
    # clause 2
    osc=[v for v in h["production_viol"].get("hard",[]) if v[0]=="critical_attach_far" and ("oscillator" in v[2] or "load_cap" in v[2])]
    if any("AE1" not in v[2] or n!="nrf52832" for v in osc): fails[2].append((n,osc))
    if osc: print("osc entries",n,osc)
    if b is None or not b.get("ok"):
        if h["production"][0] or h["eyeball"][0]: fails[3].append((n,"no base, head LETHAL"))
        print("nobase",n,"head",h["production"],h["eyeball"],h["erc"],(h["netlist_partition"] or {}).get("ok")); continue
    be,he=set(b["erc"]),set(h["erc"])
    if he-be: fails[1].append((n,"erc",he-be))
    if (b["netlist_partition"] or {}).get("ok") and not (h["netlist_partition"] or {}).get("ok"): fails[1].append((n,"partition"))
    for l in ("production","eyeball"):
        if h[l][0]>b[l][0]: fails[3].append((n,l,"LETHAL",b[l][0],h[l][0]))
        for t in ("lethal","hard","soft","cosmetic"):
            kb,kh=kinds(b,l,t)["inter_net_wire_overlap"],kinds(h,l,t)["inter_net_wire_overlap"]
        ib=sum(b.get(l+"_kinds",{}).get(t,{}).get("inter_net_wire_overlap",0) for t in b.get(l+"_kinds",{}))
        ih=sum(h.get(l+"_kinds",{}).get(t,{}).get("inter_net_wire_overlap",0) for t in h.get(l+"_kinds",{}))
        if ih>ib: fails[3].append((n,l,"inter_net_wire_overlap",ib,ih))
        if ib or ih: print("inwo",n,l,ib,ih)
    if h["eyeball"][1]>b["eyeball"][1]: fails[4].append((n,b["eyeball"][1],h["eyeball"][1]))
print(json.dumps(fails,indent=0))
