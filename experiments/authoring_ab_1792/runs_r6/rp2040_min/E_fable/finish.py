"""Post-route: DRC with parity + refill, renders of the routed board, numbers for notes.md."""
import json, subprocess, collections, sys
from kicad_mcp.tools import authoring
HERE='/home/user/SilkRoute/experiments/authoring_ab_1792/runs_r6/rp2040_min/E_fable'
subprocess.run(['kicad-cli','pcb','drc','--format','json','--severity-all','--schematic-parity','--refill-zones',
                '-o',f'{HERE}/drc.json',f'{HERE}/rp2040_min.kicad_pcb'],capture_output=True)
d=json.load(open(f'{HERE}/drc.json'))
viol=collections.Counter((v['severity'],v['type']) for v in d['violations'])
print('DRC violations by (severity,type):', dict(viol))
print('errors', sum(1 for v in d['violations'] if v['severity']=='error'), 'warnings', sum(1 for v in d['violations'] if v['severity']=='warning'))
print('unconnected', len(d['unconnected_items']), 'parity', len(d['schematic_parity']))
for v in d['unconnected_items'][:20]: print('  UNC', v['description'][:160])
for v in d['violations']:
    if v['severity']=='error': print('  ERR', v['type'], v['description'][:160])
rr=json.load(open(f'{HERE}/rp2040_min.kicad_pcb.route.json'))
print('route', {k: rr.get(k) for k in ('ok','engine_chosen','drc_clean','unconnected_after','unconnected_before','drc_errors_by_type','_wall_s','_waited_for_foreign_fr_s','track_count','via_count')})
print(authoring.render_pcb(f'{HERE}/rp2040_min.kicad_pcb', f'{HERE}/renders/final_pcb.png', dpi=300, crop=True, per_layer=True, pour_alpha=0.35, track_check=True))
print(authoring.render_schematic(f'{HERE}/rp2040_min.kicad_sch', f'{HERE}/renders/final_sch.png', dpi=200))
