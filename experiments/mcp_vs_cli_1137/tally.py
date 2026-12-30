"""Unseal the blind ballots. usage: tally.py BALLOTS.json KEY.json OUT.json"""
import collections
import json
import sys
from pathlib import Path

r, key = (json.loads(Path(p).read_text()) for p in sys.argv[1:3])
r = r.get("result", r) if isinstance(r, dict) else r
r = json.loads(r) if isinstance(r, str) else r
votes, rows, pos = collections.defaultdict(dict), [], collections.Counter()
for b in r:
    for p in b["pairs"] or []:
        k = key[f"{b['judge']}/batch{b['batch']}/pair{p['pair']}"]
        side = "TIE" if p["prefer"] == "TIE" else k[p["prefer"]]
        if k["arm"] == "control":
            side = p["prefer"]
        else:
            pos[b["model"], p["prefer"]] += 1
        votes[k["kind"], k["arm"], k["brief"]][b["model"]] = (side, p["strength"], p["reason"])
        rows.append({**{x: k[x] for x in ("kind", "arm", "brief")}, "judge": b["model"], "vote": side, "strength": p["strength"], "reason": p["reason"],
                     "defects": [{**d, "side": k[d["side"]] if k["arm"] != "control" else d["side"]} for d in p["defects"]]})
print("controls:", {k[2] + "/" + k[0]: {m: v[0] for m, v in x.items()} for k, x in votes.items() if k[1] == "control"}); print("position:", dict(pos))
for kind, arm in (("pcb", "cascade"), ("pcb", "floorplan"), ("pcb", "mcp"), ("sch", "replay"), ("sch", "mcp")):
    c = collections.Counter()
    for (k, a, b), x in sorted(votes.items()):
        if (k, a) != (kind, arm): continue
        s = {v[0] for v in x.values()}; v = s.pop() if len(s) == 1 and len(x) == 2 else "TIE"; c[v] += 1
        print(f"  {kind} {arm:10}{b:14} -> {v:10}", {m: f"{z[0]} ({z[1]})" for m, z in x.items()})
    print(f"{kind} {arm} against cli: {arm} {c[arm]}, tie {c['TIE']}, cli {c['cli']}")
Path(sys.argv[3]).write_text(json.dumps(rows, indent=1))
