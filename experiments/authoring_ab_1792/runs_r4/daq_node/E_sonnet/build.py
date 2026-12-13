import json,sys,time,subprocess,os
subprocess.check_call([sys.executable,'layout.py']); subprocess.check_call([sys.executable,'mkspec.py'])
from kicad_mcp.tools import authoring
spec=json.load(open('daq_node.work.spec.json'))
board_only = os.environ.get('BOARD_ONLY')=='1'
kw=dict(auto_split=False, place_board=True, generate_pours=True, pour_thermal=False, schematic=not board_only)
if os.environ.get('LOOSE')=='1': kw['strict_wire_on_pin']=False
if os.environ.get('POWER_PLANES')=='1': kw['pour_power_planes']=True
t=time.time()
OUT=os.environ.get('OUT','.'); os.makedirs(OUT,exist_ok=True)
import shutil
if OUT!='.': shutil.copy('daq_node.constraints.json',OUT)
r=authoring.build_project(spec,OUT,'daq_node',preserve_edits=False,**kw)
print('secs',time.time()-t)
json.dump(r,open(os.path.join(OUT,'build_result.json'),'w'),indent=1,default=str)
for k in ('ok','engine','warnings','draw','lever_selection','netlist_partition','lethal_wire_on_pin','lethal_visual_short','lethal_wire_on_body','outline_fit','placement','skipped_parts'):
    print(k, json.dumps(r.get(k),default=str)[:2500])
