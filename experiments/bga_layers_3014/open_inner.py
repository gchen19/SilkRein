#!/usr/bin/env python3
"""SR-3014 - control: retype In3 / In4 back to ``signal`` and lay a tracks-not-allowed
keep-out on both over U1's field (box grown 0.6 mm), so a finish may use the inner
layers OUTSIDE the field only.

    python open_inner.py <in.kicad_pcb> <out.kicad_pcb> [dx dy]
"""
import re
import sys
import uuid
from pathlib import Path

dx, dy = (float(v) for v in (sys.argv[3:5] or (0, 0)))
x0, y0, x1, y1 = 157.52 - .6 + dx, 92.5075 - .6 + dy, 169.52 + .6 + dx, 104.5075 + .6 + dy
t = re.sub(r'("In[34]\.Cu" )power\)', r"\1signal)", Path(sys.argv[1]).read_text())
zone = (f'\t(zone\n\t\t(net 0)\n\t\t(net_name "")\n\t\t(layers "In3.Cu" "In4.Cu")\n'
        f'\t\t(uuid "{uuid.uuid4()}")\n\t\t(name "field_3014")\n\t\t(hatch edge 0.5)\n'
        '\t\t(connect_pads (clearance 0))\n\t\t(min_thickness 0.25)\n'
        '\t\t(keepout (tracks not_allowed) (vias allowed) (pads allowed) '
        '(copperpour allowed) (footprints allowed))\n\t\t(fill (thermal_gap 0.5) '
        '(thermal_bridge_width 0.5))\n\t\t(polygon (pts '
        f'(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})))\n\t)\n')
i = t.rstrip().rfind(")")
Path(sys.argv[2]).parent.mkdir(parents=True, exist_ok=True)
Path(sys.argv[2]).write_text(t[:i] + zone + t[i:])
