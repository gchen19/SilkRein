import json,sys
r=json.load(open(sys.argv[1]+"/build_result.json"))
print("ok",r.get("ok"),r.get("reason"))
for w in r.get("warnings",[]):
    if not w.startswith(("pin/pad","placement density")): print("WARN",w[:500])
d=r.get("draw") or {}
for e in d.get("entries",[]):
    if e.get("decision")!="posed" or "ORDER" in str(e.get("rationale")): print(e["index"],e.get("decision"),e.get("ref"),e.get("rationale"))
print("posed",sum(e.get("decision")=="posed" for e in d.get("entries",[])),"/",len(d.get("entries",[])))
print("drift",d.get("drift")); print("anomalies",d.get("anomalies"))
for k in ("netlist_partition","lethal_wire_on_pin","lethal_visual_short","lethal_wire_on_body","outline_fit"):
    print(k,json.dumps(r.get(k),default=str)[:700])
