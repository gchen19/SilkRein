import json,sys
from kicad_mcp.tools import authoring
spec=json.load(open(sys.argv[1]))
r=authoring.build_project(spec,'.','rp2040_min',place_board=True,generate_pours=True,pour_thermal=False,auto_split=False,preserve_edits=False)
json.dump(r,open('result.json','w'),indent=1,default=str)
print(r.get('ok'),r.get('warnings'))
