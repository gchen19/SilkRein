"""Writes rp2040_min.spec.json = original parts/nets + my draw (schematic layout) + board size."""
import json, sys, copy
BASE = "/home/user/SilkRoute/experiments/authoring_ab_1792/specs/rp2040_min.spec.json"
OUT = sys.argv[1] if len(sys.argv) > 1 else "rp2040_min.spec.json"
spec = json.load(open(BASE))
P = lambda **k: dict(k)
draw = []
def place(ref, rel, side, gap=None, align=None, rot=None, mirror=None, override=True):
    e = {"place": ref, "relative_to": rel, "side": side}
    if gap is not None: e["gap_mm"] = gap
    if align: e["align"] = align
    if rot is not None: e["rotation"] = rot
    if mirror: e["mirror"] = mirror
    if override: e["override"] = True
    draw.append(e)
def chain(anchor, steps, **kw):
    e = {"anchor": anchor, "override": True, "chain": steps}; e.update(kw); draw.append(e)

# ---- right side: GPIO headers ----
place("J3", "U1", "right", 15.24, "pin:U1.2=J3.1")
place("J4", "J3", "right", 38.1, "pin:J3.1=J4.1")
gp = [2,3,4,5,6,7,8,9,11,12,13,14,15,16,17,18]
for k, pin in enumerate(gp):
    chain("U1.%d" % pin, [{"to": "J3.%d" % (k + 1)}])
# status LED off GPIO25 (row below J3)
chain("U1.37", [{"series": "R9", "gap_mm": 5.08}, {"series": "D1", "gap_mm": 2.54}])
# ---- left side ----
# flash: mirrored so its QSPI pins face U1's, rows aligned 1:1
place("U2", "U1", "left", 66.04, "pin:U1.53=U2.5", rot=180, mirror="x")
for a_, b_ in [(52, 6), (53, 5), (55, 2), (54, 3), (51, 7)]:
    chain("U1.%d" % a_, [{"to": "U2.%d" % b_}])
chain("U1.46", [{"series": "R5", "gap_mm": 2.54}, {"label": True}])
chain("U1.47", [{"series": "R4", "gap_mm": 12.7}, {"label": True}])
place("C17", "U2", "left", 5.08, "pin:U2.8=C17.1")   # flash local decap
# QSPI_SS pull-up + BOOTSEL resistor stand on the CS wire, button beside
chain("U2.1", [{"gap_mm": 7.62}, {"shunt_up": "R7"}, {"gap_mm": 20.32}, {"shunt_up": "R6"}, {"gap_mm": 5.08}, {"to": "U1.56"}])
place("SW1", "R6", "left", 2.54, "pin:R6.2=SW1.1", rot=180)
# RUN pull-up + button + label to header
chain("U1.26", [{"gap_mm": 5.08}, {"shunt_up": "R8"}, {"gap_mm": 5.08}, {"branch": [[{"series": "SW2", "gap_mm": 5.08}], [{"label": True}]]}])
# crystal: horizontal on the XOUT row, R1 + C2 inline, C1 at Y1's far pin
place("Y1", "U1", "left", 27.94, "pin:U1.21=Y1.3")
chain("U1.21", [{"series": "R1", "gap_mm": 2.54}, {"gap_mm": 2.54}, {"shunt_down": "C2"}, {"gap_mm": 2.54}, {"to": "Y1.3"}])
place("C1", "Y1", "left", 5.08, "pin:Y1.1=C1.1")
# SWD header: below-left, by name
place("J2", "Y1", "below", 12.7, rot=0)
chain("U1.24", [{"gap_mm": 5.08}, {"label": True}])
chain("U1.25", [{"gap_mm": 5.08}, {"label": True}])
# ---- above U1: decoupling rows ----
caps33 = ["C14", "C5", "C6", "C7", "C8", "C9", "C10", "C15", "C16"]
place(caps33[0], "U1", "above", 12.7, "pin:U1.1=%s.1" % caps33[0])
for a, b in zip(caps33, caps33[1:]):
    place(b, a, "left", 2.54, "pin:%s.1=%s.1" % (a, b))
caps11 = ["C13", "C11", "C12"]
place(caps11[0], "U1", "above", 12.7, "pin:U1.45=%s.1" % caps11[0])
for a, b in zip(caps11, caps11[1:]):
    place(b, a, "right", 2.54, "pin:%s.1=%s.1" % (a, b))
# ---- power block (top) ----
place("U3", "U1", "above", 50.8)
chain("U3.3", [{"gap_mm": 5.08}, {"shunt_down": "C3"}, {"gap_mm": 5.08}, {"label": True}])
chain("U3.2", [{"gap_mm": 5.08}, {"branch": [[{"gap_mm": 7.62}, {"series": "R10"}, {"series": "D2", "gap_mm": 2.54}],
                                             [{"shunt_down": "C4"}]]}])
place("J1", "U3", "left", 101.6, "pin:U3.3=J1.A4")
place("U4", "J1", "right", 40.64, "pin:J1.A4=U4.5")
chain("J1.A5", [{"series": "R2", "gap_mm": 12.7}])
chain("J1.B5", [{"series": "R3", "gap_mm": 2.54}])

spec["draw"] = draw
spec["board"]["size_mm"] = [40, 60]
json.dump(spec, open(OUT, "w"), indent=1)
print("draw entries", len(draw))
