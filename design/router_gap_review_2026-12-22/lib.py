"""Knob-sensitivity harness: product backends, product derived rules, bench grade."""
import json, os, shutil, sys, time, hashlib, contextlib, traceback
from pathlib import Path
REPO=Path(__file__).resolve().parents[2]; ST=Path(os.environ['STUDY_DIR'])  # work dir: boards, rows, Trouting copy
for p in (REPO/'kicad_mcp', REPO/'kicad_mcp/scripts', REPO/'kicad_mcp/tests'): sys.path.insert(0,str(p))
os.environ.setdefault('SILKROUTE_FR_PASS_CAPS','off'); os.environ.setdefault('FREEROUTING_JAVA','/usr/lib/jvm/java-25-openjdk-amd64/bin/java')
import router_bench as rb
from kicad_mcp.cli import KiCadCli
from silkroute.route.autorouter import derived_rules as dr
from silkroute.route import intent_krt
from silkroute.route.autorouter.routability import KiCadRoutingToolsBackend
from silkroute.route.autorouter import routability_backend as rback
from silkroute.route.autorouter import FreeroutingJarBackend, autoroute
from silkroute.route.autorouter.base import get_backend
WORK=ST/'work'
D3=Path.home()/'.cache/silkroute/pcbench/kicad10'
def board_src(b):
    if b=='x:solar_charger': return REPO/'solar_charger/solar_charger.kicad_pcb'
    if b.startswith('x:'): return ST/'x'/b[2:]/'board.kicad_pcb'
    return (ST/'ml'/b[3:]/'board.kicad_pcb') if b.startswith('ml:') else D3/b[3:]/'board.kicad_pcb'
def bdir(b): return WORK/hashlib.md5(b.encode()).hexdigest()[:10]
def prep(b):
    d=bdir(b); cj=d/'ctx.json'
    if cj.exists(): c=json.loads(cj.read_text()); c['pre']=Path(c['pre']); return c
    cli=KiCadCli(); ctx=rb._build_pre_fixture(b,WORK,cli,reuse=False,src=board_src(b),bdir=d)
    (d/'st').mkdir(exist_ok=True); st=d/'st/pre.kicad_pcb'; rules=dr.stage(ctx['pre'],st)
    c=dict(pre=str(ctx['pre']),baseline=ctx['baseline'],recipe=None,route_nets=None,circuit=None,n_pad_rules=len(rules.pad_rules),n_via=len(rules.via_classes),reference=rb._drc_census(cli,board_src(b),board_src(b)))
    cj.write_text(json.dumps(c)); c['pre']=Path(c['pre']); return c
def job(j):
    """j: board, engine, tag, opts, flags, timeout"""
    b=j['board']; ctx=prep(b); d=bdir(b); st=d/'st/pre.kicad_pcb'
    w=d/('r_'+hashlib.md5(json.dumps([j['engine'],j['tag'],j.get('rep',0)]).encode()).hexdigest()[:10]); shutil.rmtree(w,ignore_errors=True); w.mkdir(parents=True)
    if j.get('rules'):
        s2=w/'st'; s2.mkdir(); shutil.copy(st,s2/st.name); pro=json.loads(st.with_suffix('.kicad_pro').read_text()); R=j['rules']; m=pro['board']['design_settings']['rules']
        for c in pro['net_settings']['classes']:
            if 'clearance' in c: c['clearance']=round(c['clearance']*R.get('kclr',1)+R.get('dclr',0),5)
            if 'track_width' in c:
                if R.get('width')=='min': c['track_width']=max(m.get('min_track_width') or 0, 0.6*c['track_width'], 0.1)
                c['track_width']=round(c['track_width']*R.get('kwid',1),5)
            if R.get('via')=='min' and c.get('via_diameter'):
                dr_=max(m.get('min_through_hole_diameter') or 0.2,0.2); rg=max(m.get('min_via_annular_width') or 0.1,0.1)
                dia=max(m.get('min_via_diameter') or 0,dr_+2*rg)
                if dia<c['via_diameter']: c['via_drill']=round(min(c['via_drill'],dr_),4); c['via_diameter']=round(max(dia,c['via_drill']+2*rg),4)
        st=s2/st.name; st.with_suffix('.kicad_pro').write_text(json.dumps(pro))
    out=w/'routed.kicad_pcb'; shutil.copy(st.with_suffix('.kicad_pro'),out.with_suffix('.kicad_pro'))
    row=dict(board=b,engine=j['engine'],tag=j['tag'],rep=j.get('rep',0)); t0=time.time(); cpu0=os.times()
    try:
        e=j['engine']; o=dict(j.get('opts') or {}); fl=list(j.get('flags') or []); to=j.get('timeout',240)
        if e=='krt':
            opts={'grid_step':0.05,'max_ripup':8,'checkpoint_stop':True,'refill':False,**o}
            orig=intent_krt.krt_route_args
            intent_krt.krt_route_args=lambda p,n,s:{'flags':fl,'nets':None,'env':{},'applied':[],'ignored':[]}
            try: r=KiCadRoutingToolsBackend().route_pcb(st,out,options=opts,timeout_s=to)
            finally: intent_krt.krt_route_args=orig
            row.update(ok=bool(r.ok),reason=r.reason); (w/'log').write_text(r.log or '')
        elif e=='fr':
            r=autoroute(st,FreeroutingJarBackend(),options={'threads':1,'passes':25,**o,'extra':fl},timeout_s=to,out_pcb=out,verify=False,**(j.get('fr_kw') or {}))
            row.update(ok=bool(r.get('ok')),reason=r.get('reason') or r.get('stage')); (w/'log').write_text(str((r.get('backend_result') or {}).get('log'))[-6000:])
            row['argv']=(r.get('backend_result') or {}).get('stats',{}).get('argv')
        else:
            for k in ('TR_SETUP','TR_OPT'): os.environ.pop(k,None)
            os.environ['TROUTING']=str(ST/'trw/trouting.py'); os.environ.update(j.get('env') or {})
            if e=='gridless' and j.get('toml') is not None: (st.parent/f"{w.name}.toml").write_text(j['toml']); fl+=['-c',str(st.parent/f"{w.name}.toml")]
            r=get_backend(e).route_pcb(st,out,options={**o,'extra_args':fl},timeout_s=to)
            row.update(ok=bool(r.ok),reason=r.reason); (w/'log').write_text(r.log or '')
        row['route_secs']=round(time.time()-t0,1); c1=os.times(); row['cpu_secs']=round(c1.children_user+c1.children_system-cpu0.children_user-cpu0.children_system,1)
        if out.exists() and row['ok']:
            rules=dr.derive(ctx['pre'].read_text(errors='replace'),json.loads(ctx['pre'].with_suffix('.kicad_pro').read_text()))[1]
            t,_=dr.restore_pad_clearances(out.read_text(errors='replace'),rules); out.write_text(t)
            shutil.copy(ctx['pre'].with_suffix('.kicad_pro'),out.with_suffix('.kicad_pro'))
            t1=time.time(); g=rb.grade(out,ctx,KiCadCli()); row['grade_secs']=round(time.time()-t1,1)
            row.update({k:g[k] for k in ('unconnected','net_new_errors','drc_kinds','vias','track_mm')})
            from silkroute.route.autorouter.plane_layers import detect_plane_layers, plane_layer_report
            row['plane_segs']=(plane_layer_report(detect_plane_layers(ctx['pre']),ctx['pre'],out,allow_routing=False,restricted=False,unrestricted_reason='') or {}).get('signal_segments_on_plane_layers')
        else: row['ok']=False
    except Exception as ex:
        row.update(ok=False,reason=f'{type(ex).__name__}: {ex}'[:300],tb=traceback.format_exc()[-600:],route_secs=round(time.time()-t0,1))
    return row
def run(jobs,out,procs=3):
    import multiprocessing as mp
    out=Path(out); done=set()
    if out.exists(): done={(r['board'],r['engine'],r['tag'],r['rep']) for r in map(json.loads,out.read_text().splitlines())}
    todo=[j for j in jobs if (j['board'],j['engine'],j['tag'],j.get('rep',0)) not in done]
    print(len(todo),'jobs',flush=True); t0=time.time()
    with mp.get_context('spawn').Pool(procs,maxtasksperchild=8) as p, out.open('a') as f:
        for i,r in enumerate(p.imap_unordered(job,todo)):
            f.write(json.dumps(r)+'\n'); f.flush()
            if i%10==0: print(i,round(time.time()-t0),r['board'][:30],r['engine'],r['tag'],r.get('ok'),r.get('unconnected'),r.get('net_new_errors'),r.get('route_secs'),flush=True)
