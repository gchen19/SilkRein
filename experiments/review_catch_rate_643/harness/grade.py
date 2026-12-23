"""Blind grading of the sessions' answers (#643).

    python harness/grade.py pack    --runs R --schedule S --key K --sealed DIR --out PACK
    python harness/grade.py judge   --pack PACK --judge fable|sonnet --key-file F [--max-usd N]
    python harness/grade.py ballot  --pack PACK --sealed DIR --out ballot.json
    python harness/grade.py scores  --pack PACK --sealed DIR --leaks L --out scores.json

``pack`` gives every answer a random id, removes the names of the arms and their
tools, and writes the id -> session map to the sealed directory. A judge sees one
planted defect (from the answer key) and one list of findings, and says for each
finding whether it names the right place, and the right mechanism there. A catch
needs both on one finding. Two judges grade every item; what they disagree on, plus a
random 20 % of the rest, goes to the human ballot, and the human's word is final.

Both judges are Claude models (two families), because no other vendor's model was
reachable when this was written. They can share a blind spot; the random 20 % is
what measures it.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sandbox import ARMS, bwrap

JUDGE_MODELS = {"fable": "claude-fable-5-2", "sonnet": "claude-sonnet-5-6"}
SCRUB = re.compile(
    r"mcp__\w+|\b(?:silk[\s_-]?rein|silk[\s_-]?route|kicad[\s_-]mcp|kicad[\s_-]happy)\b"
    r"|\b(?:analy[sz]e|check|simulate|cross|derive|verify|openems|spice|segment|synthesize|render)_\w+(?:\.py)?\b"
    r"|\bdesign_review\b|\b[A-Z]{2,3}-(?:DET-)?\d{3}\b", re.IGNORECASE)
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["findings"], "properties": {
    "findings": {"type": "array", "items": {"type": "object", "additionalProperties": False,
        "required": ["rank", "match", "why"], "properties": {
            "rank": {"type": "integer"}, "match": {"type": "string", "enum": ["none", "location_only", "full"]},
            "why": {"type": "string"}}}}}}
PROMPT = """You grade a design review of a circuit board. One known fault is described below, then the reviewer's findings. For EVERY finding say how it relates to the known fault:

- "full": it names the right place (the part, pin, net or copper feature, or an unmistakable description of it) AND the right mechanism (what is wrong and why it matters, in substance; wording, units and exact numbers may differ).
- "location_only": it points at the right place but gives a different or no mechanism.
- "none": anything else, including a true but unrelated problem.

Judge only what the finding says. Do not reward a vague finding that would fit many boards, and do not require the exact calculation.

KNOWN FAULT
{fault}

FINDINGS
{findings}

Answer with JSON only: {{"findings": [{{"rank": <int>, "match": "none"|"location_only"|"full", "why": "<one sentence>"}}]}}, one entry per finding."""


def scrub(s: str) -> str:
    return SCRUB.sub("[tool]", s)


def _load(p: Path) -> dict:
    return json.loads(p.read_text())


def pack(a) -> None:
    key, rng = _load(a.key), random.Random(a.seed)
    items, sealed = [], {}
    for row in _load(a.schedule)["sessions"]:
        f = a.runs / row["session"] / "result.json"
        ans = json.loads(f.read_text()) if f.is_file() else None
        iid = f"{rng.getrandbits(40):010x}"
        sealed[iid] = {**row, "answered": ans is not None}
        found = [{k: scrub(v) if isinstance(v, str) else v for k, v in x.items()}
                 for x in (ans or {}).get("findings", [])]
        item = {"id": iid, "board": row["board"], "findings": found, "verdict": (ans or {}).get("verdict")}
        if row["variant"] != "clean":
            d = key["boards"][row["board"]]["defects"][row["variant"]]
            item["fault"] = {k: d[k] for k in ("location", "mechanism", "limit", "proof", "accept", "reject")}
        items.append(item)
    items.sort(key=lambda i: i["id"])
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "items.json").write_text(json.dumps(items, indent=1))
    a.sealed.mkdir(parents=True, exist_ok=True)
    (a.sealed / "map.json").write_text(json.dumps(sealed, indent=1))
    print(f"{len(items)} items, {sum('fault' in i for i in items)} with a planted fault")


def _ask(prompt: str, model: str, key: str) -> tuple[dict, float]:
    from run_session import CONFIG
    with tempfile.TemporaryDirectory(prefix="judge_") as tmp:
        (Path(tmp) / "board").mkdir()
        sb = bwrap(Path(tmp), extra_ro={str(Path(CONFIG["claude_binary"]).expanduser()): "/opt/claude"},
                   env={"DISABLE_AUTOUPDATER": "1"})
        sb.remove("--clearenv")
        r = subprocess.run([*sb, "/opt/claude", "-p", prompt, "--model", model,
                            "--effort", "medium", "--tools", "", "--strict-mcp-config", "--output-format", "json",
                            "--no-session-persistence", "--max-budget-usd", "0.60",
                            "--json-schema", json.dumps(SCHEMA)],
                           capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL, check=False,
                           env={"PATH": "/usr/bin:/bin", "ANTHROPIC_API_KEY": key})
    d = json.loads(r.stdout)
    d = d[-1] if isinstance(d, list) else d
    return d["structured_output"], d.get("total_cost_usd") or 0.0


def judge(a) -> None:
    out = a.pack / f"judge_{a.judge}.json"
    done = _load(out) if out.is_file() else {}
    todo = [i for i in _load(a.pack / "items.json") if "fault" in i and i["id"] not in done]
    key = a.key_file.expanduser().read_text().strip()
    spent = 0.0

    def one(item: dict) -> tuple[str, dict]:
        if not item["findings"]:
            return item["id"], {"findings": [], "note": "no answer to grade"}
        if spent >= a.max_usd:
            return item["id"], {}
        p = PROMPT.format(fault=json.dumps(item["fault"], indent=1), findings=json.dumps(item["findings"], indent=1))
        for _ in range(3):
            try:
                ans, usd = _ask(p, JUDGE_MODELS[a.judge], key)
                if {f["rank"] for f in ans["findings"]} >= {f["rank"] for f in item["findings"]}:
                    return item["id"], {**ans, "usd": usd}
            except Exception as exc:  # noqa: BLE001 - a judge that fails 3 times is reported ungraded
                err = f"{type(exc).__name__}: {exc}"[:300]
                print(item["id"], err, file=sys.stderr)
        return item["id"], {}

    with ThreadPoolExecutor(a.workers) as ex:
        for iid, ans in ex.map(one, todo):
            if ans:
                done[iid] = ans
                spent += ans.get("usd", 0.0)
                out.write_text(json.dumps(done, indent=1))
    n = sum("fault" in i for i in _load(a.pack / "items.json"))
    print(f"{a.judge}: graded {len(done)} of {n}, ${spent:.2f}")


def caught(ans: dict) -> bool:
    return any(f["match"] == "full" for f in ans["findings"])


def ballot(a) -> None:
    c, g = (_load(a.pack / f"judge_{j}.json") for j in JUDGE_MODELS)
    items = [i for i in _load(a.pack / "items.json") if "fault" in i]
    split = [i for i in items if i["id"] not in c or i["id"] not in g or caught(c[i["id"]]) != caught(g[i["id"]])]
    rest = [i for i in items if i not in split and i["findings"]]
    rng = random.Random(a.seed)
    pick = split + rng.sample(rest, round(0.2 * len(rest)))
    rng.shuffle(pick)
    # The ballot does not say which rows the judges split on.
    a.out.write_text(json.dumps([{**i, "your_verdict": None} for i in pick], indent=1))
    (a.sealed / "ballot_why.json").write_text(json.dumps(
        {i["id"]: "disagreement" if i in split else "random" for i in pick}, indent=1))
    print(f"{len(split)} disagreements + {len(pick) - len(split)} random = {len(pick)} rows")


def scores(a) -> None:
    sealed, leaks = _load(a.sealed / "map.json"), _load(a.leaks)
    judges = {j: _load(a.pack / f"judge_{j}.json") for j in JUDGE_MODELS}
    human = {r["id"]: r["your_verdict"] for r in _load(a.human)} if a.human else {}
    clean = _load(a.clean) if a.clean else {}
    key = _load(a.key)
    calc = {(b, v) for b, x in key["boards"].items() for v, d in x["defects"].items() if d["half"] == "calculation"}
    hits: dict = defaultdict(dict)
    unresolved, void = [], defaultdict(list)
    for iid, m in sealed.items():
        if leaks.get(m["session"], {}).get("void"):
            void[m["arm"]].append(m["session"])
        if m["variant"] == "clean":
            continue
        votes = {j: caught(d[iid]) if iid in d else None for j, d in judges.items()}
        if human.get(iid) is not None:
            v = human[iid] == "caught"
        elif None not in votes.values() and len(set(votes.values())) == 1:
            v = next(iter(votes.values()))
        else:
            unresolved.append(iid)
            v = None
        hits[m["board"], m["variant"]][m["arm"]] = None if m["session"] in void[m["arm"]] else v
    # Primary: a defect with a void or unresolved run in any arm leaves the paired set, for all arms.
    kept = {k: {arm: int(x[arm]) for arm in ARMS} for k, x in hits.items()
            if all(x.get(arm) is not None for arm in ARMS)}
    # Sensitivity: void or unresolved counts as a miss.
    asmiss = {k: {arm: int(bool(x.get(arm))) for arm in ARMS} for k, x in hits.items()}

    def nest(d: dict, only=None) -> dict:
        out: dict = defaultdict(dict)
        for (b, v), x in d.items():
            if only is None or (b, v) in only:
                out[b][v] = x
        return dict(out)

    a.out.write_text(json.dumps({
        "catches_all": nest(kept), "catches_calc": nest(kept, calc),
        "sensitivity_void_is_miss": nest(asmiss),
        "dropped": [list(k) for k in hits if k not in kept], "void": void, "unresolved": unresolved,
        "false_per_clean": clean.get("false_per_clean", dict.fromkeys(ARMS, 0.0))}, indent=1))
    print(f"{len(kept)} of {len(hits)} defects scored in all arms; void {dict(void)}; {len(unresolved)} unresolved")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("pack", "judge", "ballot", "scores"))
    for n in ("runs", "schedule", "key", "sealed", "out", "pack", "leaks", "human", "clean", "key-file"):
        ap.add_argument(f"--{n}", type=Path)
    ap.add_argument("--judge", choices=tuple(JUDGE_MODELS))
    ap.add_argument("--max-usd", type=float, default=5.0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seed", type=int, default=643)
    a = ap.parse_args()
    {"pack": pack, "judge": judge, "ballot": ballot, "scores": scores}[a.cmd](a)


if __name__ == "__main__":
    main()
