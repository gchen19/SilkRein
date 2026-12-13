import json, sys, os
from kicad_mcp.tools import authoring
D = os.path.dirname(os.path.abspath(__file__))
spec = json.load(open(f"{D}/afe4ch.spec.json"))
spec["draw"] = json.load(open(f"{D}/draw.json"))
if os.path.exists(f"{D}/board.json"):
    spec["board"].update(json.load(open(f"{D}/board.json")))
kw = {}
if os.path.exists(f"{D}/afe4ch.constraints.json"):
    kw = dict(place_board=True, generate_pours=True)
else:
    kw = dict(place_board=False)
r = authoring.build_project(spec, D, "afe4ch", **kw)
json.dump(r, open(f"{D}/build_result.json","w"), indent=1, default=str)
print("ok", r.get("ok"), "engine", r.get("engine"))
for w in r.get("warnings", []): print("W:", w)
d = r.get("draw") or {}
for i,e in enumerate(d.get("entries", [])):
    print(i, e.get("decision"), (e.get("rationale") or "")[:200])
print("netlist_partition", json.dumps(r.get("netlist_partition"), default=str)[:600])
print({k: r[k] for k in r if k in ("error","errors","erc","refused")})
