import time,json,sys
from lib import *
s=load(); t=time.time()
r=authoring.build_project(s,D+'/tb',project_name='daq_node',auto_split=False,schematic=False,place_board=True,generate_pours=True)
print('elapsed',time.time()-t); json.dump(r,open(D+'/build_board.json','w'),indent=1,default=str)
print(json.dumps({k:r.get(k) for k in ('ok','warnings')},indent=1,default=str)[:5000])
