import json, sys
d = json.load(open('/home/user/.local/opt/AppDir/share/kicad/demos/stickhub/StickHub.kicad_pro'))
sys.path.insert(0, 'gen')
from schlib import U
d['meta']['filename'] = 'rp2040_min.kicad_pro'
d['sheets'] = [[U('root-rp2040_min'), 'Root']]
base = dict(d['net_settings']['classes'][0])
dflt = dict(base, name='Default', track_width=0.2, clearance=0.15, via_diameter=0.6, via_drill=0.3,
            diff_pair_width=0.2, diff_pair_gap=0.15)
pwr = dict(base, name='Power', track_width=0.4, clearance=0.15, via_diameter=0.8, via_drill=0.4, priority=0,
           pcb_color='rgba(0, 0, 0, 0.000)', schematic_color='rgba(0, 0, 0, 0.000)')
usb = dict(base, name='USB', track_width=0.25, clearance=0.15, via_diameter=0.6, via_drill=0.3, priority=1,
           diff_pair_width=0.25, diff_pair_gap=0.15)
d['net_settings']['classes'] = [dflt, pwr, usb]
d['net_settings']['netclass_patterns'] = [
    {'netclass': 'Power', 'pattern': p} for p in ('GND', '+3V3', '+1V1', 'VBUS')] + [
    {'netclass': 'USB', 'pattern': p} for p in ('/USB_*',)]
ds = d['board']['design_settings']
r = ds['rules']
r.update(min_clearance=0.15, min_track_width=0.15, min_via_diameter=0.5, min_through_hole_diameter=0.3,
         min_copper_edge_clearance=0.3, min_hole_to_hole=0.25, min_hole_clearance=0.25, min_silk_clearance=0.0,
         min_via_annular_width=0.1)
sev = ds['rule_severities']
sev.update(courtyards_overlap='error', silk_overlap='warning', silk_over_copper='warning',
           silk_edge_clearance='warning')
ds['track_widths'] = [0.0, 0.2, 0.25, 0.3, 0.4, 0.5, 0.8]
ds['via_dimensions'] = [{'diameter': 0.0, 'drill': 0.0}, {'diameter': 0.6, 'drill': 0.3}, {'diameter': 0.8, 'drill': 0.4}]
ds['diff_pair_dimensions'] = [{'gap': 0.0, 'via_gap': 0.0, 'width': 0.0}]
ds['drc_exclusions'] = []
d['text_variables'] = {}
d['libraries'] = {'pinned_footprint_libs': [], 'pinned_symbol_libs': []}
json.dump(d, open('rp2040_min.kicad_pro', 'w'), indent=2)
print('ok')
