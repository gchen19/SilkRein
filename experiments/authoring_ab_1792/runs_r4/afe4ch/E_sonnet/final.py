import json,sys
from kicad_mcp.tools import authoring
spec=json.load(open('spec1.json'))
r=authoring.build_project(spec,'.',"afe4ch",preserve_edits=False,place_board=True,generate_pours=True,pour_thermal=False,auto_split=False,engine="sch_gd")
print(r['ok'],json.dumps(r.get('placement',{}).get('outline_fit'),default=str), r.get('skipped_parts'))
print([w[:200] for w in r['warnings']])
print(json.dumps(r.get('placement',{}).get('board_score',{}).get('summary')))
