import json, copy
base = json.load(open('/home/user/SilkRoute/experiments/authoring_ab_1792/specs/daq_node.spec.json'))
SHEET = {}
for r in "J1 U4 R2 R3 J5 U5 D3 L1 C20 C21 C22 C23 C24 C25 R20 R21 R22 U3 C3 C4 D2 R10".split(): SHEET[r]='power'
for r in "U1 U2 Y1 J2 J3 J4 SW1 SW2 D1 R1 R4 R5 R6 R7 R8 R9 C1 C2 C5 C6 C7 C8 C9 C10 C11 C12 C13 C14 C15 C16 C17".split(): SHEET[r]='mcu'
base['board'].update({'size_mm':[110,95]})
def P(ref, rel, side, gap=None, **kw):
    d={"place":ref,"relative_to":rel,"side":side}
    if gap is not None: d["gap_mm"]=gap
    d.update(kw); return d
draw=[]
exec(open('draw_def.py').read())
base['draw']=draw
json.dump(base, open('daq_node.spec.json','w'), indent=1)
