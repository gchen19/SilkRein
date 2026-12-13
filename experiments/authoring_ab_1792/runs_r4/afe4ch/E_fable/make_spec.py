"""Arm E — the agent's schematic layout, expressed through the spec's ``draw`` entries.
Regenerates afe4ch.spec.json from the pristine copy (parts/nets untouched) + my draw list."""
import json, sys, os
E = os.environ.get
FB_GAP = float(E("FB_GAP", "1.27")); FB_JOG = float(E("FB_JOG", "-2.54")); OUT_GAP = float(E("OUT_GAP", "2.54")); REV = E("CH_REV") == "1"; C7_DROP = E("C7_DROP"); CH4_FB_FIRST = E("CH4_FB_FIRST") == "1"
SPEC_OUT = E("SPEC_OUT", "afe4ch.spec.json")
SRC = "/home/user/SilkRoute/experiments/authoring_ab_1792/specs/afe4ch.spec.json"
spec = json.load(open(SRC))

CAP = True  # co-place Reference/Value captions on posed parts

# channel table: unit pins + parts
CH = [
    # out, minus, plus, R_in, C_f, D, R_fb, R_g, R_out, C_aa, adc pin, jog for the `to` leg
    dict(out="1",  minus="2",  plus="3",  rin="R1",  cf="C1", d="D2", rfb="R2",  rg="R3",  rout="R4",  caa="C2", adc="U2.4", jog=5.08),
    dict(out="7",  minus="6",  plus="5",  rin="R5",  cf="C3", d="D3", rfb="R6",  rg="R7",  rout="R8",  caa="C4", adc="U2.5", jog=0.0),
    dict(out="8",  minus="9",  plus="10", rin="R9",  cf="C5", d="D4", rfb="R10", rg="R11", rout="R12", caa="C6", adc="U2.6", jog=5.08),
    dict(out="14", minus="13", plus="12", rin="R13", cf="C7", d="D5", rfb="R14", rg="R15", rout="R16", caa="C8", adc="U2.7", jog=7.62),
]
ROW_GAP = 27.94   # ink-box gap between stacked op-amp units => 38.1 mm row pitch

draw = []
# --- the skeleton: parts ---------------------------------------------------
draw.append({"place": "J1", "relative_to": "sheet", "side": "left", "rotation": 0})
draw.append({"place": "U1#u1", "relative_to": "J1", "side": "right", "gap_mm": 45.72,
             "align": "pin:J1.1=U1.3", "rotation": 0, "override": True})
for k in (2, 3, 4):
    draw.append({"place": f"U1#u{k}", "relative_to": f"U1#u{k-1}", "side": "below",
                 "gap_mm": ROW_GAP, "rotation": 0, "override": True})
# clamp diodes above each + input: COM (pin 3) straight above the chain node
for k, ch in enumerate(CH, start=1):
    draw.append({"place": ch["d"], "relative_to": f"U1#u{k}", "side": "above", "gap_mm": 5.08,
                 "align": f"pin:U1.{ch['plus']}={ch['d']}.1", "rotation": 0, "mirror": "y"})
# ADC: right of channel 2, its AIN1 on channel 2's output row
draw.append({"place": "U2", "relative_to": "U1#u2", "side": "right", "gap_mm": 38.1,
             "align": "pin:U1.7=U2.5", "rotation": 0})
draw.append({"place": "C10", "relative_to": "U2", "side": "above", "gap_mm": 2.54,
             "align": "pin:U2.4=C10.2", "rotation": 0})
# power block along the top, above channel 1
draw.append({"place": "U3", "relative_to": "U2", "side": "above", "gap_mm": 20.32, "rotation": 0})
draw.append({"place": "D1", "relative_to": "U3", "side": "right", "gap_mm": 25.4, "rotation": 90})
draw.append({"place": "R17", "relative_to": "D1", "side": "above", "gap_mm": 2.54,
             "align": "pin:D1.2=R17.2", "rotation": 0})
draw.append({"place": "J2", "relative_to": "D1", "side": "right", "gap_mm": 17.78, "rotation": 0})
draw.append({"place": "U1#u5", "relative_to": "J2", "side": "right", "gap_mm": 12.7, "rotation": 0})
draw.append({"place": "C9", "relative_to": "U1#u5", "side": "right", "gap_mm": 5.08, "rotation": 0})

# --- the wiring poses ------------------------------------------------------
for k, ch in (list(enumerate(CH, start=1))[::-1] if REV else list(enumerate(CH, start=1))):
    # input: + pin <- node (C_f down, clamp COM up, R_in onward to a label)
    _ent = []
    _ent.append({"anchor": f"U1.{ch['plus']}", "override": True, "captions": CAP,
                 "chain": [{"gap_mm": 7.62},
                           {"branch": [[{"series": ch["rin"], "gap_mm": 2.54}, {"label": True}],
                                       [({"shunt_down": ch["cf"], "drop_mm": float(C7_DROP)} if (C7_DROP and ch["cf"] == "C7") else {"shunt_down": ch["cf"]})],
                                       [{"to": f"{ch['d']}.3", "corner": "vh"}]]}]})
    # output: node (R_fb hangs down into the feedback loop) -> R_out -> C_aa -> ADC pin
    to_step = {"to": ch["adc"], "corner": "vh"}
    if ch["jog"]:
        to_step["jog_mm"] = ch["jog"]
    _ent.append({"anchor": f"U1.{ch['out']}", "override": True, "captions": CAP,
                 "chain": [{"gap_mm": OUT_GAP},
                           {"branch": [[{"series": ch["rout"], "gap_mm": 5.08},
                                        {"shunt_down": ch["caa"]}, to_step],
                                       [{"shunt_down": ch["rfb"], "drop_mm": 13.97}]]}]})
    # feedback: - pin <- node (R_g down to GND) and the loop under the amp to R_fb's far pad
    _ent.append({"anchor": f"U1.{ch['minus']}", "override": True, "captions": CAP,
                 "chain": [{"gap_mm": FB_GAP},
                           {"branch": [[{"shunt_down": ch["rg"]}],
                                       [{"to": f"{ch['rfb']}.2", "corner": "vh", "jog_mm": FB_JOG}]]}]})
    if CH4_FB_FIRST and k == 4:
        _ent = [_ent[2], _ent[0], _ent[1]]
    draw.extend(_ent)

# I2C / ALERT: staggered pull-ups, net labels (HOST connector is far)
draw.append({"anchor": "U2.2", "override": True, "captions": CAP,
             "chain": [{"gap_mm": 2.54}, {"shunt_up": "R20"}, {"label": True}]})
draw.append({"anchor": "U2.10", "override": True, "captions": CAP,
             "chain": [{"gap_mm": 15.24}, {"shunt_up": "R19"}, {"label": True}]})
draw.append({"anchor": "U2.9", "override": True, "captions": CAP,
             "chain": [{"gap_mm": 25.4}, {"shunt_up": "R18"}, {"label": True}]})
# J1 fan-out: staggered stubs so the four input labels do not stack on 2.54 mm pins
if E("J1_STAIR", "1") == "1":
    for pin, g in (("1", 2.54), ("2", 7.62), ("3", 12.7), ("4", 17.78)):
        draw.append({"anchor": f"J1.{pin}", "override": True, "chain": [{"gap_mm": g}, {"label": True}]})
# LDO caps
draw.append({"anchor": "U3.3", "override": True, "captions": CAP,
             "chain": [{"gap_mm": 5.08}, {"shunt_down": "C11"}]})
draw.append({"anchor": "U3.2", "override": True, "captions": CAP,
             "chain": [{"gap_mm": 5.08}, {"shunt_down": "C12"}]})

spec["draw"] = draw
spec["board"] = {"layers": 2, "fab_profile": "jlcpcb_2layer", "size_mm": [60, 42], "origin_mm": [0, 0]}
json.dump(spec, open(SPEC_OUT, "w"), indent=1)
print("draw entries:", len(draw))
