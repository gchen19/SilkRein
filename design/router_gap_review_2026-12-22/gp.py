import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib import *; import run_sweep as M
G={'gp_order':{},'gp_soft':dict(SEQ=1,COST=0.05),'gp_layer':dict(SEQ=1,COST=0.05,LAYER='pref',LAYER_MODE='probe',SWAPS=1,ATTRACT=1),
 'gp_layer_esc':dict(SEQ=1,COST=0.05,LAYER='pref',LAYER_MODE='probe',SWAPS=1,ATTRACT=1,ESCAPE=1),'gp_contend':dict(SEQ=1,ORDER='contended')}
def env(d): return {'KICAD_GLOBAL_PLAN':'1',**{'KICAD_GLOBAL_PLAN_'+k:str(v) for k,v in d.items()}}
ARMS={k:env(v) for k,v in G.items()}
ARMS['gp_layer']['KICAD_ATTRACT_POTENTIAL']='65'; ARMS['gp_layer_esc']['KICAD_ATTRACT_POTENTIAL']='65'
ARMS['hist0']={'KICAD_HISTORY_COST':'0'}; ARMS['hist.4']={'KICAD_HISTORY_COST':'0.4','KICAD_HISTORY_CAP':'2'}
if __name__=='__main__':
    J=[dict(board=b,engine='krt',tag=t,opts=dict(krt_env=e)) for b in M.OB+['x:ufbga81'] for t,e in ARMS.items()]
    J+=[dict(board=b,engine='fr',tag='confirm_pour',fr_kw=dict(confirm_pour_traces=True)) for b in M.OB[3:6]+['ml:ourglass_watch-v4','ml:TinyTracker_ub-minimal','ml:f4fc_f4fc']]
    run(J,ST/'base.jsonl',4)
