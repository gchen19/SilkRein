"""Tiny schematic writer on top of sx.py (KiCad 10 .kicad_sch)."""
import math, uuid, copy
from collections import defaultdict
from sx import dump, Sym, find, findall
from libs import load_sym, sym_pins

NS = uuid.UUID('6b1f3c1e-0000-4000-8000-000000000001')
def U(key):
    return str(uuid.uuid5(NS, key))

def r2(v):
    return round(v * 1000) / 1000.0

def xform(px, py, X, Y, rot, mirror=None):
    if mirror == 'y':
        px = -px
    elif mirror == 'x':
        py = -py
    a = math.radians(rot)
    x = px * math.cos(a) - py * math.sin(a)
    y = px * math.sin(a) + py * math.cos(a)
    return (r2(X + x), r2(Y - y))


class Sheet:
    def __init__(self, project, paper='A3', title='', rev='', date='', company='', comments=()):
        self.project = project
        self.paper = paper
        self.title = title
        self.rev = rev
        self.date = date
        self.company = company
        self.comments = comments
        self.root_uuid = U('root-' + project)
        self.libs = {}
        self.symbols = []   # list of sexpr
        self.items = []     # wires/labels/etc sexpr
        self.pins = {}      # (ref,num) -> (x,y)
        self.pin_meta = []  # (x,y,ref,num,type,hidden)
        self.wires = []     # ((x1,y1),(x2,y2))
        self.labels = []    # (name,(x,y))
        self.ncs = []
        self.pwr_n = 0
        self.junctions = set()
        self.off = (0.0, 0.0)

    def lib(self, libid):
        if libid not in self.libs:
            self.libs[libid] = load_sym(libid)
        return self.libs[libid]

    # ------------------------------------------------------------ symbols
    def place(self, ref, libid, x, y, rot=0, value=None, footprint='', mirror=None,
              ref_at=None, val_at=None, unit=1, hide_ref=False, hide_val=False,
              fields_angle=None, extra_props=None):
        """ref_at/val_at: (x, y, justify) in absolute sheet coords."""
        s = self.lib(libid)
        props = {p[1]: p for p in findall(s, 'property')}
        if value is None:
            value = props['Value'][2]
        is_power = find(s, 'power') is not None
        # fields
        def lib_field_pos(name):
            at = find(props[name], 'at')
            return xform(float(at[1]), float(at[2]), x, y, rot, mirror)
        fa = fields_angle
        if fa is None:
            fa = 0 if rot in (0, 180) else 90
            # keep text horizontal: KiCad stores field angle relative to symbol
            fa = (0 - rot) % 360 if False else 0
        uid = U('sym-' + ref + '-' + str(unit))
        ox, oy = self.off
        e = [Sym('symbol'), [Sym('lib_id'), libid], [Sym('at'), r2(x + ox), r2(y + oy), rot]]
        if mirror:
            e.append([Sym('mirror'), Sym(mirror)])
        e += [[Sym('unit'), unit], [Sym('body_style'), 1], [Sym('exclude_from_sim'), Sym('no')],
              [Sym('in_bom'), Sym('no' if is_power else 'yes')], [Sym('on_board'), Sym('no' if is_power else 'yes')],
              [Sym('dnp'), Sym('no')], [Sym('uuid'), uid]]

        def field(name, text, pos, justify=None, hide=False, fangle=0):
            eff = [Sym('effects'), [Sym('font'), [Sym('size'), 1.27, 1.27]]]
            if justify:
                eff.append([Sym('justify')] + [Sym(j) for j in justify.split()])
            f = [Sym('property'), name, text, [Sym('at'), pos[0], pos[1], fangle]]
            if hide:
                f.append([Sym('hide'), Sym('yes')])
            f.append(eff)
            return f

        ox, oy = self.off
        x, y = r2(x + ox), r2(y + oy)
        rp = ref_at or (lib_field_pos('Reference') + (None,))
        vp = val_at or (lib_field_pos('Value') + (None,))
        if ref_at: rp = (r2(rp[0] + ox), r2(rp[1] + oy)) + tuple(rp[2:])
        if val_at: vp = (r2(vp[0] + ox), r2(vp[1] + oy)) + tuple(vp[2:])
        if mirror == 'y':
            sw = {'left': 'right', 'right': 'left'}
            def flipj(p):
                if len(p) > 2 and p[2]:
                    return p[:2] + (' '.join(sw.get(w, w) for w in p[2].split()),)
                return p
            rp, vp = flipj(rp), flipj(vp)
        fang = fields_angle if fields_angle is not None else (90 if rot in (90, 270) else 0)
        if (rot + fang) % 360 == 180:
            # KiCad renders the field upright again, which mirrors its justification
            sw = {'left': 'right', 'right': 'left'}
            def flipj2(p):
                if len(p) > 2 and p[2]:
                    return p[:2] + (' '.join(sw.get(w, w) for w in p[2].split()),)
                return p
            rp, vp = flipj2(rp), flipj2(vp)
        e.append(field('Reference', ref, rp[:2], rp[2] if len(rp) > 2 else None, hide_ref or is_power, fang))
        e.append(field('Value', value, vp[:2], vp[2] if len(vp) > 2 else None, hide_val, fang))
        e.append(field('Footprint', footprint, (x, y), None, True))
        e.append(field('Datasheet', props['Datasheet'][2] if 'Datasheet' in props else '', (x, y), None, True))
        e.append(field('Description', props['Description'][2] if 'Description' in props else '', (x, y), None, True))
        for k, v in (extra_props or {}).items():
            e.append(field(k, v, (x, y), None, True))
        pins = sym_pins(s)
        for p in pins:
            if p['unit'] not in (0, unit):
                continue
            e.append([Sym('pin'), p['number'], [Sym('uuid'), U('pin-%s-%s' % (ref, p['number']))]])
            ex, ey = xform(p['x'], p['y'], x, y, rot, mirror)
            if not is_power:
                self.pins[(ref, p['number'])] = (ex, ey)
            self.pin_meta.append((ex, ey, ref, p['number'], p['type'], p['hidden']))
        e.append([Sym('instances'), [Sym('project'), self.project,
                  [Sym('path'), '/' + self.root_uuid, [Sym('reference'), ref], [Sym('unit'), unit]]]])
        self.symbols.append(e)
        return self

    def P(self, ref, num):
        x, y = self.pins[(ref, str(num))]
        return (r2(x - self.off[0]), r2(y - self.off[1]))

    def power(self, libid, x, y, rot=0, val_at=None, hide_val=False):
        self.pwr_n += 1
        ref = '#PWR%03d' % self.pwr_n if 'PWR_FLAG' not in libid else '#FLG%03d' % self.pwr_n
        s = self.lib(libid)
        props = {p[1]: p for p in findall(s, 'property')}
        if val_at is None:
            at = find(props['Value'], 'at')
            vx, vy = xform(float(at[1]), float(at[2]), x, y, rot)
            just = None
            fang = 0
            if rot in (90, 270):
                # horizontal text beside a sideways symbol
                just = 'right' if (vx < x) else 'left'
                vx = x - 3.3 if vx < x else x + 3.3
                vy = y
                fang = 0
            val_at = (vx, vy, just)
        self.place(ref, libid, x, y, rot, val_at=val_at, hide_val=hide_val)
        return (x, y)

    # ------------------------------------------------------------ items
    def wire(self, *pts):
        pts = [(r2(p[0] + self.off[0]), r2(p[1] + self.off[1])) for p in pts]
        for a, b in zip(pts, pts[1:]):
            if a == b:
                continue
            assert a[0] == b[0] or a[1] == b[1], ('non-manhattan wire', a, b)
            self.wires.append((a, b))
            self.items.append([Sym('wire'), [Sym('pts'), [Sym('xy'), a[0], a[1]], [Sym('xy'), b[0], b[1]]],
                               [Sym('stroke'), [Sym('width'), 0], [Sym('type'), Sym('default')]],
                               [Sym('uuid'), U('w-%s-%s' % (a, b))]])

    def label(self, name, x, y, angle=0, justify='left bottom', kind='label', shape=None, size=1.27):
        x, y = r2(x + self.off[0]), r2(y + self.off[1])
        self.labels.append((name, (x, y)))
        e = [Sym(kind), name]
        if shape:
            e.append([Sym('shape'), Sym(shape)])
        e += [[Sym('at'), x, y, angle],
              [Sym('effects'), [Sym('font'), [Sym('size'), size, size]], [Sym('justify')] + [Sym(j) for j in justify.split()]],
              [Sym('uuid'), U('l-%s-%s-%s' % (name, x, y))]]
        self.items.append(e)

    def nc(self, x, y):
        x, y = x + self.off[0], y + self.off[1]
        self.ncs.append((r2(x), r2(y)))
        self.items.append([Sym('no_connect'), [Sym('at'), r2(x), r2(y)], [Sym('uuid'), U('nc-%s-%s' % (x, y))]])

    def text(self, s, x, y, size=1.27, justify='left bottom', bold=False, angle=0):
        x, y = r2(x + self.off[0]), r2(y + self.off[1])
        font = [Sym('font'), [Sym('size'), size, size]]
        if bold:
            font.append([Sym('bold'), Sym('yes')])
        self.items.append([Sym('text'), s, [Sym('exclude_from_sim'), Sym('no')], [Sym('at'), x, y, angle],
                           [Sym('effects'), font, [Sym('justify')] + [Sym(j) for j in justify.split()]],
                           [Sym('uuid'), U('t-%s-%s-%s' % (s, x, y))]])

    def rect(self, x1, y1, x2, y2, dash=True):
        x1, y1, x2, y2 = [r2(v) for v in (x1 + self.off[0], y1 + self.off[1], x2 + self.off[0], y2 + self.off[1])]
        self.items.append([Sym('rectangle'), [Sym('start'), x1, y1], [Sym('end'), x2, y2],
                           [Sym('stroke'), [Sym('width'), 0], [Sym('type'), Sym('dash' if dash else 'default')]],
                           [Sym('fill'), [Sym('type'), Sym('none')]],
                           [Sym('uuid'), U('r-%s-%s-%s-%s' % (x1, y1, x2, y2))]])

    # ------------------------------------------------------------ junctions
    def auto_junctions(self):
        cnt = defaultdict(int)
        haswire = set()
        for a, b in self.wires:
            cnt[a] += 1; cnt[b] += 1
            haswire.add(a); haswire.add(b)
        # wire passing through a point (mid-segment) that is an endpoint of something
        pts = set(cnt.keys()) | {(m[0], m[1]) for m in self.pin_meta}
        for p in list(pts):
            for a, b in self.wires:
                if p == a or p == b:
                    continue
                if on_seg(p, a, b):
                    cnt[p] += 2
                    haswire.add(p)
        pinpts = defaultdict(int)
        for m in self.pin_meta:
            pinpts[(m[0], m[1])] += 1
        for p in haswire:
            n = cnt[p] + (1 if pinpts.get(p) else 0)
            if n >= 3:
                self.junctions.add(p)
        for p in sorted(self.junctions):
            self.items.append([Sym('junction'), [Sym('at'), p[0], p[1]], [Sym('diameter'), 0],
                               [Sym('color'), 0, 0, 0, 0], [Sym('uuid'), U('j-%s' % (p,))]])

    # ------------------------------------------------------------ output
    def write(self, path):
        self.auto_junctions()
        tb = [Sym('title_block'), [Sym('title'), self.title], [Sym('date'), self.date], [Sym('rev'), self.rev],
              [Sym('company'), self.company]]
        for i, c in enumerate(self.comments):
            tb.append([Sym('comment'), i + 1, c])
        root = [Sym('kicad_sch'), [Sym('version'), 20250114], [Sym('generator'), 'eeschema'],
                [Sym('generator_version'), '10.0'], [Sym('uuid'), self.root_uuid], [Sym('paper'), self.paper], tb,
                [Sym('lib_symbols')] + [self.libs[k] for k in sorted(self.libs)]]
        root += self.items
        root += self.symbols
        root.append([Sym('sheet_instances'), [Sym('path'), '/', [Sym('page'), '1']]])
        root.append([Sym('embedded_fonts'), Sym('no')])
        open(path, 'w').write(dump(root) + '\n')


def on_seg(p, a, b):
    (x, y), (x1, y1), (x2, y2) = p, a, b
    if x1 == x2 == x:
        return min(y1, y2) < y < max(y1, y2)
    if y1 == y2 == y:
        return min(x1, x2) < x < max(x1, x2)
    return False
