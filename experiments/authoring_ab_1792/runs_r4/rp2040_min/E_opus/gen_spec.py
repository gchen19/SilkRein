"""Arm E: generate the spec's `draw` (schematic layout) + board size. Layout decisions are hand-authored here.
usage: gen_spec.py <out.json> [variant]"""
import json, sys
SRC='/home/user/SilkRoute/experiments/authoring_ab_1792/specs/rp2040_min.spec.json'
OUT=sys.argv[1]; VAR=sys.argv[2] if len(sys.argv)>2 else 'B'
spec=json.load(open(SRC))
pin_of={}
for n in spec['nets']:
    for r,p in n['nodes']: pin_of[(r,p)]=n['name']
def u1pin(net): return [p for (r,p),nn in pin_of.items() if r=='U1' and nn==net][0]
for p in spec['parts']: p['subsystem']='RP2040 minimal board'

draw=[]
P=lambda **k: draw.append(k)
def C(anchor, chain, **k):
    k.setdefault('override',True); k.setdefault('captions',True)
    draw.append(dict(anchor=anchor, chain=chain, **k))
# ---- parts placed around U1 (the root) ----
P(place='U2', relative_to='U1', side='left', gap_mm=68.58, align='pin:U1.56=U2.1', mirror='y', override=True)
P(place='J3', relative_to='U1', side='right', gap_mm=30.48, align='pin:U1.2=J3.1')
P(place='J4', relative_to='J3', side='right', gap_mm=27.94, align='pin:J3.1=J4.1')
P(place='J2', relative_to='J4', side='below', gap_mm=20.32)
# decoupling bank above U1: 3V3 caps run left from VREG_VIN, 1V1 caps run right from DVDD
P(place='C14', relative_to='U1', side='above', gap_mm=12.7, align='pin:U1.44=C14.1')
prev='C14'
for c in ['C5','C6','C7','C8','C9','C10','C15','C16','C17']:
    P(place=c, relative_to=prev, side='left', gap_mm=5.08); prev=c
P(place='C11', relative_to='U1', side='above', gap_mm=12.7, align='pin:U1.23=C11.1')
P(place='C12', relative_to='C11', side='right', gap_mm=5.08)
P(place='C13', relative_to='C12', side='right', gap_mm=5.08)
# power / USB block, top-left, above the decoupling bank
P(place='J1', relative_to='C17', side='above', gap_mm=22.86)
P(place='U4', relative_to='J1', side='right', gap_mm=43.18, align='pin:J1.A6=U4.1', override=True)
P(place='U3', relative_to='J1', side='right', gap_mm=111.76, align='pin:J1.A4=U3.3')
C('J1.B5', [{'series':'R3','gap_mm':5.08}])
C('J1.A5', [{'series':'R2','gap_mm':17.78}])
# ESD -> 27R series -> USB_DP / USB_DM names (the MCU pins carry the same names)
C('U4.6', [{'series':'R4','gap_mm':38.1},{'gap_mm':2.54},{'label':True}])
C('U4.4', [{'series':'R5','gap_mm':50.8},{'gap_mm':2.54},{'label':True}])
C('U3.3', [{'gap_mm':7.62},{'shunt_down':'C3'},{'gap_mm':7.62},{'label':True}])
C('U3.2', [{'gap_mm':10.16},{'shunt_down':'C4'},{'series':'R10','gap_mm':10.16},{'series':'D2'}])
# U1 left side
C('U1.26', [{'gap_mm':7.62},{'shunt_up':'R8'},{'gap_mm':12.7},{'shunt_down':'SW2'},{'gap_mm':7.62},{'label':True}])
C('U1.46', [{'gap_mm':2.54},{'label':True}])
C('U1.47', [{'gap_mm':2.54},{'label':True}])
C('U1.56', [{'gap_mm':30.48},{'shunt_up':'R7'},{'gap_mm':10.16},{'shunt_up':'R6'},{'to':'U2.1'}])
P(place='SW1', relative_to='R6', side='left', gap_mm=2.54, align='pin:R6.2=SW1.1', mirror='y', override=True)
for up,fp in (('52','6'),('53','5'),('55','2'),('54','3'),('51','7')):
    C('U1.'+up, [{'gap_mm':5.08},{'to':'U2.'+fp}])
# crystal: XOUT -> R1 -> (C2) -> Y1 -> (C1) -> back up and right into XIN
P(place='Y1', relative_to='U1', side='left', gap_mm=40.64, align='pin:U1.21=Y1.3', override=True)
C('U1.21', [{'series':'R1','gap_mm':2.54},{'gap_mm':10.16},{'shunt_down':'C2'},{'to':'Y1.3'}])
C('Y1.1',  [{'gap_mm':5.08},{'shunt_down':'C1'},{'gap_mm':5.08},{'to':'U1.20','corner':'vh'}])
C('U1.24', [{'gap_mm':2.54},{'label':True}])
C('U1.25', [{'gap_mm':2.54},{'label':True}])
# U1 right side
C('U1.37', [{'series':'R9','gap_mm':20.32},{'series':'D1'}])
for i in range(16):
    C('U1.'+u1pin(f'GPIO{i}'), [{'gap_mm':5.08},{'to':f'J3.{i+1}'}])
if VAR in ('B','C'):   # left-facing connector pins: name them off a short stub instead of the automatic per-pin label
    for (r,p),net in sorted(pin_of.items()):
        if (r in (('J2',) if VAR=='C' else ('J4','J2')) and net not in ('GND','+3V3','VBUS')) or (r=='U4' and p in ('1','3')):
            C(f'{r}.{p}', [{'gap_mm':2.54},{'label':True}])
if VAR=='C':   # header power pins: name +3V3 / VBUS off a longer stub so the GND glyphs between them have room
    G19=float(sys.argv[3]) if len(sys.argv)>3 else 7.62
    for rp,g in (('J4.17',15.24),):   # J3.19 left to the generic pass (every stub length tried put a GND glyph on the VBUS name)   # NOT +3V3: a label on a power-glyph rail renames it /+3V3 (28 parity conflicts)
        C(rp, [{'gap_mm':g},{'label':True}])
spec['draw']=draw
spec['board']['size_mm']=[62,36]
json.dump(spec, open(OUT,'w'), indent=1)
print(len(draw),'draw entries')
