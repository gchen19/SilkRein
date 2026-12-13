import json,sys,subprocess
from sx import parse,find,findall
SPEC="/home/user/SilkRoute/experiments/authoring_ab_1792/specs/afe4ch.spec.json"
spec=json.load(open(SPEC))
subprocess.run(["kicad-cli","sch","export","netlist","--format","kicadsexpr","-o","net.net","afe4ch.kicad_sch"],check=True,capture_output=True)
t=parse(open("net.net").read())
nets={}
for n in findall(find(t,"nets"),"net"):
    name=find(n,"name")[1]
    nodes=frozenset((find(x,"ref")[1],find(x,"pin")[1]) for x in findall(n,"node"))
    nets[name.lstrip('/')]=nodes
comps={find(c,"ref")[1]:(find(c,"value")[1],find(c,"footprint")[1] if find(c,"footprint") else None) for c in findall(find(t,"components"),"comp")}
ok=True
for p in spec["parts"]:
    c=comps.get(p["ref"])
    if not c or c[0]!=p["value"] or c[1]!=p["footprint"]: print("PART MISMATCH",p["ref"],c); ok=False
extra=set(comps)-{p["ref"] for p in spec["parts"]}
if extra: print("extra comps",extra); ok=False
specnets={n["name"]:frozenset(tuple(x) for x in n["nodes"]) for n in spec["nets"]}
for nm,nodes in specnets.items():
    if nets.get(nm)!=nodes: print("NET MISMATCH",nm,"spec-only",nodes-nets.get(nm,frozenset()),"sch-only",nets.get(nm,frozenset())-nodes); ok=False
for nm in set(nets)-set(specnets):
    print("extra net",nm,sorted(nets[nm]))
print("OK" if ok else "FAIL", len(nets), "nets")
