import json, sys
from pathlib import Path
from kicad_mcp.authoring.sch.entry import build_sch
spec = json.load(open(sys.argv[1]))
out = Path(sys.argv[2]); out.parent.mkdir(exist_ok=True, parents=True)
res = build_sch(spec, out, preserve_edits=False, engine="sch_gd", sch_gd_levers={"use_plan": True})
print(list(res.keys()))
def walk(o, path=""):
    if isinstance(o, dict):
        if o.get("component") == "user_pose" or "user_pose" in json.dumps(o, default=str)[:200] and "decision" in o:
            print(path, json.dumps(o, default=str)[:600])
        for k, v in o.items(): walk(v, path + "/" + str(k))
    elif isinstance(o, list):
        for i, v in enumerate(o): walk(v, path + f"[{i}]")
walk(res)
json.dump(res, open(str(out) + ".res.json", "w"), default=str, indent=1)
