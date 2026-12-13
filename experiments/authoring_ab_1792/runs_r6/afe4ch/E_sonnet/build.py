import json,sys
from kicad_mcp.tools import authoring as a
s=json.load(open('spec.json'))
r=a.build_project(s,'.','afe4ch',place_board=True,generate_pours=True,auto_split=False,preserve_edits=False,single_sheet_global_labels="one")
json.dump(r,open('build_result.json','w'),default=str,indent=1)
print(r.get('ok'));print(json.dumps(r.get('draw',{}).get('entries'),default=str)[:6000]);print(r.get('warnings'))
a.render_schematic('afe4ch.kicad_sch','sch.png')
