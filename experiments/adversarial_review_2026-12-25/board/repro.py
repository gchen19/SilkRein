#!/usr/bin/env python3
"""repro.py SR REPO OUT [CASE...]   one planted defect per case; prints what each check answers.
SR   = ../call_tool.py, which runs calls through the MCP boundary;  run with the checkout's own Python
REPO = checkout (its fixtures are copied, never written);  OUT = scratch folder"""
import json, re, shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import mutate as mu
SR, REPO, OUT = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]).resolve()
FX = REPO/'evals/fixtures/planted_defects'; A = mu.A['mcu_blink']; OUT.mkdir(parents=True, exist_ok=True)
def proj(name, mut=None, src='mcu_blink_swd', paste=False):
    d = OUT/name; shutil.rmtree(d, ignore_errors=True); shutil.copytree(FX/src/'project', d)
    p = next(d.glob('*.kicad_pcb')); t = p.read_text()
    if paste: t = t.replace('\t\t(3 "B.Mask" user)\n', '\t\t(3 "B.Mask" user)\n\t\t(13 "F.Paste" user)\n\t\t(15 "B.Paste" user)\n')
    if mut: t = mu.M[mut](t, mu.A[p.stem])
    p.write_text(t); return d, p
def call(*calls):
    f = OUT/'calls.jsonl'; f.write_text('\n'.join(json.dumps(dict(id=i, tool=t, args=a)) for i, t, a in calls))
    r = subprocess.run([sys.executable, '-W', 'ignore', SR, '-b', str(f)], capture_output=True, text=True)
    return {j['id']: j['result'] for j in map(json.loads, r.stdout.splitlines())}
def drcrow(r): return {k: r['checks']['drc'].get(k) for k in ('status', 'errors', 'unconnected', 'parity')}
def par(r): n = {}; [n.__setitem__(v['type']+':'+v['severity'], n.get(v['type']+':'+v['severity'], 0)+1) for v in r['drc']['report']['schematic_parity']]; return n
def parity():
    for m in ('none', 'swap_two_nets', 'polarity', 'part_missing', 'part_extra', 'value_changed', 'footprint_swapped', 'dup_ref'):
        d, p = proj('parity_'+m, m)
        r = call(('dr', 'design_review', dict(project_path=str(d))), ('v', 'verify', dict(project_path=str(p), max_rows=0)),
                 ('x', 'export_fab_package', dict(project=str(d), out_dir=str(OUT/('pkg_'+m)), strict_drc=True, include_3d=False)))
        print(m, '| design_review drc', drcrow(r['dr']), '| verify parity', par(r['v']), '| export strict ok', r['x']['ok'], r['x']['drc']['verdict'], 'parity_count', r['x']['drc']['parity_count'], 'warned', any('parity' in w for w in r['x']['warnings']))
def no_schematic():
    d, p = proj('no_sch', 'polarity'); (d/'mcu_blink.kicad_sch').unlink()
    print('design_review drc', call(('dr', 'design_review', dict(project_path=str(d))))['dr']['checks']['drc'])
def dru():
    rule = '(rule "hv" (constraint clearance (min 3mm)) (condition "A.NetName == \'SWDIO\'"))'
    for n, x in (('good', rule), ('typo_constraint', rule.replace('clearance', 'clearence')), ('missing_paren', rule[:-1]), ('net_not_on_board', rule.replace('SWDIO', 'SWDI0'))):
        d, p = proj('dru_'+n); q = d/'mcu_blink.kicad_dru'; q.write_text(q.read_text()+'\n'+x+'\n')
        r = call(('dr', 'design_review', dict(project_path=str(d))), ('v', 'verify', dict(project_path=str(p))), ('x', 'export_fab_package', dict(project=str(d), out_dir=str(OUT/('dpkg_'+n)), strict_drc=True, include_3d=False)))
        c = r['v']['drc']['report']['counts']; print(n, '| design_review drc', drcrow(r['dr']), '| verify violations', c['violations']['total'], 'rules file reported', bool(r['v']['drc']['design_rules']['dru']), '| export strict', r['x']['drc']['verdict'])
def stored_fill():
    for m in ('none', 'zone_unfilled'):
        d, p = proj('fill_'+m, m); o = OUT/('fpkg_'+m)
        r = call(('x', 'export_fab_package', dict(project=str(d), out_dir=str(o), include_3d=False, refill_zones=False, strict_drc=True)), ('v', 'verify', dict(project_path=str(p))))
        g = next((o/'gerbers').glob('*B_Cu*')).read_text()
        print(m, '| export ok', r['x']['ok'], r['x']['drc']['verdict'], 'unconnected', r['x']['drc']['unconnected_count'], '| B.Cu regions in gerber', g.count('G36*'), '| verify unconnected', r['v']['drc']['report']['counts']['unconnected_items']['total'])
def fab_flags():
    d, p = proj('flags'); b = dict(routed_pcb=str(p), fab_profile='jlcpcb_2layer', stencil_review=True, check_fiducials=True, check_test_coverage=True, test_method='nonsense')
    r = call(('no_spec', 'validate_against_fab', b), ('no_board_block', 'validate_against_fab', dict(b, spec={'parts': [], 'nets': []})), ('with_board', 'validate_against_fab', dict(b, spec={'parts': [], 'nets': [], 'board': {'layers': 2, 'size_mm': [40, 30]}})))
    for k, v in r.items(): print(k, '| ok', v['ok'], 'keys', [x for x in ('stencil', 'test_coverage') if x in v], 'violations', [x['rule'] for x in v['violations']][:6], 'warnings', len(v['warnings']))
def marks():
    for ref, axis in (('U1', 'both'), ('D1', 'x')):
        for f in (False, True):
            d, p = proj(f'mark_{ref}_{f}')
            if f:
                t = p.read_text(); b = mu.fp(t, ref); fl = lambda k: f'({k[1]} {-float(k[2]):g} {-float(k[3]) if axis=="both" else float(k[3]):g})'
                p.write_text(t.replace(b, re.sub(r'(?ms)^\t\t\(fp_\w+.*?^\t\t\)\n', lambda m: re.sub(r'\((start|end|mid|xy|center) (\S+) ([^)]+)\)', fl, m[0]) if 'SilkS' in m[0] else m[0], b)))
            r = call(('a', 'audit_assembly_marks', dict(pcb=str(p))), ('dr', 'design_review', dict(project_path=str(d))))
            print(ref, 'silk mark turned to the wrong end' if f else 'as built', '| findings', [(x['ref'], x['status']) for x in r['a']['findings']], '| design_review', r['dr']['checks']['orientation_marks']['status'])
def mask():
    spec = {'parts': [], 'nets': [], 'board': {'layers': 2, 'size_mm': [40, 30]}}
    for m in ('none', 'mask_missing', 'paste_missing'):
        d, p = proj('mask_'+m, m, paste=True)
        r = call(('dr', 'design_review', dict(project_path=str(d), fab_profile='jlcpcb_2layer')), ('cp', 'check_placement', dict(pcb_path=str(p))), ('f', 'validate_against_fab', dict(spec=spec, routed_pcb=str(p), fab_profile='jlcpcb_2layer', stencil_review=True)), ('x', 'export_fab_package', dict(project=str(d), out_dir=str(OUT/('mpkg_'+m)), strict_drc=True, include_3d=False)))
        o = OUT/('mpkg_'+m)
        r2 = call(('dr', 'design_review', dict(project_path=str(d), fab_dir=str(o))))
        print(m, '| design_review findings', r['dr']['with_findings'], '| fab_package', r2['dr']['checks']['fab_package']['status'], '| placement', r['cp']['legal'], '| stencil', sorted({(x['rule'], x.get('ref')) for x in r['f']['violations']+r['f']['warnings'] if x.get('ref') == 'U1'}), '| export', r['x']['ok'], r['x']['warnings'])
def package():
    d, p = proj('pk', paste=True); k = OUT/'pk_pkg'; shutil.rmtree(k, ignore_errors=True)
    call(('x', 'export_fab_package', dict(project=str(d), out_dir=str(k), include_3d=False, bom_variants=['raw', 'jlcpcb'], pos_variants=['jlcpcb'])))
    g = lambda q, n: next((q/'gerbers').glob(f'*{n}*'))
    def strip(n, keep=lambda l: not re.match(r'D\d\d+\*|X|G0|G3', l)): return lambda q, b, s: g(q, n).write_text(''.join(l for l in g(q, n).read_text().splitlines(True) if keep(l)))
    def half(q, b, s): x = g(q, 'F_Cu'); L = x.read_text().splitlines(True); x.write_text(''.join(L[:len(L)//2]))
    def swap(a, c):
        def f(q, b, s): x, y = g(q, a), g(q, c); u, v = x.read_bytes(), y.read_bytes(); x.write_bytes(v); y.write_bytes(u)
        return f
    def edit(fn): return lambda q, b, s: b.write_text(fn(b.read_text()))
    def value(q, b, s): [x.write_text(x.read_text().replace('"Value" "270"', '"Value" "2.7k"')) for x in (b, s)]
    def noref(q, b, s): [(q/n).write_text(re.sub(r'(?m)^"?R1"?,.*\n', '', (q/n).read_text())) for n in ('bom.csv', 'bom.jlcpcb.csv', 'pick_and_place.csv', 'pick_and_place.jlcpcb.csv')]
    def jlcbom(q, b, s): (q/'bom.jlcpcb.csv').write_text(re.sub(r'(?m)^"R1",.*\n', '', (q/'bom.jlcpcb.csv').read_text()))
    def qty(q, b, s): (q/'bom.csv').write_text((q/'bom.csv').read_text().replace('C_0603","2"', 'C_0603","1"'))
    cases = dict(unchanged=lambda *a: None, board_track_moved=edit(lambda t: t.replace('3.27 9.6644)', '3.27 9.0)')), board_two_nets_swapped=edit(lambda t: mu.M['swap_two_nets'](t, A)), board_value_changed=value,
        board_smd_part_added=edit(lambda t: mu.M['part_extra'](t, A)), fcu_empty=strip('F_Cu'), fcu_truncated=half, fcu_bcu_swapped=swap('F_Cu', 'B_Cu'), fmask_empty=strip('F_Mask'), masks_swapped=swap('F_Mask', 'B_Mask'),
        r1_not_in_bom_or_pnp=noref, r1_not_in_jlc_bom=jlcbom, bom_qty_wrong=qty, fmask_deleted=lambda q, b, s: g(q, 'F_Mask').unlink(), drill_deleted=lambda q, b, s: next((q/'drill').glob('*-PTH.drl')).unlink())
    calls = []
    for n, f in cases.items():
        q = OUT/('pc_'+n); shutil.rmtree(q, ignore_errors=True); shutil.copytree(d, q/'proj'); shutil.copytree(k, q/'pkg')
        f(q/'pkg', q/'proj/mcu_blink.kicad_pcb', q/'proj/mcu_blink.kicad_sch')
        calls += [(n+'/dr', 'design_review', dict(project_path=str(q/'proj'), fab_dir=str(q/'pkg'))), (n+'/dg', 'diff_gerbers_vs_pcb', dict(directory=str(q/'pkg'), pcb=str(q/'proj/mcu_blink.kicad_pcb'))), (n+'/ig', 'inspect_gerbers', dict(directory=str(q/'pkg')))]
    r = call(*calls)
    for n in cases: print(n, '| design_review fab_package', r[n+'/dr']['checks']['fab_package']['status'], '| diff_gerbers_vs_pcb ok', r[n+'/dg']['ok'], '| inspect_gerbers warnings', r[n+'/ig'].get('warnings'))
def enclosure():
    d, p = proj('enc'); E = lambda **k: dict(pcb=str(p), enclosure=dict(dict(internal_size_mm=[60, 50, 5], standoff_height_mm=3), **k))
    r = call(('5 mm cavity', 'check_enclosure_fit', E()), ('standoff -10', 'check_enclosure_fit', E(standoff_height_mm=-10)), ('standoff NaN', 'check_enclosure_fit', E(standoff_height_mm=float('nan'))), ('cavity Z NaN', 'check_enclosure_fit', E(internal_size_mm=[60, 50, float('nan')])),
             ('16 mm, top_clearance_mm 20', 'check_enclosure_fit', E(internal_size_mm=[60, 50, 16], top_clearance_mm=20)), ('16 mm, top_clearance 20 (typo)', 'check_enclosure_fit', E(internal_size_mm=[60, 50, 16], top_clearance=20)), ('16 mm, U1 is 30 mm tall', 'check_enclosure_fit', dict(E(internal_size_mm=[60, 50, 16]), height_overrides={'U1': 30})), ('16 mm, override for U9 (typo)', 'check_enclosure_fit', dict(E(internal_size_mm=[60, 50, 16]), height_overrides={'U9': 30})))
    for k, v in r.items(): print(k, '| fits', v.get('fits'), 'all_verified', v.get('all_verified'), 'errors', v.get('error_count'), 'warnings', v.get('warnings'), v.get('reason', ''))
def panel():
    d, p = proj('pan')
    r = call(*[(str(q), 'panelize_board', dict(pcb=str(p), out_pcb=str(OUT/f'panel{i}.kicad_pcb'), panel=q)) for i, q in enumerate((dict(rows=2, cols=2, rail_mm=8, break_method='v_score'), dict(rows=2, cols=2, rail_width_mm=8, breaks='v_score'), dict(rows=1.9, cols=2.9), dict(rows=2, cols=2, rail_mm=float('nan'))))])
    for k, v in r.items(): print(k, '| ok', v['ok'], {a: v.get('panel', {}).get(a) for a in ('rows', 'cols', 'rail_mm', 'break_method')}, 'warnings', v.get('warnings'), v.get('reason', ''))
def two_boards():
    d, p = proj('two'); (d/'mcu_blink.routed.kicad_pcb').write_text(mu.M['via_del'](p.read_text(), A))
    r = call(('folder', 'design_review', dict(project_path=str(d))), ('file', 'design_review', dict(project_path=str(d/'mcu_blink.routed.kicad_pcb'))))
    for k, v in r.items(): print(k, '| drc', drcrow(v), '| any file name in the result:', 'kicad_pcb' in json.dumps({a: b for a, b in v.items() if a != 'other_checks'}))
def empty_board():
    d, p = proj('empty'); t = p.read_text()
    for g in ('footprint', 'segment', 'via', 'zone'):
        for i in mu.items(t, g): t = t.replace(i, '')
    p.write_text(t)
    r = call(('dr', 'design_review', dict(project_path=str(d), fab_profile='jlcpcb_2layer')), ('x', 'export_fab_package', dict(project=str(d), out_dir=str(OUT/'epkg'), strict_drc=True, include_3d=False)), ('e', 'check_enclosure_fit', dict(pcb=str(p), enclosure=dict(internal_size_mm=[60, 50, 16]))), ('t', 'dft_coverage', dict(pcb=str(p))))
    print('design_review', {k: v['status'] for k, v in r['dr']['checks'].items() if k in ('drc', 'fab_profile', 'test_access', 'placement')}, '| export strict', r['x']['ok'], r['x']['drc']['verdict'], r['x']['warnings'], '| enclosure', r['e']['fits'], r['e']['all_verified'], '| dft ok', r['t']['ok'], r['t']['counts']['nets'])
def outlines():
    d, p = proj('two_outlines', 'outline_second'); o = OUT/'opkg'
    r = call(('x', 'export_fab_package', dict(project=str(d), out_dir=str(o), strict_drc=True, include_3d=False)), ('dr', 'design_review', dict(project_path=str(d), fab_dir=str(o))), ('cp', 'check_placement', dict(pcb_path=str(p))))
    print('drc', drcrow(r['dr']), '| placement', r['cp']['legal'], r['cp']['outline_mm'], '| export strict', r['x']['ok'], [w for w in r['x']['warnings'] if 'aste' not in w])
CASES = dict(parity=parity, no_schematic=no_schematic, dru=dru, stored_fill=stored_fill, fab_flags=fab_flags, marks=marks, mask=mask, package=package, enclosure=enclosure, panel=panel, two_boards=two_boards, empty_board=empty_board, outlines=outlines)
for c in sys.argv[4:] or CASES: print('=== '+c, flush=True); CASES[c]()
