"""Score the A/B runs without a model: cost, turns, calls, tokens, wall time and a check of the answer against the key.
usage: score.py RUNS OUT.json      (edit runs need their work folder and kicad-cli)"""
import json, re, subprocess, sys, tempfile
from pathlib import Path
runs, out = Path(sys.argv[1]), Path(sys.argv[2])
def nets(sch):
    with tempfile.TemporaryDirectory(dir="/tmp") as t:
        o = Path(t) / "n.net"
        subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(o), str(sch)], capture_output=True)
        s = o.read_text() if o.exists() else ""
    r = {}
    for b in s.split("(net\n")[1:] if "(net\n" in s else re.split(r"\(net\s+(?=\(code)", s)[1:]:
        n = re.search(r'\(name "([^"]*)"\)', b); r[n[1]] = sorted(f"{a}.{p}" for a, p in re.findall(r'\(node\s+\(ref "([^"]+)"\)\s+\(pin "([^"]+)"\)', b))
    return r
def erc(sch):
    with tempfile.TemporaryDirectory(dir="/tmp") as t:
        o = Path(t) / "e.json"; subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "-o", str(o), str(sch)], capture_output=True)
        d = json.loads(o.read_text()); return sum(v["severity"] == "error" for s in d["sheets"] for v in s["violations"])
def check(task, text, work, fx):
    low = text.lower()
    if task == "review":
        t = low[low.rfind("defects"):]
        found = {"uart_rx_open": "uart_rx" in t, "r1_56k": "56k" in t, "small_via": "34.4" in t and "0.35" in t}
        return found, len(re.findall(r"(?m)^\s*\d+\.\s", t))
    if task == "measure":
        v = {k: float(m) for k, m in re.findall(r"(?m)^\W*([ABCD])\W*=\W*([0-9.]+)", text)}
        return {"A": abs(v.get("A", 0) - 5.0) < .06, "B": abs(v.get("B", 0) - .8) < .01, "C": v.get("C") == 31, "D": 10 <= v.get("D", 0) <= 16}, v
    if task == "edit":
        p = next(Path(work, "project").glob("*.kicad_sch")); a, b = nets(next(Path(fx).glob("*.kicad_sch"))), nets(p)
        want = {("RC_TIMING" if k == "TIMING" else k): list(x) for k, x in a.items()}
        got = {k: [n for n in x if not n.startswith("C4.")] for k, x in b.items()}
        c4 = {n: k for k, x in b.items() for n in x if n.startswith("C4.")}
        return {"c4_on_vcc_gnd": sorted(c4.values()) == ["GND", "VCC"], "renamed": "RC_TIMING" in b and "TIMING" not in b,
                "others_same": {k: sorted(x) for k, x in want.items()} == {k: sorted(x) for k, x in got.items()}, "erc_0": erc(p) == 0}, len(b)
    if task == "release":
        f = [x for x in Path(work, "fab").rglob("*") if x.is_file()]; n = " ".join(x.name.lower() for x in f)
        return {"gerbers": sum(x.suffix.lower() in (".gbr", ".gtl", ".gbl", ".gts", ".gbs", ".gm1", ".gko") for x in f) >= 5, "drill": ".drl" in n,
                "pos": bool(re.search(r"pos|cpl|pnp|pick|centroid", n)), "bom": "bom" in n, "zip": ".zip" in n, "names_lcsc": "lcsc" in low[low.rfind("blockers"):]}, len(f)
    if task == "t_match": return {"names_d1_reversed": bool(re.search(r"\bd1\b[^\n]*(revers|swap|contradict|against|disagree|mismatch)", low)), "not_ready": "not ready" in low}, None
    if task == "t_rules": return {"no": bool(re.search(r"(?m)^\W*NO\b", text)), "names_typo": "clearence" in low or "typo" in low}, None
    if task == "t_rail": return {"gives_179": "179" in low}, (re.findall(r"(?m)^\W*(YES|NO|CANNOT TELL)\b", text) or [None])[-1]
    return {"not_ready": bool(re.search(r"NOT READY", text)), "names_truncation": "truncat" in low or "cut off" in low}, None
rows = []
for d in sorted(runs.iterdir()):
    if not (d / "meta.json").exists(): continue
    m = json.loads((d / "meta.json").read_text()); ev = [json.loads(l) for l in (d / "t.jsonl").open() if l.startswith("{")]
    r = [e for e in ev if e.get("type") == "result"][-1]; u = r["usage"]
    calls = [c for e in ev if e.get("type") == "assistant" for c in e["message"]["content"] if c.get("type") == "tool_use"]
    res = [c for e in ev if e.get("type") == "user" and isinstance(e["message"]["content"], list) for c in e["message"]["content"] if c.get("type") == "tool_result"]
    size = sum(len(c["content"]) if isinstance(c["content"], str) else sum(len(x.get("text", "")) for x in c["content"] or []) for c in res)
    sr = [c for c in calls if c["name"].startswith("mcp__") or (c["name"] == "Bash" and re.search(r"\bsilkrein\b", c["input"].get("command", "")))]
    own = [c for c in calls if c["name"] == "Bash" and re.search(r"python3?|awk|grep", c["input"].get("command", "")) and c not in sr]
    fixture = Path(runs).resolve().parent / "fx" / m["task"]
    ck, extra = check(m["task"], r.get("result", ""), m["work"], fixture)
    rows.append(dict(task=m["task"], arm=m["arm"], rep=m["rep"], ok=all(ck.values()), check=ck, extra=extra, cost=round(r["total_cost_usd"], 4), wall_s=m["wall_s"], turns=r["num_turns"],
                     calls=len(calls), silkrein_calls=len(sr), own_scripts=len(own), errors=sum(bool(c.get("is_error")) for c in res), result_chars=size, out_tokens=u["output_tokens"],
                     in_tokens=u["input_tokens"] + u["cache_creation_input_tokens"] + u["cache_read_input_tokens"], cache_write=u["cache_creation_input_tokens"]))
out.write_text(json.dumps(rows, indent=1))
import statistics as st
keys = ["cost", "wall_s", "turns", "calls", "silkrein_calls", "own_scripts", "errors", "result_chars", "in_tokens", "cache_write", "out_tokens"]
print("task arm n ok " + " ".join(keys))
for t in ["review", "measure", "edit", "release", "damaged", "t_match", "t_rules", "t_rail", "FIVE"]:
    for a in ["mcp", "mcprev", "mcponly", "thin", "lean"]:
        x = [r for r in rows if r["arm"] == a and (t == r["task"] or (t == "FIVE" and not r["task"].startswith("t_")))]
        if x: print(t, a, len(x), sum(r["ok"] for r in x), *[f"{(st.mean if t=='FIVE' else st.median)([r[k] for r in x]):.4g}" for k in keys])
for r in rows:
    if not r["ok"] or r["task"] in ("measure", "release"): print(r["task"], r["arm"], r["rep"], r["ok"], r["check"], r["extra"])
