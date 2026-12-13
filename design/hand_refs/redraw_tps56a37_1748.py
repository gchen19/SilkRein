"""SR-1748: re-draw tests/datasets/hand_authored_references/tps56a37/good_placement.kicad_sch connectivity-correct.
Keeps the file's header + lib_symbols; regenerates every instance, wire and label."""
import sys, uuid
from pathlib import Path
F = Path(sys.argv[1])
src = F.read_text().splitlines(keepends=True)
# header+lib_symbols = everything up to (not incl.) the first top-level wire/label/symbol instance
cut = next(i for i, l in enumerate(src) if l.startswith("\t(wire") or l.startswith("\t(label") or l == "\t(symbol\n")
head = "".join(src[:cut])
ROOT = "851fb52e-e156-5b05-984d-03bd76b2cac4"
NS = uuid.UUID(ROOT)
U = lambda *k: str(uuid.uuid5(NS, "1748/" + "/".join(map(str, k))))
f = lambda v: f"{v:.4f}"
out = []

def wire(x1, y1, x2, y2):
    out.append(f'\t(wire\n\t\t(pts (xy {f(x1)} {f(y1)}) (xy {f(x2)} {f(y2)}))\n'
               f'\t\t(stroke (width 0) (type default))\n\t\t(uuid "{U("w", x1, y1, x2, y2)}")\n\t)\n')

def label(name, x, y, side):          # side: 'r' text to the right, 'l' text to the left
    ang, just = (0, "left") if side == "r" else (180, "right")
    out.append(f'\t(label "{name}"\n\t\t(at {f(x)} {f(y)} {ang})\n'
               f'\t\t(effects (font (size 1.27 1.27)) (justify {just}))\n\t\t(uuid "{U("l", name, x, y)}")\n\t)\n')

def inst(lib, ref, val, x, y, rot, pins, ref_at, val_at, hidden=False, just="left"):
    hide = " (hide yes)" if hidden else ""
    j = f" (justify {just})" if just else ""
    pin_s = "".join(f'\t\t(pin "{p}" (uuid "{U("p", ref, p)}"))\n' for p in pins)
    out.append(f'\t(symbol\n\t\t(lib_id "{lib}")\n\t\t(at {f(x)} {f(y)} {rot})\n\t\t(unit 1)\n'
               f'\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n\t\t(on_board yes)\n\t\t(dnp no)\n'
               f'\t\t(fields_autoplaced yes)\n\t\t(uuid "{U("s", ref)}")\n'
               f'\t\t(property "Reference" "{ref}"\n\t\t\t(at {f(ref_at[0])} {f(ref_at[1])} 0)\n'
               f'\t\t\t(effects (font (size 1.27 1.27)){j}{hide})\n\t\t)\n'
               f'\t\t(property "Value" "{val}"\n\t\t\t(at {f(val_at[0])} {f(val_at[1])} 0)\n'
               f'\t\t\t(effects (font (size 1.27 1.27)){j}{hide})\n\t\t)\n'
               f'{pin_s}\t\t(instances\n\t\t\t(project ""\n\t\t\t\t(path "/{ROOT}"\n'
               f'\t\t\t\t\t(reference "{ref}")\n\t\t\t\t\t(unit 1)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)\n')

npwr = [0]
def gnd(x, y, rot=0):
    npwr[0] += 1
    r = f"#PWR0{npwr[0]:02d}"
    inst("power:GND", r, "GND", x, y, rot, ["1"], (x, y + 3), (x, y + 3), hidden=True, just=None)

# --- U1 -------------------------------------------------------------------
UX, UY = 139.70, 101.60
inst("TPS56A37RPAR:TPS56A37RPAR", "U1", "TPS56A37", UX, UY, 0, [str(i) for i in range(1, 11)],
     (UX, UY - 10.16), (UX, UY + 10.16), just=None)
LX, RX = UX - 11.43, UX + 11.43
left = {1: "VIN", 2: "FB", 3: None, 4: "PG", 5: "SS"}      # EN is tied to VIN
right = {10: "MODE", 9: None, 8: "VIN", 7: "BOOT", 6: "SW"}
for i, (pin, net) in enumerate(left.items()):
    y = UY - 5.08 + 2.54 * i
    if net:
        wire(LX, y, LX - 2.54, y); label(net, LX - 2.54, y, "l")
    else:                           # AGND: glyph beyond the neighbouring labels' text
        wire(LX, y, LX - 7.62, y); gnd(LX - 7.62, y, 270)
for i, (pin, net) in enumerate(right.items()):
    y = UY - 5.08 + 2.54 * i
    if net:
        wire(RX, y, RX + 2.54, y); label(net, RX + 2.54, y, "r")
    else:                           # PGND
        wire(RX, y, RX + 10.16, y); gnd(RX + 10.16, y, 90)

# --- passives: vertical, pin1 on top -----------------------------------------
def passive(lib, ref, val, x, y, top, bot):
    inst(lib, ref, val, x, y, 0, ["1", "2"], (x + 2.54, y - 1.27), (x + 2.54, y + 1.27))
    yt, yb = y - 3.81, y + 3.81
    wire(x, yt, x, yt - 2.54); label(top, x, yt - 2.54, "r")
    if bot == "GND":
        gnd(x, yb)
    else:
        wire(x, yb, x, yb + 2.54); label(bot, x, yb + 2.54, "r")

# row above U1: the switching node and feedback path
YB = 76.20
passive("Device:R", "R4", "100k", 114.30, YB, "PG", "VIN")
passive("Device:C", "C5", "0.1uF", 139.70, YB, "BOOT", "SW")
passive("Device:L", "L1", "1uH", 165.10, YB, "SW", "VOUT")
# the feedback divider as one stack: VOUT - R1 - FB tap - R2 - GND
inst("Device:R", "R1", "10k", 177.80, YB, 0, ["1", "2"], (180.34, YB - 1.27), (180.34, YB + 1.27))
wire(177.80, YB - 3.81, 177.80, YB - 6.35); label("VOUT", 177.80, YB - 6.35, "r")
inst("Device:R", "R2", "3.3k", 177.80, YB + 12.70, 0, ["1", "2"],
     (180.34, YB + 11.43), (180.34, YB + 13.97))
wire(177.80, YB + 3.81, 177.80, YB + 8.89); label("FB", 177.80, YB + 6.35, "r")
gnd(177.80, YB + 16.51)
# row below U1: every part returning to GND
YA = 127.00
for lib, ref, val, x, top in [("Device:C", "C1", "10uF", 101.60, "VIN"),
                              ("Device:C", "C2", "0.1uF", 114.30, "VIN"),
                              ("Device:C", "C6", "10nF", 127.00, "SS"),
                              ("Device:R", "R3", "52.3k", 139.70, "MODE"),
                              ("Device:C", "C3", "22uF", 152.40, "VOUT"),
                              ("Device:C", "C4", "22uF", 165.10, "VOUT")]:
    passive(lib, ref, val, x, YA, top, "GND")
# PWR_FLAG: GND is driven only by power_in pins otherwise (ERC power_pin_not_driven)
wire(101.60, YA + 3.81, 96.52, YA + 3.81)          # off C1's plate, onto its own stub
inst("power:PWR_FLAG", "#FLG01", "PWR_FLAG", 96.52, YA + 3.81, 0, ["1"],
     (96.52, YA + 7), (96.52, YA + 7), hidden=True, just=None)

tail = '\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n\t(embedded_fonts no)\n)\n'
F.write_text(head + "".join(out) + tail)
print("wrote", F, len(out), "items")
