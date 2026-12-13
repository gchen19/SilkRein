"""Write rp2040_min.spec.json: original parts/nets + my board size + my draw (schematic layout)."""
import json, copy, sys
base = json.load(open('scratch/orig.spec.json'))
spec = copy.deepcopy(base)
spec['board']['size_mm'] = [60, 40]

D = []
P = lambda ref, rel, side, gap=None, **kw: D.append({"place": ref, "relative_to": rel, "side": side, **({"gap_mm": gap} if gap is not None else {}), **kw})

# ---- MCU core: U1 is the root; everything else hangs off it ----
# right: GPIO0-15 header wired straight across (pin rows coincide)
P("J3", "U1", "right", 25.4, align="pin:U1.2=J3.1")
P("J4", "J3", "below", 20.32, align="pin:J3.1=J4.1")
for k in range(1, 15):
    D.append({"anchor": f"J4.{k}", "chain": [{"gap_mm": 2.54}, {"label": True}]})
D.append({"anchor": "U1.37", "chain": [{"series": "R9", "gap_mm": 10.16}, {"series": "D1", "gap_mm": 2.54}]})

# left: QSPI flash, rows aligned with U1's QSPI pins
P("U2", "U1", "left", 58.42, align="pin:U1.56=U2.1", mirror="y")
P("C17", "U2", "left", 5.08)
D.append({"anchor": "U1.56", "chain": [{"gap_mm": 35.56}, {"shunt_up": "R7"}, {"gap_mm": 5.08},
                                       {"shunt_up": "R6"}, {"gap_mm": 17.78}, {"to": "U2.1"}]})
P("SW1", "R6", "left", 2.54, align="pin:R6.2=SW1.1", mirror="y", override=True)
for a, b in [("52", "6"), ("53", "5"), ("55", "2"), ("54", "3"), ("51", "7")]:
    D.append({"anchor": f"U1.{a}", "chain": [{"to": f"U2.{b}"}]})

# left upper: RUN pull-up + reset button, USB data labels
D.append({"anchor": "U1.26", "chain": [{"gap_mm": 2.54}, {"label": True}]})

D.append({"anchor": "U1.46", "chain": [{"series": "R5", "gap_mm": 7.62}, {"gap_mm": 2.54}, {"label": True}]})
D.append({"anchor": "U1.47", "chain": [{"series": "R4", "gap_mm": 7.62}, {"gap_mm": 2.54}, {"label": True}]})
# left lower: crystal (vertical, pin1 on the XIN row), SWD header
P("Y1", "U1", "left", 12.7, align="pin:U1.20=Y1.1", rotation=270)
D.append({"anchor": "U1.21", "chain": [{"series": "R1", "gap_mm": 2.54}, {"gap_mm": 7.62},
                                       {"branch": [[{"to": "Y1.3"}], [{"gap_mm": 5.08}, {"shunt_down": "C2"}]]}]})
D.append({"anchor": "U1.20", "chain": [{"gap_mm": 27.94}, {"shunt_down": "C1"}]})
P("J2", "U1", "left", 10.16, align="pin:U1.24=J2.1", mirror="y")
P("SW2", "J2", "below", 7.62)
D.append({"anchor": "SW2.1", "chain": [{"gap_mm": 5.08}, {"shunt_up": "R8"}, {"gap_mm": 5.08}, {"label": True}]})

# above U1: decoupling bank, 3V3 caps then 1V1 caps
P("C10", "U1", "above", 12.7)
prev = "C10"
for c in ["C5", "C6", "C7", "C8", "C9", "C14", "C15", "C16"]:
    P(c, prev, "left", 3.81); prev = c
P("C13", "C10", "right", 10.16); P("C11", "C13", "right", 3.81); P("C12", "C11", "right", 3.81)

# USB block: connector above the flash, CC pull-downs, ESD, series R's off the ESD
P("J1", "C16", "above", 20.32)
D.append({"anchor": "J1.B5", "chain": [{"series": "R3", "gap_mm": 2.54}]})
D.append({"anchor": "J1.A5", "chain": [{"series": "R2", "gap_mm": 12.7}]})
P("U4", "J1", "right", 33.02)
for a in ("U4.1", "U4.3", "U4.4", "U4.6"):
    D.append({"anchor": a, "chain": [{"gap_mm": 2.54}, {"label": True}]})

# power: LDO right of the decap bank, its caps + power LED
P("U3", "U4", "right", 40.64)
D.append({"anchor": "U3.3", "chain": [{"gap_mm": 5.08}, {"shunt_down": "C3"}, {"gap_mm": 5.08}, {"label": True}]})
D.append({"anchor": "U3.2", "chain": [{"gap_mm": 5.08}, {"shunt_down": "C4"}, {"gap_mm": 7.62},
                                      {"series": "R10"}, {"series": "D2"}]})

for e in D:
    if "chain" in e: e["override"] = True
spec['draw'] = D
json.dump(spec, open(sys.argv[1] if len(sys.argv) > 1 else 'rp2040_min.spec.json', 'w'), indent=1)
refs = {p['ref'] for p in spec['parts']}
posed = set()
for e in D:
    if 'place' in e: posed.add(e['place'])
    def walk(ch):
        for s in ch:
            for k in ('series', 'shunt_down', 'shunt_up'):
                if k in s: posed.add(s[k])
            if 'branch' in s:
                for b in s['branch']: walk(b)
    if 'chain' in e: walk(e['chain'])
print('unposed:', sorted(refs - posed - {'U1'}))
