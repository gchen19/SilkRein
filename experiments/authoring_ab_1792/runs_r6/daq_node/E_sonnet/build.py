import sys,time,json
from lib import *
mode=sys.argv[1]  # sch | full | board
s=load()
t=time.time()
kw=dict(auto_split=False)
out=D+'/'+('trial' if mode!='full' else '.')
if mode=='board': kw['schematic']=False
if mode=='full':
    kw.update(place_board=True,generate_pours=True)
r=authoring.build_project(s,out if mode!='full' else D,project_name='daq_node',**kw)
print('elapsed',time.time()-t)
json.dump(r,open(D+f'/build_{mode}.json','w'),indent=1,default=str)
print(json.dumps({k:r.get(k) for k in ('ok','warnings','engine')},indent=1,default=str)[:6000])
