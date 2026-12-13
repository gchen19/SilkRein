"""Arm E: build the project from daq_node.spec.json (draw = schematic layout) +
daq_node.constraints.json (every footprint locked) into this directory."""
import json,time,sys
from kicad_mcp.tools import authoring
spec=sys.argv[1] if len(sys.argv)>1 else 'daq_node.spec.json'
out=sys.argv[2] if len(sys.argv)>2 else '.'
s=json.load(open(spec))
t=time.time()
r=authoring.build_project(s,out,'daq_node',preserve_edits=False,
    strict_wire_on_pin=False,
    place_board=True,generate_pours=True,pour_thermal=False,pour_power_planes=True)
print('TIME',time.time()-t)
json.dump(r,open(out+'/build_result.json','w'),indent=1,default=str)
print(r.get('ok'))
