"""SR-3024: the channel engine keeps --clearance to the BGA's OWN balls.

KRT has this itself since 0.25.2 (KRT#2287); before that it was a patch of ours,
which dropped such an escape. KRT moves it to another layer first, so more escape
(the floors below are the counts of KRT 0.25.2, all above what our patch had to
ship) and in the two four-layer pair cases nothing is left to drop.

On a 0.8 mm pitch array with 0.5 mm balls the gap between two ball rows is
0.3 mm, and a 0.2 mm track at 0.15 mm clearance needs 0.5 mm. The KRT#1518 gap
test keeps a single-ended inner ball off the top layer there, but three kinds
of escape still ran about 0.05 mm from other-net balls on the balls' own layer
and counted as escaped: a diff-pair leg offset toward a ball row, a converging
edge pair, and every inner escape of a top-layer-only run. `auto` compares
dropped-ball counts, so such a channel result beat a clean under-pad one.

The board is synthetic: a 6x6 array whose 36 balls each have a partner pad on a
far connector. Each case runs the CLI at 0.2 / 0.15 with --escalation off and
grades the written board with check_drc at that clearance:

1. no pad-segment graze in any case, whatever the engine;
2. every ball is accounted for: escaped + failed = 36;
3. the clean escapes still ship (a floor per case);
4. a ball that does not escape is named, and a pair goes whole: no half pair is left;
5. where the track fits (0.1 / 0.1 on 0.8 mm pitch, 0.4 mm balls) the check
   stays out of the way: all 36 balls escape.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.environ['KRT_ROOT']            # the KRT checkout under test

PITCH, N = 0.8, 6
# The board's hole clearance. A 0.3 / 0.15 via beside a track at 0.15 leaves 0.225 to its hole:
# under KiCad's own 0.25, and KRT 0.26 takes such an escape back (#1373).
HOLE = 0.2
CX, CY = 100.0, 100.0
NOTE = 'Dropped ball(s) on U1'
CU = {1: ['F.Cu'], 2: ['F.Cu', 'B.Cu'], 4: ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']}
# (layers, diff pairs, method, escapes that must still ship, drop reported)
CASES = [
    (2, False, 'channel', 32, True),     # KRT#1518's own case
    (2, False, 'auto', 32, True),
    (1, False, 'channel', 20, True),
    (2, True, 'channel', 32, True),
    (4, True, 'channel', 36, False),
    (4, True, 'auto', 36, False),
]


def _net(k, pairs):
    return f'D{k // 2}_{"PN"[k % 2]}' if pairs else f'S{k}'


def _board_text(ball, pairs):
    nets = [_net(k, pairs) for k in range(N * N)]
    smd = '(layers "F.Cu" "F.Paste" "F.Mask")'
    out = ['(kicad_pcb', '\t(version 20241229)', '\t(generator "test")',
           '\t(general (thickness 1.6))', '\t(paper "A4")',
           ('\t(layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) '
           '(2 "B.Cu" signal) (25 "Edge.Cuts" user))'),
           '\t(setup (pad_to_mask_clearance 0))', '\t(net 0 "")']
    out += [f'\t(net {i + 1} "{n}")' for i, n in enumerate(nets)]
    out += [f'\t(footprint "Package_BGA:TEST_6x6" (layer "F.Cu") (at {CX} {CY})',
            '\t\t(property "Reference" "U1" (at 0 0) (layer "F.SilkS"))']
    for k, net in enumerate(nets):
        x, y = ((i - (N - 1) / 2) * PITCH for i in (k % N, k // N))
        out.append(f'\t\t(pad "{"ABCDEF"[k // N]}{k % N + 1}" smd circle (at {x:.4f} {y:.4f}) '
                   f'(size {ball} {ball}) {smd} (net {k + 1} "{net}"))')
    out += ['\t)', f'\t(footprint "Conn:TEST_1x36" (layer "F.Cu") (at {CX} {CY + 15})',
            '\t\t(property "Reference" "J1" (at 0 0) (layer "F.SilkS"))']
    for k, net in enumerate(nets):
        out.append(f'\t\t(pad "{k + 1}" smd rect (at {k - (N * N - 1) / 2:.4f} 0) '
                   f'(size 0.6 1.2) {smd} (net {k + 1} "{net}"))')
    out += ['\t)', (f'\t(gr_rect (start {CX - 25} {CY - 10}) (end {CX + 25} {CY + 20}) '
            '(layer "Edge.Cuts") (stroke (width 0.05) (type default)))'), ')']
    return '\n'.join(out) + '\n'


def _fanout(tmp, layers, pairs, method, ball=0.5, track=0.2, clearance=0.15):
    src, dst = (os.path.join(tmp, f) for f in ('in.kicad_pcb', 'out.kicad_pcb'))
    with open(src, 'w') as fh:
        fh.write(_board_text(ball, pairs))
    with open(os.path.join(tmp, 'in.kicad_pro'), 'w') as fh:
        json.dump({'board': {'design_settings': {'rules': {'min_hole_clearance': HOLE}}}}, fh)
    cmd = [sys.executable, '-X', 'utf8', os.path.join(ROOT, 'py_router', 'bga_fanout.py'),
           src, '--output', dst, '--component', 'U1', '--layers', *CU[layers],
           '--track-width', str(track), '--clearance', str(clearance),
           '--via-size', '0.3', '--via-drill', '0.15', '--escape-method', method,
           '--escalation', 'off', '--no-fix-drc-settings']
    if pairs:
        cmd += ['--diff-pairs', 'D*']
    res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=600,
                         check=False, stdin=subprocess.DEVNULL)
    assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-3000:]
    line = next(ln for ln in res.stdout.splitlines() if ln.startswith('JSON_SUMMARY:'))
    return dst, json.loads(line.split(':', 1)[1]), res.stdout


def _own_ball_grazes(path, clearance):
    from check_drc import run_drc
    with contextlib.redirect_stdout(io.StringIO()):
        viols = run_drc(path, clearance=clearance, quiet=True, max_print=0,
                        check_sizes=False)
    return [v for v in viols if v['type'] == 'pad-segment']


def _half_pairs(path):
    """Pairs with copper on exactly one of their two nets."""
    from kicad_parser import parse_kicad_pcb
    pcb = parse_kicad_pcb(path)
    laid = {pcb.nets[s.net_id].name for s in pcb.segments}
    return [f'D{i}' for i in range(N * N // 2)
            if (f'D{i}_P' in laid) != (f'D{i}_N' in laid)]


def check_case(fails, layers, pairs, method, floor, reported):
    name = f'{layers} layer(s), {"pairs" if pairs else "single-ended"}, {method}'
    with tempfile.TemporaryDirectory() as tmp:
        dst, summary, stdout = _fanout(tmp, layers, pairs, method)
        grazes = _own_ball_grazes(dst, 0.15)
        half = _half_pairs(dst) if pairs and method == 'channel' else []
    print(f"  {name}: escaped {summary['escaped']}, failed {summary['failed']}, "
          f"own-ball grazes {len(grazes)}")
    if grazes or summary['drc_grazes']['pad_segment']:
        fails.append(f"{name}: {len(grazes)} track(s) graze a ball of U1 (the summary "
                     f"says {summary['drc_grazes']['pad_segment']})")
    if summary['escaped'] + summary['failed'] != N * N:
        fails.append(f"{name}: {summary['escaped']} escaped + {summary['failed']} failed "
                     f"is not {N * N}")
    if summary['escaped'] < floor:
        fails.append(f"{name}: only {summary['escaped']} escaped, expected {floor}+")
    if (NOTE in stdout) != reported:
        fails.append(f"{name}: drop {'not ' if reported else ''}reported")
    if half:
        fails.append(f"{name}: half pairs left: {half}")


def check_fits(fails):
    for pairs in (False, True):
        with tempfile.TemporaryDirectory() as tmp:
            _, summary, stdout = _fanout(tmp, 4, pairs, 'channel', ball=0.4,
                                         track=0.1, clearance=0.1)
        if NOTE in stdout or summary['escaped'] != N * N:
            fails.append(f"0.1 / 0.1 fits, pairs={pairs}: escaped {summary['escaped']}, "
                         f"drop reported {NOTE in stdout}")


def main():
    fails = []
    for case in CASES:
        check_case(fails, *case)
    check_fits(fails)
    for f in fails:
        print(f'  FAIL: {f}')
    print('channel_own_ball_clearance:', 'FAILED' if fails else 'all passed')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
