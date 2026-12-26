import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib import *; from boards import *; import oat
KEEP={'krt':'grid0.1 ripup3 viacost20 viacost50 viacost300 heur1.2 heur3.5 turn0 dir0 dir2000 viaprox0 stubprox1 trackprox.2 order_inside order_orig iter20k iter1M blocksel_cost layB1'.split(),
'fr':'via10 via250 ripup10 ripup1000 undir1 bend5 neck_off tol0 fanout_off passes100 margin0'.split(),
'trouting':'via4 via15 via40 pres.1 pres3 pmult1.2 hist2 near1 near10 neck_off hmul2 turn0 turn3 fan_neck_off'.split(),
'gridless':'via1 via20 order_logic order_short order_cost iter3x center_off a45 terrain1 seed2 seed3 center_gap1 dynterm'.split()}
OB=['d3:0203_MOD-MPU9150_mod-mpu9150']+[b for b in D3 if b[3:7] in('0344','0400')]+['ml:TLPHnodeV2_TLPHnodeV2','ml:Radar-System_fmcw_radar','ml:arf154_arf154','x:rp2040_min','x:bga100']
def base(b): return [dict(board=b,engine=e,tag='base',timeout=240,opts=dict(jobs=1,tries=1) if e=='trouting' else {}) for e in ('krt','trouting','gridless','fr')]
if __name__=='__main__':
    J=[]
    for b in ['x:rp2040_min','x:bga100','x:daq_node','x:ufbga81']: J+=base(b)
    O=[j for b in OB for j in oat.jobs([b]) if j['tag'].startswith('R:') or j['tag'] in KEEP[j['engine']]]
    O=[j for j in O if not(j['engine']=='trouting' and 'TLPH' in j['board'])]
    XK=dict(krt='grid0.1 ripup3 viacost20 viacost300 heur1.2 heur3.5 order_inside R:eps1 R:eps2 R:via_min R:width_min R:clr+20%'.split(),fr='via10 via250 ripup1000 fanout_off neck_off R:eps1 R:eps2 R:via_min R:width_min'.split())
    O=[j for j in O if not j['board'].startswith('x:') or j['engine'] not in XK or j['tag'] in XK[j['engine']]]
    import random; random.Random(1).shuffle(O); O.sort(key=lambda j:j['board'].startswith('x:'))
    J+=O
    for b in sorted(ML,key=lambda b:board_src(b).stat().st_size): J+=base(b)
    J+=base('x:solar_charger')
    run(J,ST/'base.jsonl',4)
