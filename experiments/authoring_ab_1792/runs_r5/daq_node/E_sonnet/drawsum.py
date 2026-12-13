import json,sys
r=json.load(open(sys.argv[1]+'/build_result.json'))
print("ok",r.get('ok'),"secs",r.get('build_s'))
d=r.get('draw') or {}
for e in d.get('entries',[]):
    print(e['index'],e['verb'],e['ref'],e['decision'],'|',e['rationale'][:230])
print("DRIFT",json.dumps(d.get('drift'))[:500])
for w in r.get('warnings',[]):
    if w.startswith('draw'): print("WARN",w[:400])
