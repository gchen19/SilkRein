"""SR-770: no track or via is written on a layer SET such as `*.Cu`.

KRT has this itself since 0.25.2 (KRT#2286); before that it was a patch of ours,
whose writer REFUSED such an item with a ValueError. KRT's writer leaves the item
out of the file and says so on an ERROR line, so the board opens and the net shows
as open.

`*.Cu` belongs in a pad's layer list. A segment on it makes KiCad refuse the
whole board ("undefined layers (*.Cu)"). The BGA surface rescue resolves its
layer with `ball_surface_layer`; the via-graze bridge of close_soft_joints
still took the first `.Cu` entry of an UNDRILLED pad's own list, `*.Cu` too.

1. the net rescue of a net with bare `*.Cu` pads lays it on board layers (its
   dogbone rung skips such a pad: it has no other layer to reach);
2. the via-graze bridge lays its stub on the part's own face;
3. a fanout of a QFN's thermal-via array (drilled, and undrilled `*.Cu` pads):
   board layers only, and no two identical tracks, though each of its 15 GND
   pads names the same net in the dropped list;
4. the surface rescue alone, given that net nine times: no identical copies;
5. the writer leaves a track or a via on a layer set out of the board, by name;
6. what KRT's writer still lets through: a layer MOVE to a set, and a track on no
   layer at all. Nothing in KRT is known to ask for either. The check goes red
   when KRT closes the gap: then move the case to 5.
"""
import contextlib
import io
import os
import sys
import tempfile
from collections import Counter
from types import SimpleNamespace

import net_rescue
from bga_fanout import _surface_gap_escape, generate_bga_fanout
from kicad_parser import Segment, Via, parse_kicad_pcb
from kicad_writer import (
    add_tracks_and_vias_to_pcb,
    generate_segment_sexpr,
    generate_via_sexpr,
    modify_segment_layers,
)
from pcb_modification import close_soft_joints
from routing_config import GridRouteConfig

LAYERS = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
SMD_F, STAR = '"F.Cu" "F.Mask"', '"*.Cu" "*.Mask"'


def _quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)


def _pad(num, typ, shape, x, y, w, h, layers, net):
    drill = '(drill 0.3)' if typ == 'thru_hole' else ''
    return (f'\t\t(pad "{num}" {typ} {shape} (at {x} {y}) (size {w} {h}) {drill} '
            f'(layers {layers}) (net {net[0]} "{net[1]}") (uuid "p{num}{x}{y}"))\n')


def _board(tmp, pads, nets):
    layers = ''.join(f'\t\t({i} "{n}" {"user" if n == "Edge.Cuts" else "signal"})\n'
                     for i, n in ((0, 'F.Cu'), (4, 'In1.Cu'), (6, 'In2.Cu'),
                                  (2, 'B.Cu'), (25, 'Edge.Cuts')))
    net_text = ''.join(f'\t(net {i} "{n}")\n' for i, n in [(0, ''), *nets])
    path = os.path.join(tmp, 'in.kicad_pcb')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('(kicad_pcb\n\t(version 20241229)\n\t(generator "test")\n'
                f'\t(layers\n{layers}\t)\n{net_text}'
                '\t(gr_rect\n\t\t(start 0 0)\n\t\t(end 30 30)\n'
                '\t\t(layer "Edge.Cuts")\n\t\t(uuid "e1")\n\t)\n'
                '\t(footprint "test:U"\n\t\t(layer "F.Cu")\n\t\t(uuid "u2")\n'
                '\t\t(at 15 15)\n\t\t(property "Reference" "U2"\n\t\t\t(at 0 0)\n\t\t)\n'
                f'{pads}\t)\n)\n')
    return path


def _qfn(tmp, typ, layers):
    """20-pin 0.5 mm QFN with a 5 x 3 array of GND pads named "PAD"."""
    gnd, pads, nets = (1, 'GND'), '', [(1, 'GND')]
    for k in range(1, 21):
        side, i = divmod(k - 1, 5)
        a = -1.0 + 0.5 * i
        x, y = [(a, -1.75), (1.75, a), (a, 1.75), (-1.75, a)][side]
        w, h = (0.25, 0.6) if side in (0, 2) else (0.6, 0.25)
        net = gnd if k in (1, 9) else (k + 1, f'S{k}')
        if net is not gnd:
            nets.append(net)
        pads += _pad(k, 'smd', 'rect', x, y, w, h, SMD_F, net)
    pads += ''.join(_pad('PAD', typ, 'circle', (c - 2) * 0.5, (r - 1) * 0.5, 0.3, 0.3,
                         layers, gnd) for r in range(3) for c in range(5))
    return _board(tmp, pads, nets)


def _array(tmp, layers):
    """3 x 3 undrilled balls at 1 mm pitch, all on net A."""
    pads = ''.join(_pad(f'{r}{c}', 'smd', 'circle', c - 1.0, r - 1.0, 0.4, 0.4,
                        layers, (1, 'A')) for r in range(3) for c in range(3))
    pcb = parse_kicad_pcb(_board(tmp, pads, [(1, 'A')]))
    return pcb, pcb.footprints['U2']


def _copies(tracks):
    return max(Counter((frozenset((t['start'], t['end'])), t['layer'])
                       for t in tracks).values(), default=0)


def check_net_rescue(fails, tmp):
    """One failed net, two bare `*.Cu` pads; foreign B.Cu under each."""
    pads = ''.join(_pad(n, 'smd', 'circle', x, 0.0, 0.4, 0.4, STAR, (1, 'A'))
                   for n, x in ((1, -3.0), (2, 3.0)))
    pcb = parse_kicad_pcb(_board(tmp, pads, [(1, 'A'), (2, 'X')]))
    for x in (12.0, 18.0):
        pcb.segments.append(Segment(start_x=x - 1, start_y=15.0, end_x=x + 1, end_y=15.0,
                                    width=0.2, layer='B.Cu', net_id=2))
    cfg = GridRouteConfig(layers=LAYERS, track_width=0.15, clearance=0.15,
                          via_size=0.45, via_drill=0.2)
    state = SimpleNamespace(pcb_data=pcb, config=cfg, routed_results={}, results=[],
                            remaining_net_ids=[1], routed_net_ids=[], net_history={},
                            route_index=0)
    _quiet(net_rescue.rescue_failed_nets, state, [('A', 1)])
    laid = {s.layer for s in pcb.segments if s.net_id == 1}
    if not laid or not laid <= set(LAYERS):
        fails.append(f'net rescue: laid copper on {sorted(laid)}')


def check_via_graze_bridge(fails, tmp):
    pcb, fp = _array(tmp, STAR)
    pad = fp.pads[0]
    pcb.vias.append(Via(x=pad.global_x - 0.52, y=pad.global_y, size=0.6, drill=0.3,
                        layers=['F.Cu', 'B.Cu'], net_id=pad.net_id))
    results = []
    _quiet(close_soft_joints, results, pcb, None,
           SimpleNamespace(clearance=0.15, track_width=0.15), 0.15)
    laid = [s.layer for r in results for s in r['new_segments']]
    if laid != ['F.Cu']:
        fails.append(f'bridge: expected one stub on F.Cu, got {laid}')


def check_thermal_array(fails, tmp):
    for typ in ('thru_hole', 'smd'):
        for track, clearance in ((0.3, 0.2), (0.1, 0.1)):
            name = f'fanout of {typ} "*.Cu" pads at {track}/{clearance}'
            src = _qfn(tmp, typ, STAR)
            pcb = parse_kicad_pcb(src)
            tracks, vias, _rm, _failed = _quiet(
                generate_bga_fanout, pcb.footprints['U2'], pcb, net_filter=['GND'],
                layers=LAYERS, track_width=track, clearance=clearance, via_size=0.6,
                via_drill=0.3, escape_method='dogbone', plane_drop='off')
            if not {t['layer'] for t in tracks} <= set(LAYERS):
                fails.append(f"{name}: {Counter(t['layer'] for t in tracks)}")
            if _copies(tracks) > 1:
                fails.append(f'{name}: {_copies(tracks)} identical copies of a track')
            out = os.path.join(tmp, 'out.kicad_pcb')
            _quiet(add_tracks_and_vias_to_pcb, src, out, tracks, vias)
            written = Counter(s.layer for s in parse_kicad_pcb(out).segments)
            if sum(written.values()) != len(tracks) or not set(written) <= set(LAYERS):
                fails.append(f'{name}: {len(tracks)} tracks written as {written}')


def check_surface_rescue(fails, tmp):
    for layers, want in ((SMD_F, 'F.Cu'), (STAR, 'F.Cu'), ('"B.Cu" "B.Mask"', 'B.Cu')):
        pcb, fp = _array(tmp, layers)
        tracks, failed = _quiet(_surface_gap_escape, fp, pcb, [], [], ['A'] * 9,
                                0.15, 0.15, 0.5)
        if not tracks or failed or _copies(tracks) != 1 \
                or {t['layer'] for t in tracks} != {want}:
            fails.append(f"surface rescue of {layers}: {len(tracks)} tracks on "
                         f"{ {t['layer'] for t in tracks} }, {_copies(tracks)} copies, "
                         f"{len(failed)} left")


def _said(fn, *a):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        got = fn(*a)
    return got, out.getvalue()


def check_writer(fails, tmp):
    for layer in ('*.Cu', 'F&B.Cu'):
        for what, call in (
                ('track', (generate_segment_sexpr, (1, 2), (3, 4), 0.2, layer, 1)),
                ('via', (generate_via_sexpr, 1, 2, 0.6, 0.3, ['F.Cu', layer], 1))):
            text, said = _said(*call)
            if text or f'ERROR: a {what} of net 1' not in said or layer not in said:
                fails.append(f'writer: a {what} on {layer!r} was not left out and named')
    out = os.path.join(tmp, 'left_out.kicad_pcb')
    tracks = [{'start': (1, 1), 'end': (2, 2), 'width': 0.2, 'layer': layer, 'net_id': 1}
              for layer in ('*.Cu', 'F.Cu')]
    _said(add_tracks_and_vias_to_pcb, _qfn(tmp, 'smd', STAR), out, tracks)
    laid = [s.layer for s in parse_kicad_pcb(out).segments]
    if laid != ['F.Cu']:
        fails.append(f'writer: expected the F.Cu track alone, got {laid}')
    text = generate_segment_sexpr((1, 2), (3, 4), 0.2, 'F.Cu', 1)
    moved, n = modify_segment_layers(text, [_move('B.Cu')])
    if n != 1 or '(layer "B.Cu")' not in moved:
        fails.append('writer: a move to a real layer no longer works')


def _move(layer):
    return {'start': (1, 2), 'end': (3, 4), 'net_id': 1, 'old_layer': 'F.Cu',
            'new_layer': layer}


def check_writer_gaps(fails, _tmp):
    text = generate_segment_sexpr((1, 2), (3, 4), 0.2, 'F.Cu', 1)
    if '(layer "*.Cu")' not in _said(modify_segment_layers, text, [_move('*.Cu')])[0][0]:
        fails.append('gap closed: a layer move to *.Cu is no longer written')
    if '(layer "")' not in _said(generate_segment_sexpr, (1, 2), (3, 4), 0.2, '', 1)[0]:
        fails.append('gap closed: a track on no layer is no longer written')


def main():
    fails = []
    for check in (check_net_rescue, check_via_graze_bridge, check_thermal_array,
                  check_surface_rescue, check_writer, check_writer_gaps):
        n = len(fails)
        with tempfile.TemporaryDirectory() as tmp:
            check(fails, tmp)
        print(f"  {'ok  ' if len(fails) == n else 'FAIL'} {check.__name__}")
    for f in fails:
        print(f'  FAIL: {f}')
    print('no_wildcard_track_layer:', 'FAILED' if fails else 'all passed')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
