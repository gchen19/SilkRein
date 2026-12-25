"""Make the assessor's packs. usage: pack.py RUNS OUT SEED
OUT/answers/<id>.md    task text + final answer only; the id says nothing about the arm (blind outcome grading)
OUT/process/<id2>.md   every call with its arguments and the head of its result (the surface shows: cannot be blinded)
OUT.key.json           id -> run, kept outside the pack"""
import json, os, random, re, sys
from pathlib import Path
runs, out, seed = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
src = (Path(__file__).parent / "run.py").read_text(); ns = {}
exec(src[src.index("TASKS = {"):src.index("tasks = sys")], ns)
names = [d.name for d in sorted(runs.iterdir()) if (d / "meta.json").exists()]; rnd = random.Random(seed)
ids = [f"{i:03d}" for i in range(1, len(names) + 1)]; a, b = ids[:], ids[:]; rnd.shuffle(a); rnd.shuffle(b)
(out / "answers").mkdir(parents=True, exist_ok=True); (out / "process").mkdir(exist_ok=True); key = {}
def hide(t): return re.sub(os.environ["AB_WORK"].rstrip("/") + r"/\w+", "/work", t)
for n, x, y in zip(names, a, b):
    ev = [json.loads(l) for l in (runs / n / "t.jsonl").open() if l.startswith("{")]; r = [e for e in ev if e.get("type") == "result"][-1]
    task = json.loads((runs / n / "meta.json").read_text())["task"]
    (out / "answers" / f"{x}.md").write_text(hide(f"# TASK ({task})\n{ns['TASKS'][task]}\n\n# FINAL ANSWER\n{r['result']}\n"))
    L, res = [f"# TASK ({task})"], {}
    for e in ev:
        if e.get("type") == "user" and isinstance(e["message"]["content"], list):
            for c in e["message"]["content"]:
                if c.get("type") == "tool_result":
                    t = c["content"] if isinstance(c["content"], str) else "".join(q.get("text", "[image]") for q in c["content"] or [])
                    res[c["tool_use_id"]] = (len(t), bool(c.get("is_error")), t)
    for e in ev:
        if e.get("type") == "assistant":
            for c in e["message"]["content"]:
                if c.get("type") == "text" and c["text"].strip(): L.append("SAYS: " + c["text"][:300])
                if c.get("type") == "tool_use":
                    z, bad, t = res.get(c["id"], (0, False, "")); L.append(f"CALL {c['name']} {json.dumps(c['input'])[:900]}\n  -> {z} chars{' ERROR' if bad else ''}: {' '.join(t.split())[:350]}")
    (out / "process" / f"{y}.md").write_text(hide("\n".join(L)))
    key[n] = {"answer": x, "process": y}
Path(str(out) + ".key.json").write_text(json.dumps(key, indent=1)); print(len(names), sum(p.stat().st_size for p in (out / "process").iterdir()))
