"""Arm E board layout: every footprint position decided by hand (agent).
Writes <out>/daq_node.constraints.json and checks courtyard overlaps."""
import json, math, sys
W, H = 72.0, 57.0
P = {}   # ref: (x, y, rot)
def put(ref, x, y, r=0): P[ref] = (x, y, r)

# ---------------- power strip (top-left) ----------------
put('J5', 3.0, 4.0, 0)          # VIN 12V header, left edge
put('C20', 8.0, 4.6, 90)        # input bulk 10u/25V
put('C21', 8.0, 9.0, 90)        # input HF 220n
put('U5', 14.0, 6.5, 0)         # LMR33630
put('C22', 19.6, 4.0, 0)        # BOOT cap (pin7-pin8)
put('C23', 19.6, 6.9, 0)        # VCC cap
put('R21', 19.6, 9.3, 0)        # FB bottom
put('R20', 19.6, 11.4, 0)       # FB top
put('L1', 26.2, 5.0, 0)         # 8.2uH
put('C24', 26.6, 11.3, 0)       # out 22u
put('C25', 26.6, 14.4, 0)       # out 22u
put('R22', 13.0, 11.6, 0)       # PG pull-up
put('R10', 4.0, 13.4, 0)        # PWR LED resistor
put('D2', 4.0, 15.9, 0)         # PWR LED
put('U3', 36.6, 6.0, 0)         # AMS1117 (+5V in left, 3V3 tab right)
put('C3', 33.4, 11.6, 0)        # LDO in
put('C4', 42.6, 8.6, 90)        # LDO out
put('D3', 37.0, 15.0, 0)        # VBUS -> +5V OR diode (K left)
# ---------------- USB (top, centre-right) ----------------
put('J1', 52.0, 4.3, 180)       # USB-C, mouth on top edge
put('U4', 52.0, 12.6, 0)        # USBLC6
put('R3', 46.0, 12.0, 90)       # CC2
put('R2', 58.0, 12.0, 90)       # CC1
put('R4', 49.2, 22.0, 90)       # D+ 27R
put('R5', 51.2, 22.0, 90)       # D- 27R
# ---------------- MCU core ----------------
put('U1', 46.0, 33.0, 0)        # RP2040
put('U2', 38.4, 22.6, 0)        # QSPI flash, above-left of U1 (QSPI pins on top-left)
put('R7', 32.2, 20.6, 90)       # SS pull-up
put('R6', 32.2, 24.6, 90)       # SS -> BOOTSEL
# decaps around U1
put('C11', 44.8, 27.2, 0)       # top
put('C12', 48.4, 27.2, 0)
put('C13', 61.4, 19.5, 0)
put('C5', 40.4, 27.6, 0)       # left
put('C6', 54.6, 19.5, 0)
put('C7', 58.0, 19.5, 0)
put('C8', 52.0, 27.6, 0)       # right
put('C9', 51.6, 38.6, 0)
put('C10', 40.4, 38.6, 0)
put('C14', 64.8, 19.5, 0)
put('C15', 54.6, 23.5, 0)       # bottom
put('C16', 58.0, 23.5, 0)
put('C17', 61.4, 23.5, 0)
# crystal below U1 (XIN/XOUT on bottom side)
put('Y1', 46.0, 43.4, 0)
put('C1', 41.6, 43.4, 90)
put('C2', 50.4, 43.4, 90)
put('R1', 46.0, 46.6, 0)
# buttons / SWD / status LED
put('SW1', 35.0, 46.0, 0)       # BOOTSEL
put('SW2', 62.0, 40.0, 0)       # RUN
put('R8', 57.0, 44.0, 0)        # RUN pull-up
put('J2', 52.5, 48.6, 90)        # SWD 3-pin
put('R9', 62.0, 46.4, 0)        # status LED R
put('D1', 62.0, 48.6, 0)        # status LED
# ---------------- connectors on edges ----------------
put('J3', 12.0, 54.0, 90)       # GPIO_A along bottom edge (pins +X)
put('J4', 69.5, 10.0, 0)        # GPIO_B along right edge (pins +Y)
put('J6', 2.5, 27.0, 0)         # ANALOG_IN on left edge
# ---------------- analog front end (left block) ----------------
rows = {1: 27.0, 2: 31.5, 3: 36.0, 4: 40.5}
ser = {1: 'R30', 2: 'R34', 3: 'R38', 4: 'R42'}
flt = {1: 'C30', 2: 'C32', 3: 'C34', 4: 'C36'}
clp = {1: 'D4', 2: 'D5', 3: 'D6', 4: 'D7'}
for ch, y in rows.items():
    put(ser[ch], 7.4, y - 1.0, 0)
    put(flt[ch], 7.4, y + 1.0, 0)
    put(clp[ch], 12.6, y, 0)
put('U6', 21.0, 33.6, 0)        # MCP6004
put('C40', 21.0, 40.2, 0)       # U6 decap (VCC pin 4 left / GND 11 right)
# feedback + output RC per channel
put('R31', 17.4, 25.2, 0); put('R32', 20.9, 25.2, 0); put('R33', 24.4, 25.2, 0); put('C31', 27.9, 25.2, 0)  # ch1 above
put('R35', 17.4, 43.0, 0); put('R36', 20.9, 43.0, 0); put('R37', 24.4, 43.0, 0); put('C33', 27.9, 43.0, 0)  # ch2 below
put('R39', 27.6, 37.4, 0); put('R40', 27.6, 39.4, 0); put('R41', 31.1, 37.4, 0); put('C35', 31.1, 39.4, 0)  # ch3 right-low
put('R43', 27.6, 29.0, 0); put('R44', 27.6, 31.0, 0); put('R45', 31.1, 29.0, 0); put('C37', 31.1, 31.0, 0)  # ch4 right-high
put('U7', 24.0, 47.6, 0)        # ADS1115
put('C41', 29.4, 46.6, 90)      # U7 decap
put('R50', 17.6, 46.4, 90)      # SDA pull-up
put('R51', 19.4, 46.4, 90)      # SCL pull-up
put('R52', 15.8, 46.4, 90)      # ALERT pull-up

def rot(x, y, r):
    t = math.radians(r)
    return (x*math.cos(t) + y*math.sin(t), -x*math.sin(t) + y*math.cos(t))

def boxes(info):
    out = {}
    for ref, (x, y, r) in P.items():
        c = info[ref]['crt']
        pts = [rot(a, b, r) for a in (c[0], c[2]) for b in (c[1], c[3])]
        xs = [x+p[0] for p in pts]; ys = [y+p[1] for p in pts]
        out[ref] = (min(xs), min(ys), max(xs), max(ys))
    return out

if __name__ == '__main__':
    info = json.load(open('probe/fpinfo.json'))
    missing = set(info) - set(P); extra = set(P) - set(info)
    print('missing', sorted(missing), 'extra', sorted(extra))
    B = boxes(info); refs = sorted(B); bad = 0
    for i, a in enumerate(refs):
        A = B[a]
        if A[0] < 0 or A[1] < -0.6 or A[2] > W or A[3] > H:
            print('OUT', a, [round(v, 2) for v in A]); bad += 1
        for b in refs[i+1:]:
            C = B[b]
            ox = min(A[2], C[2]) - max(A[0], C[0]); oy = min(A[3], C[3]) - max(A[1], C[1])
            if ox > -0.25 and oy > -0.25:
                print('OVL', a, b, round(ox, 2), round(oy, 2)); bad += 1
    print('problems', bad)
    out = sys.argv[1] if len(sys.argv) > 1 else '.'
    json.dump({'version': 1, 'fixed': [
        {'ref': r, 'x_mm': x, 'y_mm': y, 'rotation_deg': float(rr), 'lock': True}
        for r, (x, y, rr) in sorted(P.items())]},
        open(f'{out}/daq_node.constraints.json', 'w'), indent=1)
