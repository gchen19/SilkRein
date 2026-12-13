"""Generate rp2040_min_placed.kicad_pcb and rp2040_min.kicad_pcb."""
import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sx import parse, findall
from pcblib import Board

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SPEC = '/home/user/SilkRoute/experiments/authoring_ab_1792/specs/rp2040_min.spec.json'
spec = json.load(open(SPEC))
PART = {p['ref']: p for p in spec['parts']}
W, H = 46.0, 75.0
from libs import load_sym
from sx import find as _find
DESC = {}
DS = {}
for _p in spec['parts']:
    _s = load_sym(_p['symbol'])
    DESC[_p['symbol']] = next(x[2] for x in findall(_s, 'property') if x[1] == 'Description')
    DS[_p['symbol']] = next((x[2] for x in findall(_s, 'property') if x[1] == 'Datasheet'), '')

# ref: (x, y, rot)  board-local mm, y down, origin top-left of the outline
PLACE = {
    'J1': (30.0, 3.675, 180),
    'U4': (30.0, 15.5, 90),
    'R4': (29.05, 20.3, 90),
    'R5': (30.95, 20.3, 90),
    'R2': (33.2, 18.6, 270),
    'R3': (27.0, 18.6, 270),
    'U3': (39.0, 12.0, 270),
    'C3': (34.3, 11.2, 270),
    'C4': (39.0, 18.6, 0),
    'R10': (43.6, 17.4, 270),
    'D2': (43.6, 21.2, 90),
    'U1': (23.0, 42.0, 0),
    'U2': (14.0, 29.0, 0),
    'R6': (8.2, 21.8, 90),
    'R7': (10.2, 22.6, 270),
    'SW1': (8.5, 14.0, 180),
    'Y1': (17.5, 52.5, 0),
    'R1': (20.4, 50.4, 270),
    'C1': (14.6, 56.0, 270),
    'C2': (20.9, 54.3, 270),
    'C17': (23.0, 51.5, 270),
    'J2': (21.73, 71.2, 90),
    'SW2': (35.5, 27.0, 180),
    'R8': (38.6, 33.0, 90),
    'R9': (35.6, 50.8, 0),
    'D1': (38.6, 50.8, 180),
    'J3': (2.54, 24.13, 0),
    'J4': (43.46, 72.39, 180),
    'C16': (19.6, 24.6, 180),
    'C5': (17.4, 36.6, 180), 'C6': (14.2, 36.6, 0), 'C9': (11.0, 36.6, 180),
    'C11': (23.2, 35.0, 90), 'C12': (25.3, 36.2, 90), 'C13': (26.8, 36.2, 90),
    'C8': (30.2, 35.2, 90), 'C10': (31.8, 35.2, 90), 'C14': (33.4, 35.2, 90), 'C15': (35.0, 35.2, 90),
    'C7': (36.6, 35.2, 90),
}

# silkscreen reference placement: (dx, dy, absolute angle, size) relative to the footprint origin
REFPOS = {
    'C8': (0, -3.5, 90, 0.6), 'C10': (0, -3.5, 90, 0.6), 'C14': (0, -3.5, 90, 0.6),
    'C15': (0, -3.5, 90, 0.6), 'C7': (0, -3.5, 90, 0.6),
    'C11': (0, -3.3, 90, 0.6), 'C12': (0, -3.3, 90, 0.6), 'C13': (0, -3.3, 90, 0.6),
    'U1': (7.6, -3.6, 0, 0.8), 'R4': (-1.45, 1.3, 0, 0.6), 'R5': (1.35, 1.5, 0, 0.6),
    'R3': (-1.4, 0, 90, 0.6), 'C3': (0, 2.4, 0, 0.7), 'J4': (0, -45.2, 0, 0.8), 'SW2': (-5.8, 0, 90, 0.8), 'R8': (1.3, 0, 90, 0.6),
}


def build(route=False):
    net_path = os.path.join(HERE, 'out', 'sch.net')
    b = Board(net_path)
    for ref, (x, y, r) in PLACE.items():
        p = PART[ref]
        b.add(ref, p['footprint'], x, y, r, value=p['value'], desc=DESC[p['symbol']], ds=DS[p['symbol']],
              ref_pos=REFPOS.get(ref))
    b.outline(W, H, r=1.5)
    if route:
        import route as R
        R.route(b)
    setup = parse('(x ' + open(os.path.join(HERE, 'pcb_setup.sexpr')).read() + ')')[1:]
    return b, setup


if __name__ == '__main__':
    b, setup = build(route=False)
    b.write(os.path.join(ROOT, 'rp2040_min_placed.kicad_pcb'), setup)
    if len(sys.argv) > 1 and sys.argv[1] == 'route':
        b, setup = build(route=True)
        b.write(os.path.join(ROOT, 'rp2040_min.kicad_pcb'), setup)
    missing = set(PART) - set(PLACE)
    print('placed', len(PLACE), 'missing', missing)
