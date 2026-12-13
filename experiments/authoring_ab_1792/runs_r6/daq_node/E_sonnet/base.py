from lib import *
s=load()
sh={r:k for k,v in SHEETS.items() for r in v}

s['board']['size_mm']=[84,78]
import json
json.dump(s,open('/tmp/base.json','w'))
r=authoring.build_project(s,D+'/base',project_name='daq_node',auto_split=False,place_board=False)
print({k:(v if k in('ok','warnings','engine') else '..') for k,v in r.items()})
print(r.get('warnings'))
