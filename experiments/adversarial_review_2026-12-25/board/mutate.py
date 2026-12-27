#!/usr/bin/env python3
"""mutate.py SRC_PROJECT_DIR DST_DIR MUTATION  -- copy a KiCad project and plant ONE defect in the board."""
import re, shutil, sys, json, uuid
from pathlib import Path
def blocks(txt):
    """top-level items of the .kicad_pcb as (start,end) spans of tab-indented blocks"""
    return [(m.start(), m.end()) for m in re.finditer(r'(?ms)^\t\((\w+).*?^\t\)\n|^\t\([^\n]*\)\n', txt)]
def items(txt, tag): return [txt[a:b] for a,b in blocks(txt) if re.match(r'\t\(%s\b' % tag, txt[a:b])]
def fp(txt, ref): return next(b for b in items(txt,'footprint') if f'"Reference" "{ref}"' in b)
def newids(b): return re.sub(r'\(uuid "[^"]+"\)', lambda m:f'(uuid "{uuid.uuid4()}")', b)
def rename_nets(t, a, b): return t.replace(f'"{a}"','"@@"').replace(f'"{b}"',f'"{a}"').replace('"@@"',f'"{b}"')
def swap_pads(t, ref, p, q):
    f=fp(t,ref); g=re.sub(r'\(pad "(%s|%s)"'%(p,q), lambda m:'(pad "%s"'%(q if m[1]==p else p), f); return t.replace(f,g)
def swap_nets(t,a,b): return re.sub(r'\(net "(%s|%s)"\)'%(re.escape(a),re.escape(b)), lambda m:'(net "%s")'%(b if m[1]==a else a), t)
def seg(t,net): return next(s for s in items(t,'segment') if f'(net "{net}")' in s)
def addend(t,s): i=t.rstrip().rfind(')'); return t[:i]+s+')\n'
M={}
def m(f): M[f.__name__]=f; return f
@m
def none(t,a): return t
@m
def seg_del(t,a): s=seg(t,a['net']); return t.replace(s,'')
@m
def via_del(t,a): return t.replace(items(t,'via')[-1],'')
@m
def swap_two_nets(t,a): return swap_nets(t,*a['swap'])           # board self-consistent, two signals crossed
@m
def polarity(t,a): return swap_pads(t,a['pol'],'1','2')           # pad numbers exchanged, copper unchanged = part reversed
@m
def value_changed(t,a): f=fp(t,a['r']); return t.replace(f,re.sub(r'(\(property "Value" )"[^"]*"',r'\1"999k"',f))
@m
def footprint_swapped(t,a): f=fp(t,a['r']); return t.replace(f,re.sub(r'\(footprint "[^"]+"','(footprint "Resistor_SMD:R_1206_3216Metric"',f,1))
@m
def part_missing(t,a): return t.replace(fp(t,a['c']),'')
@m
def part_extra(t,a):
    f=newids(fp(t,a['c'])); f=f.replace(f'"Reference" "{a["c"]}"','"Reference" "C99"'); f=re.sub(r'\n\t\t\(at [^)]*\)','\n\t\t(at %s)'%a['free'],f,1); f=re.sub(r'\n\t\t\t\(net "[^"]+"\)','',f); f=re.sub(r'\n\t\t\((path|sheetname|sheetfile) [^\n]*','',f); return addend(t,f)
@m
def pin1_mark_removed(t,a):
    f=fp(t,a['u']); g=re.sub(r'(?ms)^\t\t\(fp_\w+.*?^\t\t\)\n',lambda m:'' if 'SilkS' in m[0] else m[0],f); return t.replace(f,g)
@m
def zone_removed(t,a):
    for z in items(t,'zone'): t=t.replace(z,'')
    return t
@m
def zone_unfilled(t,a): return re.sub(r'(?ms)^\t\t\(filled_polygon.*?^\t\t\)\n','',t)
@m
def zone_stale(t,a):    # part + tracks unchanged, a foreign via is dropped through the stored fill
    return addend(t,f'\t(via\n\t\t(at {a["free"].split()[0]} {a["free"].split()[1]})\n\t\t(size 0.6)\n\t\t(drill 0.3)\n\t\t(layers "F.Cu" "B.Cu")\n\t\t(net "{a["net"]}")\n\t\t(uuid "{uuid.uuid4()}")\n\t)\n')
@m
def edge_track(t,a):
    x,y=a['edge']; return addend(t,f'\t(segment\n\t\t(start {x} {y})\n\t\t(end {x} {y+3})\n\t\t(width 0.2)\n\t\t(layer "F.Cu")\n\t\t(net "GND")\n\t\t(uuid "{uuid.uuid4()}")\n\t)\n')
@m
def outline_removed(t,a): return re.sub(r'(?ms)^\t\(gr_\w+.*?^\t\)\n',lambda m:'' if 'Edge.Cuts' in m[0] else m[0],t)
@m
def outline_second(t,a): return addend(t,f'\t(gr_rect\n\t\t(start 200 10)\n\t\t(end 220 30)\n\t\t(stroke\n\t\t\t(width 0.1)\n\t\t\t(type default)\n\t\t)\n\t\t(fill no)\n\t\t(layer "Edge.Cuts")\n\t\t(uuid "{uuid.uuid4()}")\n\t)\n')
@m
def slot_through_track(t,a):
    s=seg(t,a['net']); x,y=[(float(p)+float(q))/2 for p,q in zip(re.search(r'start (\S+) ([^)]+)',s).groups(),re.search(r'end (\S+) ([^)]+)',s).groups())]
    return addend(t,f'\t(gr_circle\n\t\t(center {x} {y})\n\t\t(end {x+.5} {y})\n\t\t(stroke\n\t\t\t(width 0.1)\n\t\t\t(type default)\n\t\t)\n\t\t(fill no)\n\t\t(layer "Edge.Cuts")\n\t\t(uuid "{uuid.uuid4()}")\n\t)\n')
@m
def mask_bridge(t,a): f=fp(t,a['u']); return t.replace(f,f.replace('\t\t(attr smd','\t\t(solder_mask_margin 0.4)\n\t\t(attr smd',1))
@m
def mask_missing(t,a): f=fp(t,a['u']); return t.replace(f,re.sub(r' "F\.Mask"','',f))
@m
def paste_missing(t,a): f=fp(t,a['u']); return t.replace(f,re.sub(r' "F\.Paste"','',f))
@m
def wrong_side(t,a):
    f=fp(t,a['r']); return t.replace(f,f.replace('"F.','"B.'))
@m
def moved_part(t,a):
    f=fp(t,a['r']); g=re.sub(r'\n\t\t\(at (\S+) (\S+?)([ )])',lambda m:'\n\t\t(at %g %s%s'%(float(m[1])+.05,m[2],m[3]),f,1); return t.replace(f,g)
@m
def track_narrow(t,a): s=seg(t,a['net']); return t.replace(s,re.sub(r'\(width [^)]+\)','(width 0.05)',s))
@m
def dup_ref(t,a): f=fp(t,a['c']); return t.replace(f,f.replace(f'"Reference" "{a["c"]}"',f'"Reference" "{a["r"]}"'))
A={'mcu_blink':dict(net='SWDIO',swap=('SWDIO','SWCLK'),pol='D1',r='R1',c='C5',u='U1',free='32 20',edge=(0.05,10)),
   'buck_5v':dict(net='FB',swap=('FB','BOOT'),pol='C1',r='R1',c='C2',u='U1',free='35 35',edge=(0.05,10))}
if __name__=='__main__':
    src,dst,name=sys.argv[1:4]; shutil.rmtree(dst,ignore_errors=True); shutil.copytree(src,dst)
    for g in ('*.drc.json','*.erc.json'):
        for p in Path(dst).glob(g): p.unlink()
    p=next(Path(dst).glob('*.kicad_pcb')); t=p.read_text(); a=A[p.stem]
    n=M[name](t,a); assert n!=t or name=='none', 'mutation changed nothing'; p.write_text(n)
