"""E_fable: write afe4ch.spec.json = the given circuit + MY schematic layout (draw) + board size.
Parts/nets are copied verbatim from the coordinator's spec; U1 is expanded to the per-unit form."""
import json, sys, copy
SRC = "/home/user/SilkRoute/experiments/authoring_ab_1792/specs/afe4ch.spec.json"
spec = json.load(open(SRC))
opts = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
CAPTIONS = opts.get("captions", False)
UNIT_GAP = opts.get("unit_gap", 35.56)

# --- per-unit form for the quad op-amp (units 1-4 gates, 5 = supply) ---
parts = []
for p in spec["parts"]:
    if p["ref"] == "U1":
        for u in (1, 2, 3, 4, 5):
            q = dict(p); q["unit"] = u; parts.append(q)
    else:
        parts.append(p)
spec["parts"] = parts
spec["board"] = dict(spec["board"], size_mm=opts.get("size_mm", [50, 38]))

# channel table: (unit, +in, -in, out, Rin, Cin, D, Rfb, Rg, Raa, Caa)
CH = [(1, "3", "2", "1", "R1", "C1", "D2", "R2", "R3", "R4", "C2"),
      (2, "5", "6", "7", "R5", "C3", "D3", "R6", "R7", "R8", "C4"),
      (3, "10", "9", "8", "R9", "C5", "D4", "R10", "R11", "R12", "C6"),
      (4, "12", "13", "14", "R13", "C7", "D5", "R14", "R15", "R16", "C8")]
draw = []
def ch(entry):
    if CAPTIONS: entry["captions"] = True
    entry["override"] = True
    return entry
for k, (u, pp, pm, po, rin, cin, d, rfb, rg, raa, caa) in enumerate(CH):
    body = f"U1#u{u}"
    if k:
        draw.append({"place": body, "relative_to": f"U1#u{CH[k-1][0]}", "side": "below", "gap_mm": UNIT_GAP})
    # feedback resistor below the gate, horizontal; clamp above the gate, COM over the + pin column
    draw.append({"place": rfb, "relative_to": body, "side": "below", "gap_mm": opts.get("rfb_gap", 12.7), "rotation": 270})
    draw.append({"place": d, "relative_to": body, "side": "above", "gap_mm": 7.62, "align": f"pin:U1.{pp}={d}.3", "rotation": 0})
    # + input: node 7.62 left of the pin; C to GND down, clamp COM up (jogged), series Rin out to a label
    draw.append(ch({"anchor": f"U1.{pp}", "chain": [
        {"gap_mm": 7.62},
        {"branch": [[{"shunt_down": cin}],
                    [{"to": f"{d}.3", "corner": "hv", "jog_mm": -5.08}],
                    [{"series": rin, "gap_mm": 6.35}, {"label": True}]]}]}))
    # - input: Rg down to GND, feedback wire down-and-right to Rfb.2
    draw.append(ch({"anchor": f"U1.{pm}", "chain": [
        {"gap_mm": 2.54},
        {"branch": [[{"shunt_down": rg}],
                    [{"gap_mm": 2.54}, {"to": f"{rfb}.2"}]]}]}))
    # output: feedback wire down-and-left to Rfb.1; anti-alias RC out to the ADC label
    draw.append(ch({"anchor": f"U1.{po}", "chain": [
        {"gap_mm": 2.54},
        {"branch": [[{"to": f"{rfb}.1"}],
                    [{"series": raa, "gap_mm": 5.08}, {"shunt_down": caa}, {"label": True}]]}]}))

# analog input header, left of the channel stack, pins facing the channels
draw.append({"place": "J1", "relative_to": "U1#u2", "side": "left", "gap_mm": 50.8, "mirror": "y"})
# ADC right of the stack, centred on channel 2; I2C lines with pull-ups, to labels
draw.append({"place": "U2", "relative_to": "U1#u2", "side": "right", "gap_mm": 38.1, "align": "pin:U1.7=U2.5"})
draw.append(ch({"anchor": "U2.2", "chain": [{"gap_mm": 2.54}, {"shunt_up": "R20"}, {"label": True}]}))
draw.append(ch({"anchor": "U2.10", "chain": [{"gap_mm": 22.86}, {"shunt_up": "R19"}, {"label": True}]}))
draw.append(ch({"anchor": "U2.9", "chain": [{"gap_mm": 38.1}, {"shunt_up": "R18"}, {"label": True}]}))
draw.append({"place": "J2", "relative_to": "U2", "side": "right", "gap_mm": 50.8})
# power row under the channel stack: op-amp supply unit + decaps, LDO with in/out caps, power LED
draw.append({"place": "U3", "relative_to": "U1#u4", "side": "below", "gap_mm": 25.4})
draw.append(ch({"anchor": "U3.3", "chain": [{"gap_mm": 5.08}, {"shunt_down": "C11"}, {"label": True}]}))
draw.append(ch({"anchor": "U3.2", "chain": [{"gap_mm": 5.08}, {"shunt_down": "C12"}, {"label": True}]}))
draw.append({"place": "R17", "relative_to": "U3", "side": "right", "gap_mm": 25.4, "rotation": 90})
draw.append(ch({"anchor": "R17.2", "chain": [{"gap_mm": 5.08}, {"series": "D1"}, {"label": True}]}))
draw.append({"place": "U1#u5", "relative_to": "U3", "side": "left", "gap_mm": 50.8})
draw.append({"place": "C9", "relative_to": "U1#u5", "side": "right", "gap_mm": 7.62})
draw.append({"place": "C10", "relative_to": "C9", "side": "right", "gap_mm": 7.62})
for e in draw:
    if "place" in e: e["override"] = True
spec["draw"] = draw
json.dump(spec, open(sys.argv[1], "w"), indent=1)
print("wrote", sys.argv[1], "draw entries:", len(draw))
