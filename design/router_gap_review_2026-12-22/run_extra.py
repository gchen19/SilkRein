import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib import *; from boards import *; import run_sweep as M, gp as G, oat
if __name__=='__main__':
    J=[dict(board=b,engine='krt',tag=t,opts=dict(krt_env=e)) for b in M.OB[:6] for t,e in G.ARMS.items()]
    ml=['ml:icehat_icehat','ml:TinyTracker_ub-minimal','ml:f4fc_f4fc','ml:1Bitsy_1bitsy','ml:pocketbone-kicad_pocketbone-kicad']
    J+=[dict(board=b,engine='fr',tag='confirm_pour',fr_kw=dict(confirm_pour_traces=True)) for b in M.OB[3:6]+ml[:3]]
    for b in ml: J+=M.base(b)
    X=[dict(board='x:rp2040_min',engine='krt',tag=t,opts=dict(krt_env=e)) for t,e in G.ARMS.items() if t in('gp_order','gp_layer_esc')]
    keep={'krt':'grid0.1 ripup3 viacost20 viacost300 heur3.5 R:eps1 R:eps2 R:via_min'.split(),'trouting':'via4 via40 pres3 hmul2 near10 R:eps1 R:eps2 R:via_min R:width_min R:clr+20%'.split(),'fr':'via10 via250 R:eps1 R:eps2 R:via_min'.split(),'gridless':'via1 iter3x R:eps1 R:eps2 R:via_min'.split()}
    X+=[j for j in oat.jobs(['x:rp2040_min']) if j['tag'] in keep[j['engine']]]
    run(J+X,ST/'base.jsonl',4)
