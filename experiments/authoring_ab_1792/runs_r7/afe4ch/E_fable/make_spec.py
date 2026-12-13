"""Arm E — agent-decided layout for afe4ch. Writes afe4ch.spec.json (with `draw`
entries that place every schematic part) and afe4ch.constraints.json (a locked
board pose for every footprint). Parts/nets are copied verbatim from the given spec.
"""
import json, copy, sys, os

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = "/home/user/SilkRoute/experiments/authoring_ab_1792/specs/afe4ch.spec.json"

spec = json.load(open(SRC))

# ---- multi-unit expansion: MCP6004 = 4 gates + supply unit -----------------
parts = []
for p in spec["parts"]:
    if p["ref"] == "U1":
        for u in (1, 2, 3, 4, 5):
            q = copy.deepcopy(p); q["unit"] = u; parts.append(q)
    else:
        parts.append(p)
spec["parts"] = parts

# ---- board -----------------------------------------------------------------
spec["board"] = {"layers": 2, "fab_profile": "jlcpcb_2layer",
                 "size_mm": [64, 38], "origin_mm": [0, 0]}

# ---- schematic layout (all of it is mine) ----------------------------------
# Channel k: (unit, +pin, -pin, out, Rin, Cin, Dclamp, Rfb, Rgnd, Rout, Cout)
CH = [
    (1, 3, 2, 1,  "R1",  "C1", "D2", "R2",  "R3",  "R4",  "C2"),
    (2, 5, 6, 7,  "R5",  "C3", "D3", "R6",  "R7",  "R8",  "C4"),
    (3, 10, 9, 8, "R9",  "C5", "D4", "R10", "R11", "R12", "C6"),
    (4, 12, 13, 14, "R13", "C7", "D5", "R14", "R15", "R16", "C8"),
]
draw = []
# op-amp gates stacked in one column, 22.86 mm clear between ink boxes
for k in (2, 3, 4):
    draw.append({"place": f"U1#u{k}", "relative_to": f"U1#u{k-1}", "side": "below", "gap_mm": 22.86})
# supply unit + its bypass cap under the column
draw.append({"place": "U1#u5", "relative_to": "U1#u4", "side": "below", "gap_mm": 12.7})
draw.append({"place": "C9", "relative_to": "U1#u5", "side": "right", "gap_mm": 7.62})

for unit, pp, pm, po, rin, cin, dcl, rfb, rgnd, rout, cout in CH:
    # input: + pin <- 7.62 run -> node: [cap down to GND | clamp COM up | 10k series -> AINk_RAW label]
    draw.append({"anchor": f"U1.{pp}", "chain": [
        {"gap_mm": 12.7},
        {"branch": [
            [{"shunt_down": cin}, {"series": rin, "gap_mm": 5.08}, {"label": True}],
            [{"to": f"{dcl}.3", "corner": "vh"}],
        ]}]})
    # clamp sits above the input cap, COM pin on the cap's column
    draw.append({"place": dcl, "relative_to": f"U1#u{unit}", "side": "above", "gap_mm": 2.54,
                 "align": f"pin:U1.{pp}={dcl}.3"})
    # output: out pin -> 5.08 run -> node: [series Rout, Cout down to GND, ADCk label | Rfb hangs down onto FBk]
    draw.append({"anchor": f"U1.{po}", "chain": [
        {"gap_mm": 5.08},
        {"branch": [
            [{"series": rout, "gap_mm": 5.08}, {"shunt_down": cout}, {"gap_mm": 5.08}, {"label": True}],
            [{"shunt_down": rfb}],
        ]}]})
    # feedback: - pin <- 2.54 run -> node: [down and under the body to Rfb's far pad | 5.08 on, Rgnd down to GND]
    draw.append({"anchor": f"U1.{pm}", "chain": [
        {"gap_mm": 2.54},
        {"branch": [
            [{"to": f"{rfb}.2", "corner": "vh"}],
            [{"gap_mm": 5.08}, {"shunt_down": rgnd}],
        ]}]})

# analog input header left of the column, pins facing the channels
draw.append({"place": "J1", "relative_to": "U1#u2", "side": "left", "gap_mm": 50.8, "mirror": "y"})
# ADC right of the column, AIN1 row level with channel 2's output row
draw.append({"place": "U2", "relative_to": "U1#u2", "side": "right", "gap_mm": 38.1,
             "align": "pin:U1.7=U2.5"})
# I2C / ALERT pull-ups as a staircase off U2's right-hand pins, nets end on labels
draw.append({"anchor": "U2.2",  "chain": [{"gap_mm": 2.54},  {"shunt_up": "R20"}, {"gap_mm": 5.08}, {"label": True}]})
draw.append({"anchor": "U2.10", "chain": [{"gap_mm": 12.7},  {"shunt_up": "R19"}, {"gap_mm": 5.08}, {"label": True}]})
draw.append({"anchor": "U2.9",  "chain": [{"gap_mm": 22.86}, {"shunt_up": "R18"}, {"gap_mm": 5.08}, {"label": True}]})
# U2 bypass above-left of U2
draw.append({"place": "C10", "relative_to": "U2", "side": "left", "gap_mm": 5.08,
             "align": "pin:U2.8=C10.2"})
# host header right of the pull-ups
draw.append({"place": "J2", "relative_to": "U2", "side": "right", "gap_mm": 48.26})
# regulator below the ADC: VI <- C11 run <- +5V ; VO -> C12 -> [LED leg] -> +3V3
draw.append({"place": "U3", "relative_to": "U2", "side": "below", "gap_mm": 30.48})
draw.append({"anchor": "U3.3", "chain": [{"gap_mm": 5.08}, {"shunt_down": "C11"}, {"gap_mm": 5.08}, {"label": True}]})
draw.append({"anchor": "U3.2", "chain": [
    {"gap_mm": 5.08}, {"shunt_down": "C12"}, {"gap_mm": 7.62},
    {"branch": [
        [{"gap_mm": 5.08}, {"label": True}],
        [{"shunt_down": "R17"}],
    ]}]})
draw.append({"place": "D1", "relative_to": "R17", "side": "below", "gap_mm": 2.54, "rotation": 90})
for e in draw:
    e["override"] = True
spec["draw"] = draw

json.dump(spec, open(os.path.join(HERE, "afe4ch.spec.json"), "w"), indent=1)

# ---- board layout: every footprint fixed -----------------------------------
# rotation from the direction pad 1 (or SOT-23 pad 3) must face: KiCad CCW-positive, y down.
ROT_PAD1 = {"L": 0, "D": 90, "R": 180, "U": 270}      # 2-pad parts: where pad 1 lands
ROT_COM = {"R": 0, "U": 90, "L": 180, "D": 270}       # SOT-23: where pad 3 (COM) lands
FLIP_X = {"L": "R", "R": "L", "U": "U", "D": "D"}
FLIP_Y = {"L": "L", "R": "R", "U": "D", "D": "U"}

fixed = []
def fix(ref, x, y, rot, why):
    fixed.append({"ref": ref, "x_mm": round(x, 3), "y_mm": round(y, 3),
                  "rotation_deg": rot, "layer": "F.Cu", "lock": True, "reason": why})

UX, UY = 26.0, 22.0
fix("U1", UX, UY, 90, "quad op-amp, pins 1-7 on the bottom row: ch1/ch2 below, ch3/ch4 above")
fix("C9", UX, 28.0, ROT_PAD1["U"], "U1 bypass right under V+ (pin 4)")
# channel 1 block (below-left of U1), as (ref-slot, dx, dy, pad1-direction)
BLOCK = [("rfb", -4.8, 5.9, "U"), ("rgnd", -7.7, 6.7, "R"), ("cin", -2.2, 7.0, "D"),
         ("dcl", -2.2, 11.0, "U"), ("rin", -6.1, 9.0, "L")]
MIRROR = {1: (1, 1), 2: (-1, 1), 3: (-1, -1), 4: (1, -1)}
for unit, pp, pm, po, rin, cin, dcl, rfb, rgnd, rout, cout in CH:
    sx, sy = MIRROR[unit]
    names = {"rin": rin, "cin": cin, "dcl": dcl, "rfb": rfb, "rgnd": rgnd}
    for slot, dx, dy, d in BLOCK:
        if sx < 0: d = FLIP_X[d]
        if sy < 0: d = FLIP_Y[d]
        rot = ROT_COM[d] if slot == "dcl" else ROT_PAD1[d]
        fix(names[slot], UX + sx * dx, UY + sy * dy, rot, f"channel {unit} input/feedback block")
# ADC and its anti-alias RCs (RC at the ADC pin, op-amp output runs to it)
fix("U2", 46.0, 22.0, 90, "ADC, AIN0/1 on the bottom row, AIN2/3 on the top row")
fix("C10", 46.0, 12.6, ROT_PAD1["D"], "U2 bypass above VDD")
fix("R4", 41.0, 28.0, ROT_PAD1["L"], "ch1 anti-alias R at AIN0")
fix("C2", 44.6, 28.0, ROT_PAD1["R"], "ch1 anti-alias C at AIN0")
fix("R8", 48.3, 28.0, ROT_PAD1["L"], "ch2 anti-alias R at AIN1")
fix("C4", 51.9, 28.0, ROT_PAD1["L"], "ch2 anti-alias C at AIN1")
fix("R16", 41.0, 16.0, ROT_PAD1["L"], "ch4 anti-alias R at AIN3")
fix("C8", 44.6, 16.0, ROT_PAD1["R"], "ch4 anti-alias C at AIN3")
fix("R12", 48.3, 16.0, ROT_PAD1["L"], "ch3 anti-alias R at AIN2")
fix("C6", 51.9, 16.0, ROT_PAD1["L"], "ch3 anti-alias C at AIN2")
# host side
fix("R18", 55.6, 21.1, ROT_PAD1["L"], "SDA pull-up, +3V3 pad toward the rail")
fix("R19", 55.6, 23.6, ROT_PAD1["L"], "SCL pull-up")
fix("R20", 55.6, 26.2, ROT_PAD1["L"], "ALERT pull-up")
fix("J2", 61.4, 16.0, 0, "HOST header on the right edge")
fix("J1", 2.6, 17.0, 0, "ANALOG_IN header on the left edge")
# power corner (top right)
fix("U3", 54.5, 6.0, 0, "LDO, VI/VO/GND on the left column, tab right")
fix("C11", 51.0, 12.4, ROT_PAD1["U"], "+5V input cap at VI")
fix("C12", 47.5, 6.0, ROT_PAD1["R"], "+3V3 output cap at VO")
fix("R17", 56.0, 11.0, ROT_PAD1["L"], "LED resistor")
fix("D1", 59.6, 11.0, 180, "power LED, anode toward R17")

refs = {p["ref"] for p in spec["parts"]}
assert {f["ref"] for f in fixed} == refs, refs ^ {f["ref"] for f in fixed}
json.dump({"version": 1, "fixed": fixed}, open(os.path.join(HERE, "afe4ch.constraints.json"), "w"), indent=1)
print("spec parts", len(spec["parts"]), "draw entries", len(draw), "fixed", len(fixed))
