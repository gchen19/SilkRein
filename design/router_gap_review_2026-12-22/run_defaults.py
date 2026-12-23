import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib import *; from boards import *
ML8=['ml:TLPHnodeV2_TLPHnodeV2','ml:Radar-System_fmcw_radar','ml:arf154_arf154','ml:icehat_icehat','ml:TinyTracker_ub-minimal','ml:1Bitsy_1bitsy','ml:pocketbone-kicad_pocketbone-kicad','ml:f4fc_f4fc']
D=[b for b in D3 if b[3:7] in('0144','0203','0344','0376','0520','0400','0496','0599')]
def coop(b): return dict(board=b,engine='fr',tag='ship_coop',timeout=600,opts=dict(passes=None) if False else {},fr_kw=dict(cooperative=True))
def tr4(b): return dict(board=b,engine='trouting',tag='ship_4setups',timeout=600,opts=dict(jobs=4,tries=4,**(dict(allow_plane_layer_routing=True) if 'TLPH' in b else {})))
if __name__=='__main__':
    if sys.argv[1]=='tr': run([tr4(b) for b in ML8+['x:rp2040_min']+D[-2:]],ST/'ship_tr.jsonl',1)
    else: run([coop(b) for b in ML8+['x:rp2040_min']+D],ST/'ship_fr.jsonl',4)
