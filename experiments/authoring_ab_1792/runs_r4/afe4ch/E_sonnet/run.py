import json,sys,subprocess
from kicad_mcp.tools import authoring
spec=json.load(open(sys.argv[1]))
out=sys.argv[2]
r=authoring.build_project(spec,out,"afe4ch",preserve_edits=False,place_board=True,generate_pours=True,pour_thermal=False,auto_split=False,engine="sch_gd")
import pprint
for k in ("ok","warnings","draw","netlist_partition","engine","lever_selection","placement","skipped_parts","error","reason"):
    if k in r: print(k, json.dumps(r[k],indent=1,default=str)[:6000])
