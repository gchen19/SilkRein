import json
s=json.load(open('daq_node.spec.json'))
try:
    from draw import DRAW
except Exception: DRAW=[]
s['draw']=DRAW
import layout
s['board'].update(layout.BOARD)
json.dump(s,open('daq_node.work.spec.json','w'),indent=1)
