import re,sys
t=open('build/jetson_agx_thor_baseboard_csi_blk0.kicad_sch').read()
# placed symbols
for m in re.finditer(r'\n\t\(symbol\s*\(lib_id "([^"]+)"\)\s*\(at ([-\d.]+) ([-\d.]+) (\d+)\)(.*?)\(property "Reference" "([^"]+)"',t,re.S):
    mir = re.search(r'\(mirror (\w)\)',m.group(5))
    print('SYM',m.group(6),m.group(1).split(':')[1],m.group(2),m.group(3),'rot',m.group(4),'mir',mir.group(1) if mir else '')
for m in re.finditer(r'\((label|global_label|hierarchical_label) "([^"]+)"\s*(?:\(shape \w+\)\s*)?\(at ([-\d.]+) ([-\d.]+) (\d+)\)',t):
    print('LBL',m.group(1),m.group(2),m.group(3),m.group(4),m.group(5))
n=len(re.findall(r'\(wire\s',t)); print('wires',n)
if len(sys.argv)>1:
  for m in re.finditer(r'\(wire\s*\(pts\s*\(xy ([-\d.]+) ([-\d.]+)\)\s*\(xy ([-\d.]+) ([-\d.]+)\)',t): print('W',m.groups())
