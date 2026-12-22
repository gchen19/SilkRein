import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib import *; from boards import *; import oat
H=[b for b in D3 if b[3:7] in ('0144','0232','0174','0288','0316','0376','0423','0520','0448')]+['ml:icehat_icehat','ml:TinyTracker_ub-minimal']
K={'fr':['ripup10','R:eps1','R:eps2'],'krt':['heur3.5','R:eps1'],'trouting':['via40','R:eps1'],'gridless':['iter3x','R:eps1']}
if __name__=='__main__':
    print(len(H)); J=[j for j in oat.jobs(H) if j['tag'] in K[j['engine']]]
    J=[j for j in J if not(j['board'][:2]=='ml' and j['engine'] in('krt','gridless'))]
    J.append(dict(board='ml:TLPHnodeV2_TLPHnodeV2',engine='trouting',tag='no_plane_names',opts=dict(jobs=1,tries=1,allow_plane_layer_routing=True)))
    J+=[dict(board='ml:TLPHnodeV2_TLPHnodeV2',engine='trouting',tag='no_plane_names',rep=0,opts=dict(jobs=1,tries=1,allow_plane_layer_routing=True))][:0]
    run(J,ST/'hold.jsonl',4)
