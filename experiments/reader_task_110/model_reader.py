"""#110 part C, step 3 — the model reader: Claude reads one rendered sheet and answers ONE question per call.

usage (repo root):
  kicad_mcp/.venv/bin/python experiments/reader_task_110/model_reader.py run --key-file PATH --max-usd N
        [--circuits a,b] [--conditions shipped,soup] [--repeats 3] [--effort low] [--run NAME] [--dry-run]
  kicad_mcp/.venv/bin/python experiments/reader_task_110/model_reader.py report [--run NAME]

Reads STORE/work/sheets.json (build_reader_ballot.py sheets). Every call is fresh: system prompt + the sheet's PNG + one
question, nothing from any other call. The answer comes back as structured output {answer, cant_tell} and is
graded by reader_questions.grade (the human ballot's grader). Calls run in repeat-major order (every condition of
every circuit gets repeat 1 before any gets repeat 2), so a run stopped by the cap is still balanced.

Spend: exact input tokens per prompt from count_tokens (free) before the run; every call is checked against
`--max-usd` BEFORE it is sent, at its worst case (input billed as a cache write, output at max_tokens), and
the running spend is the billed usage of every call already logged in this run (a resumed run counts what it
spent before). The key is read from --key-file inside this process; it is never exported or printed.
No refusal fallback is configured on purpose: a fallback model would be a different reader; a refusal is
logged as a refusal and graded wrong.
"""
from __future__ import annotations

import argparse
import base64
import json
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reader_questions as Q

STORE = Path.home() / "silkroute-eval-data/reader_task_110"
WORK = STORE / "work"
MODEL = "claude-opus-5-5"
PRICE_IN, PRICE_OUT = 4.00 / 1e6, 20.00 / 1e6        # $ per token, first-party list (claude-api skill, 2026-11)
CACHE_WRITE, CACHE_READ = 1.25, 0.10
MAX_TOKENS = 4000
SYSTEM = (
    "You read electronic schematic drawings. You are shown one KiCad schematic, rendered as an image, and "
    "asked one question about it. Answer only from what the drawing shows. In KiCad two pins are connected "
    "when a wire joins them, or when they carry net labels, global labels or power symbols with the same name. "
    "Reference designators (R1, C2, U1, ...) and values are printed beside each part. If the drawing does not "
    "let you tell, set cant_tell to true rather than guess. Answer format: parts as reference designators "
    "separated by commas; a path as reference designators in order; a net as its name; a value as printed.")
SCHEMA = {"type": "object",
          "properties": {"answer": {"type": "string"}, "cant_tell": {"type": "boolean"}},
          "required": ["answer", "cant_tell"], "additionalProperties": False}


def make_client(key_file: str):
    import anthropic
    key = Path(key_file).expanduser().read_text().strip()
    if not key:
        raise SystemExit("the key file is empty")
    return anthropic.Anthropic(api_key=key, max_retries=3)


def content(png: Path, text: str) -> list:
    data = base64.standard_b64encode(png.read_bytes()).decode()
    return [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data},
             "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": text}]


def billed(u: dict) -> float:
    return (u.get("input_tokens", 0) * PRICE_IN + u.get("cache_creation_input_tokens", 0) * PRICE_IN * CACHE_WRITE
            + u.get("cache_read_input_tokens", 0) * PRICE_IN * CACHE_READ + u.get("output_tokens", 0) * PRICE_OUT)


def worst(in_tokens: int) -> float:
    return in_tokens * PRICE_IN * CACHE_WRITE + MAX_TOKENS * PRICE_OUT


def tasks(doc: dict, circuits: list, conditions: list, repeats: int) -> list:
    out = []
    for rep in range(1, repeats + 1):
        for fx in circuits:
            for c in conditions:
                for q in doc["circuits"][fx]["questions"]:
                    out.append((rep, fx, c, q))
    return out


def run_dir(name: str) -> Path:
    d = STORE / "model_reader" / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_log(path: Path) -> list:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []


def cmd_run(a):
    doc = json.loads((WORK / "sheets.json").read_text())
    circuits = a.circuits.split(",") if a.circuits else sorted(doc["circuits"])
    conditions = a.conditions.split(",")
    todo = tasks(doc, circuits, conditions, a.repeats)
    d = run_dir(a.run)
    log_path = d / "calls.jsonl"
    log = load_log(log_path)
    done = {(r["rep"], r["circuit"], r["condition"], r["qid"]) for r in log}
    spent = sum(r["usd"] for r in log)
    todo = [t for t in todo if (t[0], t[1], t[2], t[3]["id"]) not in done]
    client = make_client(a.key_file)
    counts_path = d / "input_tokens.json"
    counts = json.loads(counts_path.read_text()) if counts_path.exists() else {}
    for _, fx, c, q in todo:
        k = f"{fx}/{c}/{q['id']}"
        if k not in counts:
            png = WORK / doc["circuits"][fx]["conditions"][c]["png"]
            counts[k] = client.messages.count_tokens(model=MODEL, system=SYSTEM,
                                                     messages=[{"role": "user", "content": content(png, q["text"])}],
                                                     ).input_tokens
    counts_path.write_text(json.dumps(counts, indent=1) + "\n")
    bound = sum(worst(counts[f"{fx}/{c}/{q['id']}"]) for _, fx, c, q in todo)
    print(f"{len(todo)} calls to make ({len(done)} logged, ${spent:.4f} spent); worst case ${bound:.2f}; "
          f"cap ${a.max_usd:.2f}; model {MODEL}, effort {a.effort}")
    if a.dry_run:
        return
    with log_path.open("a") as f:
        for rep, fx, c, q in todo:
            n_in = counts[f"{fx}/{c}/{q['id']}"]
            if spent + worst(n_in) > a.max_usd:
                print(f"STOP: next call's worst case ${worst(n_in):.3f} would take spend ${spent:.4f} past the "
                      f"cap ${a.max_usd:.2f}")
                break
            png = WORK / doc["circuits"][fx]["conditions"][c]["png"]
            t0 = time.time()
            resp = client.messages.create(
                model=MODEL, max_tokens=MAX_TOKENS, system=SYSTEM,
                output_config={"effort": a.effort, "format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content": content(png, q["text"])}])
            u = resp.usage.to_dict() if hasattr(resp.usage, "to_dict") else dict(resp.usage)
            usd = billed(u)
            spent += usd
            text = "".join(b.text for b in resp.content if b.type == "text")
            ans, cant, err = None, None, None
            if resp.stop_reason == "end_turn":
                try:
                    obj = json.loads(text)
                    ans, cant = obj.get("answer"), bool(obj.get("cant_tell"))
                except json.JSONDecodeError as e:
                    err = f"json: {e}"
            else:
                err = resp.stop_reason
            g = Q.grade(q, Q.CANT_TELL if cant else ans) if err is None else {"correct": False, "hedge": False}
            row = {"rep": rep, "circuit": fx, "condition": c, "qid": q["id"], "family": q["family"],
                   "answer_kind": q["answer_kind"], "key": q["key"],
                   "png_sha256": doc["circuits"][fx]["conditions"][c]["sha256"],
                   "answer": ans, "cant_tell": cant, "error": err, "stop_reason": resp.stop_reason,
                   "correct": g["correct"], "hedge": g["hedge"], "usd": round(usd, 6),
                   "usage": {k: u.get(k) for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                                   "cache_read_input_tokens")},
                   "seconds": round(time.time() - t0, 2), "request_id": getattr(resp, "_request_id", None)}
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(f"r{rep} {fx:18} {c:8} {q['id']} {'OK ' if g['correct'] else 'HEDGE' if g['hedge'] else 'X  '} "
                  f"${usd:.4f} (total ${spent:.4f})  {ans!r}")
    print(f"spent ${spent:.4f} of ${a.max_usd:.2f}")


def summarise(log: list) -> dict:
    out = {}
    for r in log:
        cell = out.setdefault(r["circuit"], {}).setdefault(r["condition"], {})
        rep = cell.setdefault(r["rep"], {"n": 0, "correct": 0, "hedge": 0, "error": 0})
        rep["n"] += 1
        rep["correct"] += r["correct"]
        rep["hedge"] += r["hedge"]
        rep["error"] += r["error"] is not None
    return out


def regrade(log: list) -> list:
    """Grade every logged answer again with the current grader (rows that carry their key)."""
    out = []
    for r in log:
        if "key" in r and r["error"] is None:
            g = Q.grade({"answer_kind": r["answer_kind"], "key": r["key"]}, Q.CANT_TELL if r["cant_tell"] else r["answer"])
            r = {**r, **g}
        out.append(r)
    return out


def cmd_report(a):
    log = regrade(load_log(run_dir(a.run) / "calls.jsonl"))
    s = summarise(log)
    print(f"{len(log)} calls, ${sum(r['usd'] for r in log):.4f} billed\n")
    print("| circuit | condition | accuracy per repeat | mean | hedges | errors/refusals |")
    print("|---|---|---|---|---|---|")
    pooled = {}
    for fx in sorted(s):
        for c in sorted(s[fx]):
            reps = s[fx][c]
            accs = [reps[k]["correct"] / reps[k]["n"] for k in sorted(reps)]
            per = ", ".join(f"{reps[k]['correct']}/{reps[k]['n']}" for k in sorted(reps))
            h = sum(v["hedge"] for v in reps.values())
            e = sum(v["error"] for v in reps.values())
            print(f"| {fx} | {c} | {per} | {statistics.mean(accs):.2f} | {h} | {e} |")
            p = pooled.setdefault(c, [0, 0, 0])
            p[0] += sum(v["correct"] for v in reps.values())
            p[1] += sum(v["n"] for v in reps.values())
            p[2] += h
    print("\npooled: " + "; ".join(f"{c} {v[0]}/{v[1]} = {v[0] / v[1]:.2f} (hedges {v[2]})" for c, v in sorted(pooled.items())))
    print("\nper question (correct / repeats), shipped vs soup:")
    qs = {}
    for r in log:
        qs.setdefault((r["circuit"], r["qid"], r["family"]), {}).setdefault(r["condition"], []).append(r["correct"])
    for (fx, qid, fam), v in sorted(qs.items()):
        print(f"  {fx:18} {qid} {fam:15} " + "  ".join(f"{c} {sum(x)}/{len(x)}" for c, x in sorted(v.items())))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--key-file", required=True, help="file holding the API key; read in this process only")
    r.add_argument("--max-usd", type=float, required=True)
    r.add_argument("--circuits")
    r.add_argument("--conditions", default="shipped,soup")
    r.add_argument("--repeats", type=int, default=3)
    r.add_argument("--effort", default="low", choices=("low", "medium", "high", "xhigh", "max"))
    r.add_argument("--run", default="pilot")
    r.add_argument("--dry-run", action="store_true", help="count tokens and print the bound; send nothing")
    p = sub.add_parser("report")
    p.add_argument("--run", default="pilot")
    a = ap.parse_args()
    {"run": cmd_run, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    main()
