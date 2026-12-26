"""Raw stdio session. usage: wire.py REPO PROJECT_DIR"""
import json, subprocess, sys, time, threading, queue
repo, w = sys.argv[1], sys.argv[2]
t0=time.time()
p = subprocess.Popen([f"{repo}/kicad_mcp/.venv/bin/silkrein"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
q = queue.Queue(); threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()
def send(raw): p.stdin.write(raw + "\n"); p.stdin.flush()
def get(i, to=30):
    end = time.time() + to
    while time.time() < end:
        try: m = json.loads(q.get(timeout=end - time.time()))
        except queue.Empty: return None
        if m.get("id") == i: return m
send(json.dumps({"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"t","version":"0"}}}))
r = get(0); print("init s", round(time.time()-t0,1), r["result"]["serverInfo"]); send('{"jsonrpc":"2.0","method":"notifications/initialized"}')
def call(i, name, args, to=30):
    send(json.dumps({"jsonrpc":"2.0","id":i,"method":"tools/call","params":{"name":name,"arguments":args}})); m = get(i, to)
    if m is None: print(name, "NO ANSWER"); return
    res = m.get("result", {}); print(name, "| isError:", res.get("isError"), "| structured:", "structuredContent" in res, "|", (res.get("content") or [{}])[0].get("text", str(m.get("error")))[:170].replace("\n"," "))
call(1,"verify",{"project_path":"/nope.kicad_pro"}); call(2,"verify",{"projct_path":"x"}); call(3,"verify",{}); call(4,"verfy",{})
call(5,"validate_against_fab",{"routed_pcb":w+"/garb.kicad_pcb","fab_profile":"jlcpcb_2layer"}); call(6,"validate_against_fab",{"routed_pcb":w+"/garb.kicad_pcb","fab_profile":"jlcpbc"})
send("this is not json"); send('{"jsonrpc":"2.0","id":7}'); send('{"jsonrpc":"2.0","id":8,"method":"tools/call","params":{"name":"verify","arguments":"str"}}'); print("bad params ->", str(get(8,5))[:200])
call(9,"kicad_version",{})
send(json.dumps({"jsonrpc":"2.0","id":10,"method":"tools/list"})); m=get(10); print("tools/list bytes", len(json.dumps(m)), "annotations on", sum(bool(t.get("annotations")) for t in m["result"]["tools"]), "outputSchema on", sum(bool(t.get("outputSchema")) for t in m["result"]["tools"]), "of", len(m["result"]["tools"]))
p.stdin.close(); print("exit on EOF:", p.wait(10))
