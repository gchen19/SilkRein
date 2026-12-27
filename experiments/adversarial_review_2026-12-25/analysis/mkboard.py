"""Tiny synthetic boards with closed-form ground truth.  usage: mkboard.py OUT_DIR"""
import sys, os, json, subprocess, uuid
U=lambda: str(uuid.uuid4())
def stack(n, cu=0.035, h=0.2, er=4.4, mask=False, cu_in=None, core=1.0):
    s='(stackup '
    if mask: s+='(layer "F.Mask" (type "Top Solder Mask") (thickness 0.015) (epsilon_r 3.5)) '
    names=["F.Cu"]+[f"In{i}.Cu" for i in range(1,n-1)]+["B.Cu"]
    for i,l in enumerate(names):
        t = cu if i in (0,n-1) or cu_in is None else cu_in
        s+=f'(layer "{l}" (type "copper") (thickness {t})) '
        if i<n-1:
            hh = h if (n==2 or i in(0,n-2)) else core
            s+=f'(layer "dielectric {i+1}" (type "{"prepreg" if i%2==0 and n>2 else "core"}") (thickness {hh}) (material "FR4") (epsilon_r {er}) (loss_tangent 0.02)) '
    return s+')'
def seg(x1,y1,x2,y2,w,net,layer="F.Cu"): return f'(segment (start {x1} {y1}) (end {x2} {y2}) (width {w}) (layer "{layer}") (net {net}) (uuid "{U()}"))'
def via(x,y,net,size=0.6,drill=0.3): return f'(via (at {x} {y}) (size {size}) (drill {drill}) (layers "F.Cu" "B.Cu") (net {net}) (uuid "{U()}"))'
def fp(ref,x,y,pads,layer="F.Cu",val="X"):
    s=f'(footprint "t:{ref}" (layer "{layer}") (uuid "{U()}") (at {x} {y}) (property "Reference" "{ref}" (at 0 -2 0) (layer "F.SilkS") (uuid "{U()}") (effects (font (size 1 1)))) (property "Value" "{val}" (at 0 2 0) (layer "F.Fab") (uuid "{U()}") (effects (font (size 1 1)))) (attr smd) '
    for p in pads:
        n,px,py,w,h,net,nn=p[:7]; ly=p[7] if len(p)>7 else layer
        s+=f'(pad "{n}" smd rect (at {px} {py}) (size {w} {h}) (layers "{ly}") (net {net} "{nn}") (uuid "{U()}")) '
    return s+')'
def zone(net,name,layer,poly,clr=0.2,prio=0):
    pts=" ".join(f"(xy {a} {b})" for a,b in poly)
    return f'(zone (net {net}) (net_name "{name}") (layer "{layer}") (uuid "{U()}") (hatch edge 0.5) (priority {prio}) (connect_pads yes (clearance {clr})) (min_thickness 0.2) (fill yes (thermal_gap 0.3) (thermal_bridge_width 0.4)) (polygon (pts {pts})))'
def board(path,nets,items,n=2,W=60,H=40,stk=None,refill=False):
    names=["F.Cu"]+[f"In{i}.Cu" for i in range(1,n-1)]+["B.Cu"]
    ids={"F.Cu":0,"B.Cu":2}; ids.update({f"In{i}.Cu":2+2*i for i in range(1,n-1)})
    ly=" ".join(f'({ids[l]} "{l}" signal)' for l in names)+' (5 "F.SilkS" user "F.Silkscreen") (7 "B.SilkS" user "B.Silkscreen") (1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user) (31 "F.CrtYd" user) (35 "F.Fab" user)'
    s=f'(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0") (general (thickness 1.6) (legacy_teardrops no)) (paper "A4") (layers {ly}) (setup {stk if stk is not None else stack(n)} (pad_to_mask_clearance 0))\n'
    s+='(net 0 "")\n'+"\n".join(f'(net {i+1} "{x}")' for i,x in enumerate(nets))+"\n"
    s+="\n".join(items)
    s+=f'\n(gr_rect (start 0 0) (end {W} {H}) (stroke (width 0.05) (type default)) (fill no) (layer "Edge.Cuts") (uuid "{U()}")))\n'
    open(path,"w").write(s)
    pro=path[:-10]+".kicad_pro"
    json.dump({"board":{"design_settings":{"rules":{"min_clearance":0.1,"min_track_width":0.1}}},"meta":{"filename":os.path.basename(pro),"version":3},"net_settings":{"classes":[{"name":"Default","clearance":0.15,"track_width":0.2,"via_diameter":0.6,"via_drill":0.3,"diff_pair_gap":0.2,"diff_pair_width":0.2}]}},open(pro,"w"))
    if refill:
        r=subprocess.run(["kicad-cli","pcb","drc","--refill-zones","--save-board","--format","json","-o",path+".drc.json",path],capture_output=True,text=True)
        if r.returncode: print(path,r.stdout,r.stderr)
