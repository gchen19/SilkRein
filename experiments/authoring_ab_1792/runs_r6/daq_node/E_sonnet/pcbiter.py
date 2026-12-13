import time,json,sys,subprocess,warnings
from lib import *
import board; board.write()
import shutil; shutil.copy(D+'/daq_node.constraints.json',D+'/tb/')
s=load()
r=authoring.build_project(s,D+'/tb',project_name='daq_node',auto_split=False,schematic=False,place_board=True,generate_pours=True)
for w in r['warnings']:
    if 'PLACEMENT' in w or 'OFF' in w: print(w[:900])
rr=authoring.render_pcb(D+'/tb/daq_node.kicad_pcb', D+'/tb/pcb.png') if hasattr(authoring,'render_pcb') else None
print(str(rr)[:300])
