"""Schematic layout (draw entries) + board constraints for the daq_node, authored by the agent."""
import json, os, sys
D = os.path.dirname(os.path.abspath(__file__))
def P(ref, rel, side, gap=None, align=None, rot=None, mirror=None):
    e = {"place": ref, "relative_to": rel, "side": side, "override": True}
    if gap is not None: e["gap_mm"] = gap
    if align: e["align"] = align
    if rot is not None: e["rotation"] = rot
    if mirror: e["mirror"] = mirror
    return e

def draw():
    d = []
    # ---- decoupling row above U1 (3V3 caps left of C14.., 1V1 caps right)
    d.append(P("C14", "U1", "above", 15.24))
    d += [P("C8", "C14", "left", 3.81), P("C7", "C8", "left", 3.81), P("C6", "C7", "left", 3.81), P("C5", "C6", "left", 3.81)]
    d += [P("C15", "C14", "right", 3.81), P("C16", "C15", "right", 3.81), P("C17", "C16", "right", 3.81),
          P("C11", "C17", "right", 7.62), P("C12", "C11", "right", 3.81), P("C13", "C12", "right", 3.81)]
    # ---- flash on the QSPI side, rows level with U1's QSPI pins
    d.append(P("U2", "U1", "left", 38.1, align="pin:U1.56=U2.1", mirror="y"))
    d += [P("C9", "U2", "above", 10.16), P("C10", "C9", "above", 3.81)]
    d += [P("R7", "U2", "below", 10.16), P("R6", "R7", "right", 5.08), P("SW1", "R6", "right", 7.62)]
    # ---- USB D+/D- series resistors, labelled (staggered: the two pins are 2.54 apart)
    d.append({"anchor": "U1.46", "override": True, "chain": [{"series": "R5", "gap_mm": 5.08}, {"label": True}]})
    d.append({"anchor": "U1.47", "override": True, "chain": [{"series": "R4", "gap_mm": 17.78}, {"label": True}]})
    # ---- RUN: switch level with pin, pull-up above it
    d.append(P("SW2", "U1", "left", 25.4, align="pin:U1.26=SW2.1", mirror="y"))
    d.append(P("R8", "SW2", "above", 7.62))
    # ---- crystal group
    d.append(P("Y1", "U1", "left", 25.4, align="pin:U1.20=Y1.1", mirror="y"))
    d += [P("C1", "Y1", "below", 17.78), P("C2", "C1", "right", 5.08), P("R1", "C2", "right", 5.08)]
    d.append(P("J2", "C1", "below", 15.24, mirror="y"))
    # LEDs (GPIO25 status, 3V3 power)
    d += [P("R9", "J2", "right", 20.32), P("D1", "R9", "right", 7.62, rot=0), P("R10", "D1", "right", 7.62), P("D2", "R10", "right", 7.62)]
    # ---- USB-C front end, left of the flash
    d.append(P("J1", "U2", "left", 60.96))
    d += [P("U4", "J1", "right", 20.32), P("R2", "U4", "below", 12.7), P("R3", "R2", "right", 5.08)]
    # ---- connectors on the GPIO side
    d.append(P("J3", "U1", "right", 31.75, align="pin:U1.2=J3.1"))
    d.append(P("J4", "J3", "below", 12.7))
    # ---- power block above everything
    d.append(P("U5", "U1", "above", 76.2))
    d += [P("C20", "U5", "left", 15.24), P("C21", "C20", "left", 5.08), P("J5", "C21", "left", 12.7), P("C23", "C21", "below", 12.7)]
    d += [P("R20", "U5", "below", 15.24), P("R21", "R20", "below", 2.54), P("R22", "R20", "right", 12.7)]
    d.append({"anchor": "U5.8", "override": True, "chain": [
        {"series": "L1", "gap_mm": 7.62}, {"shunt_down": "C24"}, {"gap_mm": 7.62}, {"shunt_down": "C25"}]})
    d.append(P("C22", "U5", "above", 10.16, rot=90))
    d.append(P("D3", "U5", "right", 63.5))
    d += [P("U3", "D3", "right", 12.7), P("C3", "U3", "below", 12.7), P("C4", "C3", "right", 5.08)]
    # ---- analog front end, right of the GPIO headers
    d.append(P("J6", "J3", "right", 76.2, mirror="y"))
    d.append(P("U6#u1", "J6", "right", 63.5))
    for a, b in (("u2", "u1"), ("u3", "u2"), ("u4", "u3")):
        d.append(P(f"U6#{a}", f"U6#{b}", "below", 38.1))
    d.append(P("U6#u5", "U6#u4", "below", 38.1))
    ch = [  # unit, +pin, out pin, Rin, Cin, Rout, Cout, Rfb, Rg, clamp
        ("u1", 3, 1, "R30", "C30", "R33", "C31", "R31", "R32", "D4"),
        ("u2", 5, 7, "R34", "C32", "R37", "C33", "R35", "R36", "D5"),
        ("u3", 10, 8, "R38", "C34", "R41", "C35", "R39", "R40", "D6"),
        ("u4", 12, 14, "R42", "C36", "R45", "C37", "R43", "R44", "D7")]
    for u, pp, op, rin, cin, rout, cout, rfb, rg, dc in ch:
        d.append({"anchor": f"U6.{pp}", "override": True, "chain": [
            {"gap_mm": 7.62}, {"shunt_up": cin}, {"series": rin, "gap_mm": 7.62}, {"label": True}]})
        d.append({"anchor": f"U6.{op}", "override": True, "chain": [
            {"series": rout, "gap_mm": 12.7}, {"shunt_down": cout}, {"label": True}]})
        d.append(P(rfb, f"U6#{u}", "above", 7.62, rot=90))
        d.append(P(rg, f"U6#{u}", "below", 7.62))
        d.append(P(dc, f"U6#{u}", "left", 38.1))
    d.append(P("U7", "U6#u1", "right", 76.2))
    d.append(P("R52", "U7", "right", 25.4, align="pin:U7.2=R52.2"))
    d.append(P("R51", "U7", "right", 33.02, align="pin:U7.10=R51.2"))
    d.append(P("R50", "U7", "right", 40.64, align="pin:U7.9=R50.2"))
    d += [P("C40", "U7", "above", 12.7), P("C41", "C40", "right", 5.08)]
    return d

if __name__ == "__main__":
    s = json.load(open(os.path.join(D, "daq_node.spec.json")))
    s["draw"] = draw()
    json.dump(s, open(os.path.join(D, "daq_node.spec.json"), "w"), indent=1)
    placed = {e["place"] for e in s["draw"] if "place" in e}
    print(len(s["draw"]), "entries; place count", len(placed))
