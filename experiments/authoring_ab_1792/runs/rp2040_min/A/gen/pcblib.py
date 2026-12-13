"""Tiny .kicad_pcb writer."""
import math, copy, re
from sx import dump, Sym, find, findall, parse
from libs import load_fp
from schlib import U, r2

OX, OY = 100.0, 100.0   # board-local (0,0) -> sheet position


def rot_pt(x, y, deg):
    a = math.radians(deg)
    return (x * math.cos(a) + y * math.sin(a), -x * math.sin(a) + y * math.cos(a))


class Board:
    def __init__(self, netlist_path, project='rp2040_min'):
        self.project = project
        t = parse(open(netlist_path).read())
        self.padnet = {}
        names = []
        for n in findall(find(t, 'nets'), 'net'):
            name = find(n, 'name')[1]
            names.append(name)
            for node in findall(n, 'node'):
                self.padnet[(find(node, 'ref')[1], find(node, 'pin')[1])] = name
        self.nets = [''] + sorted(names)
        self.netnum = {n: i for i, n in enumerate(self.nets)}
        self.fps = []
        self.items = []
        self.pads = {}   # (ref, num) -> list of (x, y, w, h, rot) board-local
        self.fp_at = {}

    def net(self, name):
        return self.netnum[name]

    def netof(self, ref, pad):
        return self.padnet.get((ref, pad))

    # ---------------------------------------------------------------- footprints
    def add(self, ref, fpid, x, y, rot=0, value='', ref_pos=None, val_pos=None, ref_hide=False,
            silk_size=0.8, desc='', ds=''):
        t = load_fp(fpid)
        self.fp_at[ref] = (x, y, rot)
        out = [Sym('footprint'), fpid, [Sym('layer'), 'F.Cu'], [Sym('uuid'), U('fp-' + ref)],
               [Sym('at'), r2(x + OX), r2(y + OY), rot] if rot else [Sym('at'), r2(x + OX), r2(y + OY)]]
        for e in t[2:]:
            if not isinstance(e, list):
                continue
            k = e[0]
            if k in ('version', 'generator', 'generator_version', 'layer'):
                continue
            e = copy.deepcopy(e)
            if k == 'property':
                at = find(e, 'at')
                if e[1] == 'Reference':
                    e[2] = ref
                    if ref_pos is not None:
                        # ref_pos = (dx, dy[, abs_angle, size]) board-relative offset from the footprint origin
                        lx, ly = rot_pt(ref_pos[0], ref_pos[1], -rot)
                        at[1], at[2] = round(lx, 3), round(ly, 3)
                        if len(ref_pos) > 2:
                            at[3:] = [(ref_pos[2] - rot) % 360]
                        if len(ref_pos) > 3:
                            silk_size = ref_pos[3]
                    eff = find(e, 'effects')
                    if eff:
                        f = find(eff, 'font')
                        if f:
                            sz = find(f, 'size'); sz[1] = silk_size; sz[2] = silk_size
                            th = find(f, 'thickness')
                            if th: th[1] = max(0.1, round(silk_size * 0.15, 3))
                    if ref_hide:
                        e.insert(4, [Sym('hide'), Sym('yes')])
                elif e[1] == 'Description':
                    e[2] = desc
                elif e[1] == 'Datasheet':
                    e[2] = ds
                elif e[1] == 'Value':
                    e[2] = value
                    if val_pos is not None:
                        at[1], at[2] = val_pos
                if at is not None:
                    ang = float(at[3]) if len(at) > 3 else 0.0
                    ang = (ang + rot) % 360
                    at[:] = [Sym('at'), at[1], at[2], ang] if ang else [Sym('at'), at[1], at[2]]
                if find(e, 'uuid') is None:
                    e.insert(3, [Sym('uuid'), U('prop-%s-%s' % (ref, e[1]))])
                out.append(e)
                if e[1] == 'Description':
                    out.append([Sym('path'), '/' + U('sym-%s-1' % ref)])
                    out.append([Sym('sheetname'), '/'])
                    out.append([Sym('sheetfile'), self.project + '.kicad_sch'])
                continue
            if k == 'fp_text':
                at = find(e, 'at')
                ang = (float(at[3]) if len(at) > 3 else 0.0) + rot
                at[:] = [Sym('at'), at[1], at[2], ang % 360]
            if k == 'pad':
                at = find(e, 'at')
                px, py = float(at[1]), float(at[2])
                pang = float(at[3]) if len(at) > 3 else 0.0
                ang = (pang + rot) % 360
                at[:] = [Sym('at'), at[1], at[2], ang] if ang else [Sym('at'), at[1], at[2]]
                num = e[1]
                sz = find(e, 'size')
                dx, dy = rot_pt(px, py, rot)
                if num:
                    self.pads.setdefault((ref, num), []).append(
                        (r2(x + dx), r2(y + dy), float(sz[1]), float(sz[2]), ang))
                    nn = self.padnet.get((ref, num))
                    if nn is not None:
                        # insert net after layers/rratio
                        idx = next(i for i, v in enumerate(e) if isinstance(v, list) and v[0] == 'layers') + 1
                        while idx < len(e) and isinstance(e[idx], list) and e[idx][0] in ('roundrect_rratio', 'drill', 'chamfer_ratio', 'chamfer'):
                            idx += 1
                        e.insert(idx, [Sym('net'), self.netnum[nn], nn])
                if find(e, 'uuid') is None:
                    e.append([Sym('uuid'), U('pad-%s-%s-%s-%s' % (ref, num, px, py))])
            if k in ('fp_line', 'fp_rect', 'fp_circle', 'fp_arc', 'fp_poly') and find(e, 'uuid') is None:
                e.append([Sym('uuid'), U('g-%s-%s' % (ref, dump(e)[:80] + str(len(out))))])
            out.append(e)
        if not any(isinstance(e, list) and e[0] == 'property' and e[1] == 'Datasheet' for e in out):
            idx = max(i for i, e in enumerate(out) if isinstance(e, list) and e[0] == 'property') + 1
            out.insert(idx, [Sym('property'), 'Datasheet', ds, [Sym('at'), 0, 0, rot], [Sym('layer'), 'F.Fab'],
                             [Sym('hide'), Sym('yes')], [Sym('uuid'), U('prop-%s-Datasheet' % ref)],
                             [Sym('effects'), [Sym('font'), [Sym('size'), 1.27, 1.27], [Sym('thickness'), 0.15]]]])
        if not any(isinstance(e, list) and e[0] == 'path' for e in out):
            # footprint had no Description property: add one, then the schematic link
            idx = max(i for i, e in enumerate(out) if isinstance(e, list) and e[0] == 'property') + 1
            out[idx:idx] = [[Sym('property'), 'Description', desc, [Sym('at'), 0, 0, rot], [Sym('layer'), 'F.Fab'],
                             [Sym('hide'), Sym('yes')], [Sym('uuid'), U('prop-%s-Description' % ref)],
                             [Sym('effects'), [Sym('font'), [Sym('size'), 1.27, 1.27], [Sym('thickness'), 0.15]]]],
                            [Sym('path'), '/' + U('sym-%s-1' % ref)], [Sym('sheetname'), '/'],
                            [Sym('sheetfile'), self.project + '.kicad_sch']]
        self.fps.append(out)

    def P(self, ref, num, i=0):
        """board-local center of pad"""
        p = self.pads[(ref, str(num))][i]
        return (p[0], p[1])

    # ---------------------------------------------------------------- copper
    def track(self, netname, layer, pts, w=0.2):
        n = self.netnum[netname]
        L = {'F': 'F.Cu', 'B': 'B.Cu'}.get(layer, layer)
        for a, b in zip(pts, pts[1:]):
            if a == b:
                continue
            self.items.append([Sym('segment'), [Sym('start'), r2(a[0] + OX), r2(a[1] + OY)],
                               [Sym('end'), r2(b[0] + OX), r2(b[1] + OY)], [Sym('width'), w],
                               [Sym('layer'), L], [Sym('net'), n],
                               [Sym('uuid'), U('seg-%s-%s-%s-%s' % (netname, L, a, b))]])

    def via(self, netname, x, y, size=0.6, drill=0.3):
        n = self.netnum[netname]
        self.items.append([Sym('via'), [Sym('at'), r2(x + OX), r2(y + OY)], [Sym('size'), size],
                           [Sym('drill'), drill], [Sym('layers'), 'F.Cu', 'B.Cu'], [Sym('net'), n],
                           [Sym('uuid'), U('via-%s-%s-%s' % (netname, x, y))]])

    def zone(self, netname, layer, poly, clearance=0.2, min_th=0.2, priority=0, thermal_gap=0.3,
             thermal_w=0.35, connect='thermal'):
        n = self.netnum[netname]
        L = {'F': 'F.Cu', 'B': 'B.Cu'}.get(layer, layer)
        z = [Sym('zone'), [Sym('net'), n], [Sym('net_name'), netname], [Sym('layer'), L],
             [Sym('uuid'), U('zone-%s-%s-%s' % (netname, L, poly))], [Sym('hatch'), Sym('edge'), 0.5]]
        if priority:
            z.append([Sym('priority'), priority])
        cp = [Sym('connect_pads')]
        if connect != 'thermal':
            cp.append(Sym(connect))
        cp.append([Sym('clearance'), clearance])
        z += [cp, [Sym('min_thickness'), min_th],
              [Sym('fill'), Sym('yes'), [Sym('thermal_gap'), thermal_gap], [Sym('thermal_bridge_width'), thermal_w],
               [Sym('island_removal_mode'), 0]],
              [Sym('polygon'), [Sym('pts')] + [[Sym('xy'), r2(x + OX), r2(y + OY)] for x, y in poly]]]
        self.items.append(z)

    def keepout(self, layer, poly, tracks=False, vias=False, pour=True):
        L = {'F': 'F.Cu', 'B': 'B.Cu'}.get(layer, layer)
        self.items.append([Sym('zone'), [Sym('net'), 0], [Sym('net_name'), ''], [Sym('layer'), L],
                           [Sym('uuid'), U('ko-%s-%s' % (L, poly))], [Sym('hatch'), Sym('edge'), 0.5],
                           [Sym('connect_pads'), [Sym('clearance'), 0]], [Sym('min_thickness'), 0.25],
                           [Sym('keepout'), [Sym('tracks'), Sym('not_allowed' if tracks else 'allowed')],
                            [Sym('vias'), Sym('not_allowed' if vias else 'allowed')],
                            [Sym('pads'), Sym('allowed')],
                            [Sym('copperpour'), Sym('not_allowed' if pour else 'allowed')],
                            [Sym('footprints'), Sym('allowed')]],
                           [Sym('fill'), [Sym('thermal_gap'), 0.5], [Sym('thermal_bridge_width'), 0.5]],
                           [Sym('polygon'), [Sym('pts')] + [[Sym('xy'), r2(x + OX), r2(y + OY)] for x, y in poly]]])

    def outline(self, w, h, r=1.0):
        # rectangle with rounded corners
        def L(a, b):
            self.items.append([Sym('gr_line'), [Sym('start'), r2(a[0] + OX), r2(a[1] + OY)],
                               [Sym('end'), r2(b[0] + OX), r2(b[1] + OY)],
                               [Sym('stroke'), [Sym('width'), 0.1], [Sym('type'), Sym('default')]],
                               [Sym('layer'), 'Edge.Cuts'], [Sym('uuid'), U('edge-%s-%s' % (a, b))]])
        def A(s, m, e):
            self.items.append([Sym('gr_arc'), [Sym('start'), r2(s[0] + OX), r2(s[1] + OY)],
                               [Sym('mid'), r2(m[0] + OX), r2(m[1] + OY)], [Sym('end'), r2(e[0] + OX), r2(e[1] + OY)],
                               [Sym('stroke'), [Sym('width'), 0.1], [Sym('type'), Sym('default')]],
                               [Sym('layer'), 'Edge.Cuts'], [Sym('uuid'), U('arc-%s-%s' % (s, e))]])
        if r <= 0:
            L((0, 0), (w, 0)); L((w, 0), (w, h)); L((w, h), (0, h)); L((0, h), (0, 0))
            return
        k = r * (1 - math.sqrt(0.5))
        L((r, 0), (w - r, 0)); A((w - r, 0), (w - k, k), (w, r))
        L((w, r), (w, h - r)); A((w, h - r), (w - k, h - k), (w - r, h))
        L((w - r, h), (r, h)); A((r, h), (k, h - k), (0, h - r))
        L((0, h - r), (0, r)); A((0, r), (k, k), (r, 0))

    def text(self, s, x, y, layer='F.SilkS', size=1.0, rot=0, justify=None, bold=False):
        eff = [Sym('effects'), [Sym('font'), [Sym('size'), size, size], [Sym('thickness'), max(0.1, round(size * 0.15, 3))]]
               + ([[Sym('bold'), Sym('yes')]] if bold else [])]
        if justify:
            eff.append([Sym('justify')] + [Sym(j) for j in justify.split()])
        if layer.startswith('B.'):
            if justify:
                eff[-1].append(Sym('mirror'))
            else:
                eff.append([Sym('justify'), Sym('mirror')])
        self.items.append([Sym('gr_text'), s, [Sym('at'), r2(x + OX), r2(y + OY), rot], [Sym('layer'), layer],
                           [Sym('uuid'), U('txt-%s-%s-%s' % (s, x, y))], eff])

    # ---------------------------------------------------------------- output
    def write(self, path, template_setup=None):
        root = [Sym('kicad_pcb'), [Sym('version'), 20250907], [Sym('generator'), 'pcbnew'],
                [Sym('generator_version'), '10.0'],
                [Sym('general'), [Sym('thickness'), 1.6], [Sym('legacy_teardrops'), Sym('no')]],
                [Sym('paper'), 'A4'],
                [Sym('title_block'), [Sym('title'), 'RP2040 minimal board'], [Sym('date'), '2026-09-28'],
                 [Sym('rev'), 'A']]]
        root += template_setup
        for i, n in enumerate(self.nets):
            root.append([Sym('net'), i, n])
        root += self.fps
        root += self.items
        root.append([Sym('embedded_fonts'), Sym('no')])
        open(path, 'w').write(dump(root) + '\n')
