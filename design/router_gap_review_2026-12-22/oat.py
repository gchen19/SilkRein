import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from boards import *
# geometry ("rule") arms: applied to the staged .kicad_pro, graded under the ORIGINAL rules
RULES={'eps1':dict(dclr=0.001),'eps2':dict(dclr=0.002),'eps3':dict(dclr=0.003),
 'clr+20%':dict(kclr=1.2),'width_min':dict(width='min'),'width+30%':dict(kwid=1.3),'via_min':dict(via='min')}
KRT={'grid0.1':['--grid-step','0.1'],'grid0.025':['--grid-step','0.025'],
 'ripup3':['--max-ripup','3'],'ripup1':['--max-ripup','1'],
 'viacost20':['--via-cost','20'],'viacost50':['--via-cost','50'],'viacost300':['--via-cost','300'],
 'heur1.2':['--heuristic-weight','1.2'],'heur3.5':['--heuristic-weight','3.5'],
 'turn0':['--turn-cost','0'],'turn5000':['--turn-cost','5000'],
 'dir0':['--direction-preference-cost','0'],'dir2000':['--direction-preference-cost','2000'],
 'viaprox0':['--via-proximity-cost','0'],'viaprox50':['--via-proximity-cost','50'],
 'stubprox0':['--stub-proximity-cost','0'],'stubprox1':['--stub-proximity-cost','1.0'],
 'trackprox.2':['--track-proximity-cost','0.2'],
 'order_inside':['--ordering','inside_out'],'order_bus':['--ordering','bus'],'order_orig':['--ordering','original'],
 'iter20k':['--max-iterations','20000'],'iter1M':['--max-iterations','1000000'],
 'ripavoid1':['--ripped-route-avoidance-cost','1.0'],
 'blocksel_cost':['--ripup-blocker-select','cost'],'blocksel_mincut':['--ripup-blocker-select','mincut'],
 'layeq':'LAYER_EQ'}
FR={'via10':['--router.scoring.via_costs=10'],'via250':['--router.scoring.via_costs=250'],
 'ripup10':['--router.scoring.start_ripup_costs=10'],'ripup1000':['--router.scoring.start_ripup_costs=1000'],
 'undir1':['--router.scoring.default_undesired_direction_trace_cost=1.0'],'undir4':['--router.scoring.default_undesired_direction_trace_cost=4.0'],
 'bend5':['--router.scoring.default_bend_cost=5'],
 'pull50':['--router.trace_pull_tight_accuracy=50'],'pull5000':['--router.trace_pull_tight_accuracy=5000'],
 'neck_off':['--router.neck_width_um=0'],'tol0':['--router.clearance_tolerance_um=0'],
 'opt_off':['--router.optimizer.enabled=false']}
FRO={'fanout_off':dict(opts=dict(fanout=False)),'fo_fallback':dict(opts=dict(fanout_fallback_to_board_vias=True)),
 'passes5':dict(opts=dict(passes=5)),'passes100':dict(opts=dict(passes=100)),'margin0':dict(fr_kw=dict(clearance_margin_um=0.0)),'margin10':dict(fr_kw=dict(clearance_margin_um=10.0))}
TR={'via4':dict(TR_SETUP='4,1000'),'via15':dict(TR_SETUP='15,1000'),'via40':dict(TR_SETUP='40,1000')}
TRO={'pres.1':dict(pres0=.1),'pres3':dict(pres0=3.),'pmult1.2':dict(pres_mult=1.2),'pmult3':dict(pres_mult=3.),'hist.05':dict(hist_add=.05),'hist2':dict(hist_add=2.),
 'near1':dict(near=1.),'near10':dict(near=10.),'neck_off':dict(neck_cost=0.),'neck8':dict(neck_cost=8.),'hmul2':dict(hmul=2.),'turn0':dict(turn_cost=0.),'turn3':dict(turn_cost=3.),
 'fan_neck_off':dict(fanout_neck=False),'fanmm3':dict(fanout_mm=3.),'patience10':dict(patience=10),'neigh0':dict(neighbour=0.),'neigh5':dict(neighbour=5.)}
GL={'via1':'[via]\ncost=1.0\n','via20':'[via]\ncost=20.0\n','order_logic':'order="logic"\n','order_short':'order="short"\n','order_cost':'order="cost"\n',
 'iter3x':'iterations=ITER\n','ridge0':'ridge=0.0\n','center_off':'[centering]\nenabled=false\n','a45':'angle45=1.0\n','terrain1':'terrain=0.5\n','seed2':'seed=2\n','seed3':'seed=3\n','center_gap1':'center_gap=1.0\n','dynterm':'dynamic_terminals=true\n'}
def jobs(boards,engines=('krt','fr','trouting','gridless')):
    J=[]
    for b in boards:
        if 'krt' in engines:
            J+=[dict(board=b,engine='krt',tag='R:'+t,rules=r) for t,r in RULES.items()]
            for t,f in KRT.items():
                if f=='LAYER_EQ':
                    if b.startswith('ml:'): continue
                    f=['--layers','F.Cu','B.Cu','--layer-costs','1.0','1.0']; t='layB1'
                J.append(dict(board=b,engine='krt',tag=t,flags=f))
        if 'fr' in engines:
            J+=[dict(board=b,engine='fr',tag='R:'+t,rules=r) for t,r in RULES.items()]
            J+=[dict(board=b,engine='fr',tag=t,flags=f) for t,f in FR.items()]+[dict(board=b,engine='fr',tag=t,**k) for t,k in FRO.items()]
        T=dict(jobs=1,tries=1)
        if 'trouting' in engines:
            J+=[dict(board=b,engine='trouting',tag='R:'+t,rules=r,opts=T) for t,r in RULES.items()]
            J+=[dict(board=b,engine='trouting',tag=t,env=e,opts=T) for t,e in TR.items()]
            J+=[dict(board=b,engine='trouting',tag=t,env=dict(TR_OPT=json.dumps(o)),opts=T) for t,o in TRO.items()]
        if 'gridless' in engines:
            J+=[dict(board=b,engine='gridless',tag='R:'+t,rules=r) for t,r in RULES.items()]
            J+=[dict(board=b,engine='gridless',tag=t,toml=c.replace('ITER','200')) for t,c in GL.items()]
    return J
