import json, sys
src = 'base/spec0.json'
s = json.load(open(src))
draw = [
  # ---- skeleton: SYS test point at the far left, U6 (rotated 180: VIN top-left, SW right) on the same row
  {"place": "R72", "relative_to": "sheet", "side": "left", "rotation": 0},
  {"place": "U6", "relative_to": "R72", "side": "right", "gap_mm": 73.66, "rotation": 180, "align": "pin:R72.2=U6.6"},
  # ---- input: SYS --R72-- VIN (C48 C46 C47) -> U6.VIN ; VBAT --R73 from above; EN tied over the top
  {"anchor": "R72.2", "override": True, "captions": True, "chain": [
      {"gap_mm": 5.08}, {"shunt_up": "R73"},
      {"gap_mm": 5.08}, {"shunt_down": "C48"},
      {"gap_mm": 10.16}, {"shunt_down": "C46"},
      {"gap_mm": 10.16}, {"shunt_down": "C47"},
      {"branch": [
        [{"to": "U6.6"}],
        [{"to": "U6.5", "corner": "hv", "jog_mm": -10.16}]]}]},
  {"anchor": "R72.1", "override": True, "captions": True, "chain": [
      {"branch": [
        [{"to": "TP7.1"}],
        [{"gap_mm": 5.08}, {"shunt_down": "C27"},
         {"gap_mm": 10.16}, {"shunt_down": "C26"}]]}]},
  {"place": "TP7", "relative_to": "R72", "side": "above", "gap_mm": 5.08, "rotation": 0, "align": "pin:R72.1=TP7.1"},
  {"place": "TP8", "relative_to": "R72", "side": "above", "gap_mm": 12.7, "rotation": 0, "align": "pin:R72.2=TP8.1"},
  # ---- pin straps: staircase hanging to PGND
  {"anchor": "U6.7", "override": True, "captions": True, "chain": [{"gap_mm": 25.4}, {"shunt_down": "R42"}]},
  {"anchor": "U6.8", "override": True, "captions": True, "chain": [{"gap_mm": 7.62}, {"shunt_down": "C49"}]},
  # ---- output: SW -> L2 -> +5VBAT caps, VOS sense back to U6.3, divider top R39
  {"place": "L2", "relative_to": "U6", "side": "right", "gap_mm": 7.62, "rotation": 180, "align": "pin:U6.2=L2.2"},
  {"anchor": "L2.1", "override": True, "captions": True, "chain": [
      {"gap_mm": 2.54},
      {"branch": [
        [{"gap_mm": 7.62}, {"shunt_down": "C43"},
         {"gap_mm": 10.16}, {"shunt_down": "C42"},
         {"gap_mm": 10.16}, {"shunt_down": "C45"},
         {"gap_mm": 10.16}, {"shunt_down": "C44"}],
        [{"to": "U6.3", "corner": "vh"}],
        [{"to": "R39.2", "corner": "vh"}]]}]},
  # ---- feedback divider under the chip: +5VBAT -R39- VSET -R40- PGND, VSET to U6.9 + TP2
  {"place": "R39", "relative_to": "L2", "side": "below", "gap_mm": 20.32, "rotation": 0, "align": "pin:L2.1=R39.2"},
  {"anchor": "R39.1", "override": True, "captions": True, "chain": [
      {"gap_mm": 5.08}, {"shunt_down": "R40"},
      {"gap_mm": 35.56},
      {"branch": [[{"to": "U6.9"}], [{"to": "TP2.1"}]]}]},
  {"place": "TP2", "relative_to": "U6", "side": "below", "gap_mm": 25.4, "rotation": 180, "align": "pin:U6.9=TP2.1"},
  # ---- PG test point straight below the PG pin
  {"place": "TP1", "relative_to": "U6", "side": "below", "gap_mm": 2.54, "rotation": 180, "align": "pin:U6.1=TP1.1"},
  {"anchor": "U6.1", "override": True, "chain": [{"to": "TP1.1"}]},
  # ---- bootstrap block for the other converter (BTST1 -C28- SW1 -L1- SW2 -C29- BTST2)
  {"place": "L1", "relative_to": "U6", "side": "above", "gap_mm": 17.78},
  {"place": "C28", "relative_to": "L1", "side": "above", "gap_mm": 2.54, "rotation": 270, "align": "pin:L1.1=C28.1"},
  {"place": "C29", "relative_to": "L1", "side": "above", "gap_mm": 2.54, "rotation": 270, "align": "pin:L1.2=C29.1"},
  {"anchor": "L1.1", "override": True, "chain": [{"to": "C28.1"}]},
  {"anchor": "L1.2", "override": True, "chain": [{"to": "C29.1"}]},
]
s['draw'] = draw
out = sys.argv[1]
json.dump(s, open(out, 'w'), indent=1)
