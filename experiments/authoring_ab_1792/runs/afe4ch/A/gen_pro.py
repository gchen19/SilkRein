import json
d = json.load(open('../ref/ecc83/ecc83-pp.kicad_pro'))
ds = d['board']['design_settings']
ds['rules'].update({"min_clearance": 0.15, "min_track_width": 0.15, "min_via_diameter": 0.5,
    "min_through_hole_diameter": 0.3, "min_copper_edge_clearance": 0.3, "min_hole_clearance": 0.25,
    "min_silk_clearance": 0.0, "min_via_annular_width": 0.1})
ds['defaults']['board_outline_line_width'] = 0.1
ds['defaults']['silk_text_size_h'] = 0.8; ds['defaults']['silk_text_size_v'] = 0.8
ds['defaults']['silk_text_thickness'] = 0.12
ds['track_widths'] = [0.0, 0.2, 0.25, 0.4, 0.5, 0.8]
ds['via_dimensions'] = [{"diameter": 0.0, "drill": 0.0}, {"diameter": 0.6, "drill": 0.3}, {"diameter": 0.8, "drill": 0.4}]
d['net_settings']['classes'] = [
  {"name": "Default", "clearance": 0.15, "track_width": 0.25, "via_diameter": 0.6, "via_drill": 0.3,
   "microvia_diameter": 0.3, "microvia_drill": 0.1, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
   "diff_pair_width": 0.2, "bus_width": 12, "wire_width": 6, "line_style": 0, "priority": 2147483647,
   "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"},
  {"name": "Power", "clearance": 0.15, "track_width": 0.5, "via_diameter": 0.8, "via_drill": 0.4,
   "microvia_diameter": 0.3, "microvia_drill": 0.1, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
   "diff_pair_width": 0.2, "bus_width": 12, "wire_width": 6, "line_style": 0, "priority": 0,
   "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"}]
d['net_settings']['netclass_patterns'] = [{"netclass": "Power", "pattern": "+5V"}, {"netclass": "Power", "pattern": "+3V3"}]
d['net_settings']['netclass_assignments'] = None
d['meta']['filename'] = 'afe4ch.kicad_pro'
d['libraries'] = {"pinned_footprint_libs": [], "pinned_symbol_libs": []}
d['sheets'] = [["5b7e3d1a-4c2f-4e8a-9d61-afe400000001", "Root"]]
d['boards'] = []
d.pop('text_variables', None); d['text_variables'] = {}
json.dump(d, open('afe4ch.kicad_pro', 'w'), indent=2)
print("ok")
