"""Counts from the transcripts, no model. usage: process.py RUNS"""
import json, re, sys, collections
from pathlib import Path
C = collections.defaultdict(collections.Counter); names = collections.defaultdict(collections.Counter)
for d in sorted(Path(sys.argv[1]).iterdir()):
    if not (d / "meta.json").exists(): continue
    m = json.loads((d / "meta.json").read_text()); a = m["arm"]; c = C[a]; c["runs"] += 1
    ev = [json.loads(l) for l in (d / "t.jsonl").open() if l.startswith("{")]
    res = {q["tool_use_id"]: (q["content"] if isinstance(q["content"], str) else "".join(z.get("text", "") for z in q["content"] or []))
           for e in ev if e.get("type") == "user" and isinstance(e["message"]["content"], list) for q in e["message"]["content"] if q.get("type") == "tool_result"}
    f = collections.Counter()
    for e in ev:
        if e.get("type") != "assistant": continue
        for q in e["message"]["content"]:
            if q.get("type") != "tool_use": continue
            cmd = q["input"].get("command", "") if q["name"] == "Bash" else ""; out = res.get(q["id"], "")
            if q["name"] == "ToolSearch": f["toolsearch"] += 1
            for t in ([q["name"][15:]] if q["name"].startswith("mcp__") else re.findall(r"\bsilkrein ([a-z_]+)", cmd)): names[a][t] += 1
            if "kipy" in out: f["live_only_failure"] = 1
            if re.search(r"\brm\b[^\n;&|]*(erc|drc)[^\n;&|]*json|\brm\b[^\n;&|]*kicad_prl", cmd): f["deleted_reports"] = 1
            if re.search(r"\bcp -[ra]+\b[^\n;&|]*project", cmd): f["copied_project"] = 1
            if re.search(r"re\.(findall|finditer|search)|sexp", cmd) and "kicad_pcb" in cmd: f["own_board_parser"] = 1
            if "kicad-cli" in cmd: f["kicad_cli_direct"] = 1
            if '"internal"' in out or "undeclared_argument" in out or "validation error" in out: f["refused_or_internal"] += 1
    c.update(f)
for a in C: print(a, dict(C[a]), "\n   ", names[a].most_common(14))
