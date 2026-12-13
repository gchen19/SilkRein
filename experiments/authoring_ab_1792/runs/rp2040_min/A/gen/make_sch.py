"""Generate rp2040_min.kicad_sch (single A3 sheet)."""
import json, sys
from schlib import Sheet

SPEC = '/home/user/SilkRoute/experiments/authoring_ab_1792/specs/rp2040_min.spec.json'
OUT = sys.argv[1] if len(sys.argv) > 1 else '../rp2040_min.kicad_sch'
spec = json.load(open(SPEC))
PART = {p['ref']: p for p in spec['parts']}

S = Sheet('rp2040_min', 'A3', title='RP2040 minimal board', rev='A', date='2026-09-28',
          company='', comments=('USB-C device, 3V3 LDO, 16 Mbit QSPI flash, 12 MHz crystal',
                                'GPIO_A = GPIO0-15, GPIO_B = GPIO16-29 + RUN'))


def part(ref, x, y, rot=0, mirror=None, ref_at=None, val_at=None, **kw):
    p = PART[ref]
    S.place(ref, p['symbol'], x, y, rot, value=p['value'], footprint=p['footprint'], mirror=mirror,
            ref_at=ref_at, val_at=val_at, **kw)


def rv(ref, x, y, side='right', rot=0):
    """vertical 2-pin passive (R/C) with text beside it."""
    if side == 'right':
        part(ref, x, y, rot, ref_at=(x + 2.54, y - 1.27, 'left'), val_at=(x + 2.54, y + 1.27, 'left'))
    else:
        part(ref, x, y, rot, ref_at=(x - 2.54, y - 1.27, 'right'), val_at=(x - 2.54, y + 1.27, 'right'))


def rh(ref, x, y, rot=90):
    """horizontal R with ref above, value below."""
    part(ref, x, y, rot, ref_at=(x, y - 2.54, None), val_at=(x, y + 2.54, None))


def gnd(x, y):
    S.power('power:GND', x, y)


def pwr(net, x, y, rot=0):
    S.power('power:' + net, x, y, rot)


def lab(name, x, y, left=False):
    if left:
        S.label(name, x, y, 180, 'right bottom')
    else:
        S.label(name, x, y, 0, 'left bottom')


W = S.wire
TOP_DY = 0.0
MCU_DY = 38.1
LDO_DX = 40.64
P = S.P

# ======================================================================
# USB-C connector + ESD + series resistors  (top-left)
# ======================================================================
S.off = (0.0, TOP_DY)
part('J1', 38.1, 60.96, ref_at=(38.1, 36.83, None), val_at=(38.1, 39.37, None))
# VBUS
W(P('J1', 'A4'), (58.42, 45.72))
pwr('VBUS', 58.42, 45.72)
# CC -> labels
W(P('J1', 'A5'), (58.42, 50.8)); lab('CC1', 58.42, 50.8)
W(P('J1', 'B5'), (58.42, 53.34)); lab('CC2', 58.42, 53.34)
# D- pair
W(P('J1', 'A7'), (58.42, 58.42)); W(P('J1', 'B7'), (55.88, 60.96), (55.88, 58.42))
lab('USB_CONN_DM', 58.42, 58.42)
# D+ pair
W(P('J1', 'A6'), (58.42, 63.5)); W(P('J1', 'B6'), (55.88, 66.04), (55.88, 63.5))
lab('USB_CONN_DP', 58.42, 63.5)
S.nc(*P('J1', 'A8')); S.nc(*P('J1', 'B8'))
# GND + shield
W(P('J1', 'A1'), (38.1, 86.36)); W(P('J1', 'SH'), (30.48, 86.36), (38.1, 86.36))
gnd(38.1, 86.36)

# CC pull-downs (Rd = 5.1k, UFP)
for ref, net, y in (('R2', 'CC1', 88.9), ('R3', 'CC2', 99.06)):
    lab(net, 68.58, y, left=True)
    rh(ref, 76.2, y)
    W((68.58, y), P(ref, 1))
    W(P(ref, 2), (86.36, y))
    gnd(86.36, y)

# ESD protection U4 (flow-through)
part('U4', 99.06, 60.96, ref_at=(104.14, 53.34, 'left'), val_at=(104.14, 55.88, 'left'))
pwr('VBUS', *P('U4', 5))
gnd(*P('U4', 2))
W(P('U4', 1), (91.44, 60.96)); lab('USB_CONN_DP', 91.44, 60.96, left=True)
W(P('U4', 3), (91.44, 63.5)); lab('USB_CONN_DM', 91.44, 63.5, left=True)
# series termination 27R (pins 1/6 and 3/4 are the same line through the ESD array)
W(P('U4', 6), (124.46, 60.96)); lab('USB_CONN_DP', 106.68, 60.96)
rh('R4', 128.27, 60.96, rot=270)
W(P('R4', 1), (137.16, 60.96)); lab('USB_DP', 137.16, 60.96)
W(P('U4', 4), (109.22, 63.5), (109.22, 71.12), (124.46, 71.12)); lab('USB_CONN_DM', 110.49, 71.12)
rh('R5', 128.27, 71.12, rot=270)
W(P('R5', 1), (137.16, 71.12)); lab('USB_DM', 137.16, 71.12)

# ======================================================================
# 3V3 LDO + power LED  (top-middle)
# ======================================================================
S.off = (LDO_DX, TOP_DY)
part('U3', 152.4, 40.64, ref_at=(152.4, 33.02, None), val_at=(152.4, 35.56, None))
# input
W((121.92, 40.64), (132.08, 40.64), (137.16, 40.64), P('U3', 3))
pwr('VBUS', 121.92, 40.64)
S.power('power:PWR_FLAG', 132.08, 40.64)
rv('C3', 137.16, 44.45, side='left')
# output
W(P('U3', 2), (167.64, 40.64), (175.26, 40.64))
rv('C4', 167.64, 44.45)
pwr('+3V3', 175.26, 40.64)
# GND rail under LDO
W(P('C3', 2), (140.97, 48.26), P('U3', 1), P('C4', 2))
gnd(152.4, 48.26)
S.power('power:PWR_FLAG', 140.97, 48.26, rot=180)
# power LED: +3V3 -> R10 -> LED_PWR -> D2 -> GND
rh('R10', 186.69, 40.64)
W((175.26, 40.64), P('R10', 1))
part('D2', 205.74, 40.64, rot=180, ref_at=(205.74, 36.83, None), val_at=(205.74, 44.45, None))
W(P('R10', 2), P('D2', 2)); lab('LED_PWR', 193.04, 40.64)
W(P('D2', 1), (212.09, 40.64)); gnd(212.09, 40.64)

# ======================================================================
# RP2040
# ======================================================================
S.off = (0.0, MCU_DY)
UX, UY = 215.9, 139.7
part('U1', UX, UY, ref_at=(UX + 22.86, UY - 44.45, 'left'), val_at=(UX + 22.86, UY - 41.91, 'left'))
# supply pins on top
RAIL = 88.9
for n in ('48', '43', '1', '44'):
    W(P('U1', n), (P('U1', n)[0], RAIL))
W((P('U1', '48')[0], RAIL), (P('U1', '43')[0], RAIL), (P('U1', '1')[0], RAIL), (P('U1', '44')[0], RAIL))
pwr('+3V3', P('U1', '48')[0], RAIL)
for n in ('45', '23'):
    W(P('U1', n), (P('U1', n)[0], RAIL))
W((P('U1', '45')[0], RAIL), (P('U1', '23')[0], RAIL))
pwr('+1V1', P('U1', '23')[0], RAIL)
gnd(*P('U1', '57'))
# TESTEN -> GND
W(P('U1', '19'), (185.42, 109.22)); gnd(185.42, 109.22)
# left-side labels
for n, net in (('26', 'RUN'), ('46', 'USB_DM'), ('47', 'USB_DP'), ('24', 'SWCLK'), ('25', 'SWDIO')):
    x, y = P('U1', n)
    W((x, y), (x - 2.54, y)); lab(net, x - 2.54, y, left=True)
# right side: GPIO16..29 labels, GPIO0..15 wired to J3
for n in range(27, 42):
    num = str(n)
    if num in ('33', '37'):
        continue
    x, y = P('U1', num)
    net = [nn['name'] for nn in spec['nets'] if ['U1', num] in nn['nodes']][0]
    W((x, y), (x + 2.54, y)); lab(net, x + 2.54, y)

# ======================================================================
# QSPI flash + BOOTSEL
# ======================================================================
part('U2', 142.24, 142.24, mirror='y', ref_at=(134.62, 128.27, 'right'), val_at=(134.62, 130.81, 'right'))
pwr('+3V3', *P('U2', 8))
gnd(*P('U2', 4))
for u1, u2, net in (('56', '1', 'QSPI_SS'), ('52', '6', 'QSPI_SCLK'), ('53', '5', 'QSPI_SD0'),
                    ('55', '2', 'QSPI_SD1'), ('54', '3', 'QSPI_SD2'), ('51', '7', 'QSPI_SD3')):
    a = P('U2', u2); b = P('U1', u1)
    assert a[1] == b[1], (net, a, b)
    if net == 'QSPI_SS':
        W(a, (157.48, a[1]), (170.18, a[1]), b)
    else:
        W(a, b)
    lab(net, 175.26, a[1])
# pull-up on /CS
rv('R7', 157.48, 130.81, side='left')
pwr('+3V3', 157.48, 127.0)
# BOOTSEL: /CS -> R6 -> SW1 -> GND
rv('R6', 170.18, 130.81, rot=180)
W(P('R6', 2), (170.18, 114.3))
S.label('BOOTSEL', 170.18, 124.46, 90, 'left bottom')
part('SW1', 165.1, 114.3, rot=180, ref_at=(165.1, 109.22, None), val_at=(165.1, 111.76, None))
gnd(160.02, 114.3)

# ======================================================================
# Crystal
# ======================================================================
part('Y1', 160.02, 165.1, ref_at=(156.21, 160.02, 'right'), val_at=(163.83, 160.02, 'left'))
W(P('U1', '20'), (152.4, 154.94), (152.4, 165.1), P('Y1', 1))
lab('XIN', 172.72, 154.94)
rv('C1', 152.4, 170.18, side='left')
W((152.4, 165.1), P('C1', 1)); gnd(*P('C1', 2))
rv('C2', 167.64, 170.18)
W(P('Y1', 3), (167.64, 165.1), P('C2', 1)); gnd(*P('C2', 2))
W(P('Y1', 2), (160.02, 173.99)); gnd(160.02, 173.99)
rh('R1', 180.34, 165.1, rot=270)
W((167.64, 165.1), P('R1', 2)); lab('XTAL_R', 168.91, 165.1)
W(P('R1', 1), P('U1', '21')); lab('XOUT', 184.15, 165.1)

# ======================================================================
# RUN / reset
# ======================================================================
rv('R8', 50.8, 114.3, side='left')
pwr('+3V3', *P('R8', 1))
W(P('R8', 2), (50.8, 121.92))
W((40.64, 121.92), (50.8, 121.92), (53.34, 121.92))
lab('RUN', 40.64, 121.92, left=True)
part('SW2', 58.42, 121.92, ref_at=(58.42, 114.3, None), val_at=(58.42, 116.84, None))
W(P('SW2', 2), (63.5, 121.92)); gnd(63.5, 121.92)

# ======================================================================
# SWD header
# ======================================================================
part('J2', 63.5, 157.48, ref_at=(63.5, 151.13, None), val_at=(63.5, 163.83, None))
W(P('J2', 1), (50.8, 154.94)); lab('SWCLK', 50.8, 154.94, left=True)
W(P('J2', 3), (50.8, 160.02)); lab('SWDIO', 50.8, 160.02, left=True)
W(P('J2', 2), (55.88, 157.48)); S.power('power:GND', 55.88, 157.48, rot=270, hide_val=True)

# ======================================================================
# GPIO headers
# ======================================================================
part('J3', 271.78, 124.46)
for i in range(16):
    num = str(i + 1)
    net = 'GPIO%d' % i
    u1pin = [nn['nodes'] for nn in spec['nets'] if nn['name'] == net][0]
    u1pin = [n for n in u1pin if n[0] == 'U1'][0][1]
    a = P('U1', u1pin); b = P('J3', num)
    assert a[1] == b[1]
    W(a, b)
    lab(net, 254.0, a[1])


def hdr_power(ref, pinmap, x_stub, labels_left=True):
    for num, net in pinmap:
        a = P(ref, num)
        W(a, (x_stub, a[1]))
        if net == 'GND':
            S.power('power:GND', x_stub, a[1], rot=270, hide_val=True)
        elif net in ('+3V3', 'VBUS'):
            S.power('power:' + net, x_stub, a[1], rot=90)
        else:
            lab(net, x_stub, a[1], left=True)


hdr_power('J3', (('17', '+3V3'), ('18', 'GND'), ('19', 'VBUS'), ('20', 'GND')), 264.16)

part('J4', 322.58, 121.92)
j4 = []
for nn in spec['nets']:
    for r, pnum in nn['nodes']:
        if r == 'J4':
            j4.append((pnum, nn['name']))
j4.sort(key=lambda t: int(t[0]))
for pnum, net in j4:
    a = P('J4', pnum)
    if net in ('+3V3', 'VBUS', 'GND'):
        hdr_power('J4', ((pnum, net),), 314.96)
    else:
        W(a, (314.96, a[1])); lab(net, 314.96, a[1], left=True)

# status LED on GPIO25
rh('R9', 259.08, 165.1)
W(P('U1', '37'), P('R9', 1)); lab('GPIO25', 243.84, 165.1)
part('D1', 276.86, 165.1, rot=180, ref_at=(276.86, 161.29, None), val_at=(276.86, 168.91, None))
W(P('R9', 2), P('D1', 2)); lab('LED_STAT', 264.16, 165.1)
W(P('D1', 1), (283.21, 165.1)); gnd(283.21, 165.1)

# ======================================================================
# Decoupling banks
# ======================================================================
S.off = (0.0, TOP_DY)
def bank(refs, x0, top, net):
    xs = [x0 + 11.43 * (i + 1) for i in range(len(refs))]
    yc = top + 3.81
    bot = top + 7.62
    W(*[(x0, top)] + [(x, top) for x in xs])
    W(*[(x0, bot)] + [(x, bot) for x in xs])
    pwr(net, x0, top)
    gnd(x0, bot)
    for r, x in zip(refs, xs):
        rv(r, x, yc)


bank(['C5', 'C6', 'C7', 'C8', 'C9', 'C10', 'C15', 'C16', 'C17', 'C14'], 276.86, 35.56, '+3V3')
bank(['C11', 'C12', 'C13'], 276.86, 63.5, '+1V1')

# ======================================================================
# block frames + notes (absolute sheet coordinates)
# ======================================================================
S.off = (0.0, 0.0)
def frame(x1, y1, x2, y2, title):
    S.rect(x1, y1, x2, y2)
    S.text(title, x1 + 1.27, y1 + 3.81, size=1.905, bold=True)

frame(15.24, 25.4, 152.4, 111.76, 'USB-C INPUT / ESD / CC PULL-DOWNS')
frame(157.48, 25.4, 264.16, 63.5, '5V -> 3V3 LDO / POWER LED')
frame(269.24, 25.4, 401.32, 83.82, 'DECOUPLING')
frame(116.84, 116.84, 340.36, 243.84, 'RP2040 / QSPI FLASH / 12 MHz CRYSTAL / GPIO HEADERS')
frame(15.24, 116.84, 111.76, 213.36, 'RESET / SWD DEBUG')
S.text('Rd = 5.1k to GND on CC1/CC2: USB-C sink (UFP)', 54.61, 107.95, size=1.27)
S.text('27R series terminations on D+ / D-', 99.06, 81.28, size=1.27)
S.text('One 100nF per U1 supply pin (IOVDD x6, USB_VDD,', 322.58, 66.04, size=1.27)
S.text('ADC_AVDD, VREG_VIN) + 1uF bulk; place at the pins.', 322.58, 68.58, size=1.27)
S.text('+1V1 = on-chip core regulator (VREG_VOUT -> DVDD).', 322.58, 73.66, size=1.27)
S.text('Hold BOOTSEL at reset -> USB mass-storage bootloader', 139.7, 140.97, size=1.27)
S.text('RUN low = chip reset (also on J4 pin 14)', 20.32, 138.43, size=1.27)
S.text('SWD: 3-pin Raspberry Pi debug pinout', 20.32, 182.88, size=1.27)

S.write(OUT)
print('pins', len(S.pins), 'wires', len(S.wires), 'junctions', len(S.junctions))
