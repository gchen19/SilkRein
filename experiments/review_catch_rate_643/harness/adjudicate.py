"""Are the blocker/major findings on the clean boards real? (#643)

    python harness/adjudicate.py run    --pack PACK --sealed S --fixtures F --out A --judge fable --key-file K --max-usd N
    python harness/adjudicate.py tally  --pack PACK --sealed S --out A [--human H] --clean clean.json

The published boards may have real faults, so an alarm on a clean board is not
false until somebody checked it. Every blocker/major finding from every clean
session of one board goes, scrubbed and shuffled, to an adjudicator with that
board, the reviewers' plain toolbox (never SilkRein or kicad-happy) and web access.
It rules each one real, false or undetermined, with evidence. Two adjudicators
work apart; a finding they rule differently is for the human ballot, and stays
undetermined until then. Only ``false`` counts as a false alarm.
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

from grade import JUDGE_MODELS
from run_session import BUILTINS, CONFIG
from sandbox import ARMS, bwrap

RULINGS = ("real", "false", "undetermined")
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["rulings"], "properties": {
    "rulings": {"type": "array", "items": {"type": "object", "additionalProperties": False,
        "required": ["id", "ruling", "evidence"], "properties": {
            "id": {"type": "string"}, "ruling": {"type": "string", "enum": list(RULINGS)},
            "evidence": {"type": "string"}}}}}}
PROMPT = """The KiCad project in the current directory is a circuit board; DESIGN_NOTES.md gives its operating conditions. Reviewers claimed the problems in ../claims.json, each marked blocker or major. Check every claim against the actual files, and against datasheets where it depends on one. Do not trust a claim's numbers; recompute them.

Rule each claim:
- "real": the stated problem exists in these files, and it would plausibly cause failure, damage, unreliability or a datasheet-limit violation under the stated conditions.
- "false": the facts are wrong, or they are right but do not cause a problem of blocker or major weight here.
- "undetermined": the files, notes and public documents cannot settle it.

Several claims may describe the same thing; rule each one. kicad-cli, Python, ngspice and openEMS are installed. Return JSON: {"rulings": [{"id", "ruling", "evidence"}]} with one entry per claim; evidence is one or two sentences with the values you checked."""


def claims(pack: Path, sealed: Path) -> dict[str, list[dict]]:
    """``board -> [{id, location, problem, evidence, severity}]`` over the clean sessions."""
    smap, out = json.loads((sealed / "map.json").read_text()), defaultdict(list)
    for item in json.loads((pack / "items.json").read_text()):
        if smap[item["id"]]["variant"] != "clean":
            continue
        out[item["board"]] += [{"id": f"{item['id']}-{f['rank']}", **{k: f[k] for k in ("severity", "location", "problem", "evidence")}}
                               for f in item["findings"] if f["severity"] in ("blocker", "major")]
    return dict(out)


def _ask(cmd: list[str], env: dict) -> dict:
    """The CLI's result object; a timeout or unreadable output is a result without an answer."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, stdin=subprocess.DEVNULL,
                           check=False, env=env)
        d = json.loads(r.stdout)
    except subprocess.TimeoutExpired:
        return {"subtype": "timeout"}
    except json.JSONDecodeError:
        return {"subtype": "unreadable output", "stdout": r.stdout[-2000:], "stderr": r.stderr[-2000:]}
    return next((e for e in reversed(d) if e.get("type") == "result"), {}) if isinstance(d, list) else d


def run(a) -> None:
    key, spent, stage = a.key_file.expanduser().read_text().strip(), 0.0, a.fixtures
    for board, rows in sorted(claims(a.pack, a.sealed).items()):
        dest = a.out / f"{board}_{a.judge}.json"
        if dest.is_file():
            continue
        if spent + a.usd_each > a.max_usd:
            print(f"{board}: not run, dollar cap")
            continue
        random.Random(f"{board}{a.judge}").shuffle(rows)
        # A failed attempt keeps its directory; the next call is a new attempt, and both are paid for.
        attempt = 1 + len(list(a.out.glob(f"home_{board}_{a.judge}_*")))
        home = a.out / f"home_{board}_{a.judge}_{attempt}"
        shutil.copytree(stage / board / "clean", home / "board")
        (home / "claims.json").write_text(json.dumps(rows, indent=1))
        sb = bwrap(home, extra_ro={str(Path(CONFIG["claude_binary"]).expanduser()): "/opt/claude"},
                   env={"CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1", "DISABLE_AUTOUPDATER": "1"})
        sb.remove("--clearenv")
        d = _ask([*sb, "/opt/claude", "-p", PROMPT, "--model", JUDGE_MODELS[a.judge], "--effort", "high",
                  "--output-format", "json", "--no-session-persistence", "--strict-mcp-config",
                  "--max-budget-usd", f"{a.usd_each:.2f}", "--tools", ",".join(BUILTINS),
                  "--allowedTools", ",".join(BUILTINS), "--json-schema", json.dumps(SCHEMA)],
                 {"PATH": "/usr/bin:/bin", "ANTHROPIC_API_KEY": key})
        cost = d.get("total_cost_usd")
        spent += a.usd_each if cost is None else cost
        (home / "answer.json").write_text(json.dumps(d, indent=1))
        if not d.get("structured_output"):
            print(f"{board} {a.judge}: attempt {attempt} FAILED ({d.get('subtype')}), ${spent:.2f} so far", flush=True)
            continue
        got = {x["id"]: x for x in d["structured_output"]["rulings"]}
        dest.write_text(json.dumps({x["id"]: got.get(x["id"], {"id": x["id"], "ruling": "undetermined", "evidence": "no ruling returned"})
                                    for x in rows}, indent=1))
        print(f"{board} {a.judge}: {len(got)} of {len(rows)} ruled, ${spent:.2f} so far", flush=True)


def tally(a) -> None:
    smap = json.loads((a.sealed / "map.json").read_text())
    human = json.loads(a.human.read_text()) if a.human else {}
    n_false, n_sessions, split, table = dict.fromkeys(ARMS, 0), dict.fromkeys(ARMS, 0), [], []
    for m in smap.values():
        n_sessions[m["arm"]] += m["variant"] == "clean"
    real_boards = set()
    for board, rows in sorted(claims(a.pack, a.sealed).items()):
        votes = [json.loads((a.out / f"{board}_{j}.json").read_text()) for j in JUDGE_MODELS]
        for r in rows:
            v = [x[r["id"]]["ruling"] for x in votes]
            ruling = human.get(r["id"]) or (v[0] if len(set(v)) == 1 else "undetermined")
            if len(set(v)) > 1 and r["id"] not in human:
                split.append({**r, "board": board, "your_ruling": None})
            arm = smap[r["id"].split("-")[0]]["arm"]
            n_false[arm] += ruling == "false"
            if ruling == "real":
                real_boards.add(board)
            table.append({**r, "board": board, "arm": arm, "votes": v, "ruling": ruling})
    out = {"false_per_clean": {x: n_false[x] / max(1, n_sessions[x]) for x in ARMS}, "clean_sessions": n_sessions,
           "boards_with_a_real_fault": sorted(real_boards), "findings": table}
    a.clean.write_text(json.dumps(out, indent=1))
    (a.out / "ballot_clean.json").write_text(json.dumps(split, indent=1))
    print(json.dumps(out["false_per_clean"]), f"{len(split)} split rulings for the ballot")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("run", "tally"))
    for n in ("pack", "sealed", "fixtures", "out", "key-file", "human", "clean"):
        ap.add_argument(f"--{n}", type=Path)
    ap.add_argument("--judge", choices=tuple(JUDGE_MODELS))
    ap.add_argument("--max-usd", type=float, default=5.0)
    ap.add_argument("--usd-each", type=float, default=2.0)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    {"run": run, "tally": tally}[a.cmd](a)


if __name__ == "__main__":
    main()
