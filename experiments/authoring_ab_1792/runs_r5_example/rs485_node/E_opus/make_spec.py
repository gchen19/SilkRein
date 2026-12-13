"""Arm E — the agent's schematic layout for rs485_node, as `draw` entries.
Regenerates rs485_node.spec.json from the pristine spec (parts/nets untouched) + the draw list + board size.
Blocks: MCU (left) | crystal + reset (column right of the MCU) | power row (top right) | RS-485 (middle right) |
sensor / analog / ISP headers (bottom row). Far links are net labels; each block is wired locally."""
import json, os
E = os.environ.get
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rs485_node.spec.pristine.json")
spec = json.load(open(SRC))
CAP = E("CAPTIONS", "1") == "1"
OV = True
# +5V run U3.VO -> C9 -> C10 -> U4.VI: `to U4.3` draws nothing on a rail (v1-v6); `gap` onto the pin tip + `label`
# keeps the run and ends it on the rail symbol (SR-1967).
RAIL_END = [{"to": "U4.3"}] if E("RAIL_TO") == "1" else [{"gap_mm": float(E("RAIL_GAP", "12.7"))}, {"label": True}]
DROP = float(E("DROP", "6.35"))   # power-row caps hang one grid lower than U3's GND tip (see notes)
draw = []


def place(ref, rel, side, gap=None, align=None, rot=0, **kw):
    e = {"place": ref, "relative_to": rel, "side": side, "rotation": rot, "override": OV}
    if gap is not None: e["gap_mm"] = gap
    if align: e["align"] = f"pin:{align}"
    e.update(kw); draw.append(e)


def chain(anchor, steps, **kw):
    draw.append({"anchor": anchor, "override": OV, "captions": CAP, "chain": steps, **kw})


# ---------------- skeleton ----------------
place("U1", "sheet", "left")
place("C3", "U1", "above", 7.62, "U1.20=C3.1")            # VCC decoupling bank, up-left of the VCC pins
place("C4", "U1", "left", 5.08, "U1.2=C4.1")           # second VCC decap bottom-left, by the GND pins (see notes: frames)
place("L1", "U1", "above", 12.7, "U1.12=L1.1", rot=270)  # AVCC bead, pin 2 faces left toward the AVCC column
place("U3", "L1", "right", float(E("U3_GAP", "109.22")), "L1.1=U3.3")    # 5 V LDO: power row on the bead row (top)
place("U4", "U3", "right", 35.56, "U3.2=U4.3")            # 3V3 LDO on the same row
place("D4", "U4", "right", 27.94, "U4.2=D4.2", rot=180)   # power LED on the power row: +5V - R8 - D4 - GND
place("U2", "U3", "below", 43.18, "U3.3=U2.1")            # RS-485 transceiver under the power row
place("C7", "U2", "above", 2.54, "U2.6=C7.1")
place("J1", "U2", "right", float(E("J1_GAP", "60.96")))   # terminal block at the right edge
place("R10", "J1", "below", 12.7, rot=90)                 # TX LED under the terminal: TXD label - R10 - D6 - +5V
place("Y1", "U1", "right", 48.26, "U1.8=Y1.1")            # crystal block beside the XTAL pins
place("SW1", "U1", "right", 55.88, "U1.31=SW1.1")         # reset block below it
place("J2", "SW1", "below", 17.78)                        # ISP header under the reset block
place("J3", "U1", "below", 33.02, "U1.3=J3.1", mirror="y")  # sensor header under the MCU, pins facing right
place("J4", "J3", "right", float(E("J4_GAP", "109.22")), "J3.1=J4.1")  # analog header facing it

# ---------------- MCU block ----------------
chain("U1.20", [{"gap_mm": 5.08}, {"shunt_down": "C6"}])                                   # AREF
chain("L1.2", [{"gap_mm": 2.54}, {"shunt_down": "C5"}, {"to": "U1.18", "corner": "hv"}])   # AVCC
chain("U1.13", [{"series": "R9", "gap_mm": 2.54}, {"series": "D5", "gap_mm": 2.54}])       # status LED
# ---------------- power row ----------------
chain("U3.3", [{"gap_mm": 10.16}, {"shunt_down": "C8", "drop_mm": DROP}, {"series": "D1", "gap_mm": 10.16}])  # +12V -|>|- VIN
chain("U3.2", [{"gap_mm": 5.08}, {"shunt_down": "C9", "drop_mm": DROP}, {"gap_mm": 7.62}, {"shunt_down": "C10", "drop_mm": DROP}] + RAIL_END)
chain("U4.2", [{"gap_mm": 5.08}, {"shunt_down": "C11", "drop_mm": DROP}, {"label": True}])
chain("D4.2", [{"series": "R8", "gap_mm": 2.54}])                                            # power LED
# ---------------- RS-485 ----------------
chain("U2.1", [{"gap_mm": 5.08}, {"shunt_up": "R14"}, {"label": True}])                    # RO pull-up, RXD
chain("U2.3", [{"gap_mm": 2.54}, {"branch": [[{"gap_mm": 12.7}, {"shunt_down": "R11"}, {"label": True}],
                                             [{"to": "U2.2", "corner": "vh"}]]}])            # DE = /RE, pull-down
chain("U2.6", [{"gap_mm": 7.62}, {"shunt_up": "R6"}, {"gap_mm": 15.24}, {"shunt_down": "R5"},
               {"gap_mm": 2.54}, {"label": True}])
chain("U2.7", [{"gap_mm": 5.08}, {"shunt_down": "R7"}, {"gap_mm": 7.62}, {"label": True}])
chain("J1.4", [{"gap_mm": 5.08}, {"shunt_down": "D3"}, {"label": True}])
chain("J1.3", [{"gap_mm": 25.4}, {"shunt_down": "D2"}, {"label": True}])
chain("R10.2", [{"series": "D6", "gap_mm": 2.54}])
# ---------------- sensor header (mirrored: chains run right): staggered pull-ups ----------------
chain("J3.2", [{"gap_mm": 10.16}, {"shunt_up": "R2"}, {"label": True}])
chain("J3.3", [{"gap_mm": 22.86}, {"shunt_up": "R3"}, {"label": True}])
chain("J3.4", [{"gap_mm": 35.56}, {"shunt_up": "R4"}, {"label": True}])
# ---------------- analog header (chains run left): RC per input, staggered ----------------
chain("J4.2", [{"series": "R12", "gap_mm": 17.78}, {"gap_mm": 15.24}, {"shunt_down": "C13"}, {"label": True}])
chain("J4.3", [{"series": "R13", "gap_mm": 7.62}, {"gap_mm": 5.08}, {"shunt_down": "C14"}, {"label": True}])
chain("J4.4", [{"gap_mm": 2.54}, {"label": True}])
# ---------------- crystal ----------------
chain("Y1.1", [{"gap_mm": 2.54}, {"branch": [[{"gap_mm": 2.54}, {"label": True}], [{"shunt_down": "C1"}]]}])
chain("Y1.2", [{"gap_mm": 2.54}, {"branch": [[{"gap_mm": 2.54}, {"label": True}], [{"shunt_down": "C2"}]]}])
# ---------------- reset ----------------
chain("SW1.1", [{"gap_mm": 5.08}, {"branch": [[{"gap_mm": 5.08}, {"label": True}],
                                               [{"shunt_up": "R1"}], [{"shunt_down": "C12"}]]}])

# Block titles (the tool frames each `subsystem`; the same deviation the round-4 Opus arms made).
BLOCKS = {"MCU": "U1 C3 C4 C5 C6 L1 R9 D5", "Clock, reset, ISP": "Y1 C1 C2 SW1 R1 C12 J2",
          "Power 12V > 5V > 3V3": "D1 C8 U3 C9 C10 U4 C11 R8 D4",
          "RS-485": "U2 C7 R14 R11 R5 R6 R7 D2 D3 J1 R10 D6",
          "Sensor + analog headers": "J3 R2 R3 R4 J4 R12 R13 C13 C14"}
if E("SUBSYS", "1") == "1":
    blk = {r: k for k, v in BLOCKS.items() for r in v.split()}
    assert set(blk) == {p["ref"] for p in spec["parts"]}
    for p in spec["parts"]:
        p["subsystem"] = blk[p["ref"]]

if E("NO_DRAW") != "1":
    spec["draw"] = draw
spec["board"] = {"layers": 2, "fab_profile": "jlcpcb_2layer", "size_mm": [70, 46], "origin_mm": [0, 0]}
out = E("SPEC_OUT", "rs485_node.spec.json")
json.dump(spec, open(out, "w"), indent=1)
print("draw entries:", len(draw), "->", out)
