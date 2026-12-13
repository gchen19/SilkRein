import json, sys, time
from kicad_mcp.tools import authoring
HERE = '/home/user/SilkRoute/experiments/authoring_ab_1792/runs_r6/rp2040_min/E_fable'
tag = sys.argv[1]
spec = json.load(open(f'{HERE}/rp2040_min.spec.json'))
t = time.time()
r = authoring.build_project(spec, HERE, 'rp2040_min', auto_split=False, preserve_edits=False,
                            place_board=True, generate_pours=True, pour_thermal=False)
print('wall', round(time.time()-t,1), 'ok', r['ok'], 'build_s', r.get('build_s'), 'runs', r.get('pipeline_runs'))
json.dump(r, open(f'{HERE}/renders/{tag}_build_result.json','w'), indent=1, default=str)
d = r.get('draw') or {}
ents = d.get('entries') or []
for i, e in enumerate(ents):
    dec = e.get('decision'); 
    if dec != 'posed' or e.get('undrawn') or e.get('partial') or e.get('leader_moved') or e.get('order_bound'):
        print(f'[{i}] {dec}: {str(e.get("rationale"))[:300]} | undrawn={e.get("undrawn")} partial={e.get("partial")}')
print('posed', sum(1 for e in ents if e.get('decision')=='posed'), 'of', len(ents))
print('drift', d.get('drift'), 'retracted', d.get('retracted'))
for k in ('lethal_wire_on_pin','lethal_visual_short','lethal_wire_on_body','netlist_partition'):
    v = r.get(k); print(k, json.dumps(v, default=str)[:600])
pl = r.get('placement') or {}
print('placement legal', pl.get('legal'), 'outline', pl.get('outline_bbox'), 'overlaps', pl.get('movable_overlaps'), 'locked', len(pl.get('locked_anchors') or {}))
print('board_score', json.dumps(pl.get('board_score'), default=str)[:1200])
print('WARNINGS'); [print(' -', w[:300]) for w in r['warnings']]
sch = authoring.render_schematic(f'{HERE}/rp2040_min.kicad_sch', f'{HERE}/renders/{tag}_sch.png', dpi=100)
pcb = authoring.render_pcb(f'{HERE}/rp2040_min.kicad_pcb', f'{HERE}/renders/{tag}_pcb.png', dpi=300, crop=True)
print(sch.get('pages'), pcb.get('png_path'))
