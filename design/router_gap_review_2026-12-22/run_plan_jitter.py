import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib import *; import oat, gp as G
if __name__=='__main__':
    J=[dict(board=b,engine='trouting',tag='base900',timeout=900,opts=dict(jobs=1,tries=1)) for b in ('x:bga100','x:ufbga81','x:daq_node')]
    for b in ('x:rp2040_min','ml:icehat_icehat','x:bga100'):
        for n in ('','R:eps1','R:eps2','R:eps3'):
            r=dict(rules=oat.RULES[n[2:]]) if n else {}
            J.append(dict(board=b,engine='krt',tag='q_base'+n,timeout=400,**r))
            J.append(dict(board=b,engine='krt',tag='q_plan'+n,timeout=400,opts=dict(krt_env=G.ARMS['gp_order']),**r))
    run(J,ST/'hold.jsonl',4)
