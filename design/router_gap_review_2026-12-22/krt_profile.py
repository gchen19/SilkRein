# run KRT's route.py under cProfile; report own time inside the rust core
import cProfile,pstats,sys,runpy,atexit,os,json,time
out=os.environ['KRT_PROF']; pr=cProfile.Profile(); T=time.perf_counter()
def dump():
    pr.disable(); st=pstats.Stats(pr); tot=st.total_tt; rust=0; top=[]
    for (f,l,n),(cc,nc,tt,ct,_) in st.stats.items():
        if f=='~' and ('grid_router' in n or 'GridRouter' in n or 'GridObstacle' in n or 'VisualRouter' in n): rust+=tt; top.append((round(tt,2),nc,n))
    allt=sorted(((round(tt,2),nc,f"{os.path.basename(f)}:{n}") for (f,l,n),(cc,nc,tt,ct,_) in st.stats.items()),reverse=True)[:14]
    json.dump(dict(total=tot,wall=time.perf_counter()-T,rust=rust,rust_top=sorted(top,reverse=True)[:8],top=allt),open(out,'w'),indent=0)
atexit.register(dump)
sys.argv=sys.argv[1:]; sys.path.insert(0,os.path.dirname(sys.argv[0])); pr.enable(); runpy.run_path(sys.argv[0],run_name='__main__')
