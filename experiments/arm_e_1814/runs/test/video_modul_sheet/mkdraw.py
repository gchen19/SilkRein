"""Writes the `draw` list + per-part roles into video_modul_sheet.spec.json (arm E layout)."""
import json, sys
P = "video_modul_sheet.spec.json"
s = json.load(open(P))
FILTER = {"C43","C44","C45","C46","C48","C53","C54","C55","C64","CV1","C58","C59","C60","C61"}
for p in s["parts"]:
    if p["ref"] in FILTER:
        p["role"] = "filter"
O = True
def ch(anchor, *steps, **kw):
    d = {"anchor": anchor, "override": O, "chain": list(steps)}
    d.update(kw); return d
def pl(ref, rel, side, gap, align=None, rot=None, **kw):
    d = {"place": ref, "relative_to": rel, "side": side, "gap_mm": gap, "override": O}
    if align: d["align"] = align
    if rot is not None: d["rotation"] = rot
    d.update(kw); return d
draw = [
  # ---- supply block above U20 ----
  pl("L2", "U20", "above", 12.7, "pin:U20.8=L2.2"),
  pl("C54", "L2", "right", 5.08, "pin:L2.2=C54.1"),
  pl("L3", "L2", "left", 15.24, "pin:L2.1=L3.1"),
  pl("C55", "L3", "right", 2.54, "pin:L3.2=C55.1"),
  # ---- left side of U20 ----
  # CS: coupling cap, 470R to GND, 3.3K to the CSYNC-OUT port (R30 placed so the
  # single-pin CSYNC-OUT net stays the router's and gets its port label)
  pl("R30", "U20", "left", 35.56, "pin:U20.24=R30.1", 270),
  ch("U20.24", {"series": "C61", "gap_mm": 20.32}, {"gap_mm": 2.54}, {"shunt_down": "R31"},
     {"to": "R30.1"}),
  ch("U20.6", {"gap_mm": 5.08}, {"shunt_up": "C44"}, captions=True),
  ch("U20.2", {"gap_mm": 15.24}, {"shunt_up": "R4"}, captions=True),
  # RGB coupling caps hang below their pin rows in a staircase; output labels at the bottom
  pl("C60", "U20", "left", 50.8, "pin:U20.7=C60.1"),
  pl("C59", "U20", "left", 38.1, "pin:U20.9=C59.1"),
  pl("C58", "U20", "left", 25.4, "pin:U20.11=C58.1"),
  ch("U20.7", {"to": "C60.1"}),
  ch("U20.9", {"to": "C59.1"}),
  ch("U20.11", {"to": "C58.1"}),
  ch("U20.12", {"gap_mm": 5.08}, {"shunt_down": "C43"}),
  # oscillator: crystal below-left, trimmer to GND
  pl("X3", "U20", "below", 7.62, "pin:U20.23=X3.2"),
  ch("U20.23", {"to": "X3.2", "corner": "vh"}),
  ch("X3.1", {"gap_mm": 2.54}, {"shunt_down": "CV1"}),
  # ---- right side of U20: delay line + VREF ----
  pl("L6", "U20", "right", 30.48, "pin:U20.8=L6.1", 90),
  ch("U20.22", {"series": "R10", "gap_mm": 17.78}),
  ch("U20.13", {"gap_mm": 17.78}, {"shunt_down": "C48"}, {"gap_mm": 7.62}, {"shunt_down": "C64"},
     {"series": "R11", "gap_mm": 7.62}, {"to": "L6.2"}),
  # video outputs of U20 -> named labels
  ch("U20.19", {"gap_mm": 2.54}, {"label": True}),
  ch("U20.16", {"gap_mm": 2.54}, {"label": True}),
  ch("U20.14", {"gap_mm": 2.54}, {"label": True}),
  # B/ADJ pot, notch filter, FLT cap
  pl("POT1", "U20", "right", 58.42, "pin:U20.21=POT1.3", 180),
  ch("U20.21", {"series": "R9", "gap_mm": 43.18}, {"to": "POT1.3"}),
  ch("U20.18", {"series": "L1", "gap_mm": 2.54, "mirror": "x"}, {"gap_mm": 5.08}, {"shunt_down": "C46"},
     {"gap_mm": 10.16}, {"shunt_down": "C53"}, captions=True),
  ch("U20.15", {"gap_mm": 7.62}, {"shunt_down": "C45"}),
  # ---- emitter-follower output buffers, stacked column at the far right ----
  pl("Q3", "U20", "right", 96.52, "pin:U20.16=Q3.2"),
  pl("Q2", "Q3", "above", 25.4, "pin:Q3.2=Q2.2"),
  pl("Q1", "Q3", "below", 25.4, "pin:Q3.2=Q1.2"),
  pl("R33", "Q2", "below", 2.54, "pin:Q2.1=R33.1"),
  pl("R34", "Q3", "below", 2.54, "pin:Q3.1=R34.1"),
  pl("R32", "Q1", "below", 2.54, "pin:Q1.1=R32.1"),
  pl("R40", "Q2", "right", 2.54, "pin:Q2.1=R40.1", 90),
  pl("R41", "Q3", "right", 2.54, "pin:Q3.1=R41.2", 270),
  pl("R39", "Q1", "right", 2.54, "pin:Q1.1=R39.2", 270),
  ch("Q2.2", {"series": "R17", "gap_mm": 2.54}, {"gap_mm": 2.54}, {"label": True}),
  ch("Q3.2", {"series": "R18", "gap_mm": 2.54}, {"gap_mm": 2.54}, {"label": True}),
  ch("Q1.2", {"series": "R16", "gap_mm": 2.54}, {"gap_mm": 2.54}, {"label": True}),
]
s["draw"] = draw
json.dump(s, open(P, "w"), indent=1)
print(len(draw), "draw entries")
