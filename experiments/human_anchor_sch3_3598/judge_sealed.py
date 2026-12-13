"""SR-3598 — the Opus judge on the ballot's pairs, run BEFORE the vote and kept sealed.

usage (repo root, kicad_mcp/.venv/bin/python):
  judge_sealed.py --max-usd 3 --key-file ~/.secrets/anthropic_key [--dry-run]

The judge-schematic skill's per-PR protocol on the ballot's defect pairs: one Opus judge, both orders
(the image and its mirror; disagreement = TIE), compose_pairs.py's own 4 pixel-identical controls, and
--no-salience-floor so every pair is judged, below the floor or not (the floor is what part B tests).
Everything is written under STORE/sealed/judge/ — outside the repo and outside the kit the voter opens:
pairs/ (composites + compose key), j_std/ j_mir/ (ballots, api_run.json with the spend), report.txt
(judge_report.py) and verdicts.json ({pair id: {verdict: clean|defect|TIE, reason}}), which
score_ballot.py reads only after the answers are in. --max-usd is the cap for the WHOLE run, and it is a
rolling one: each judge_api.py call gets --max-usd = cap - what the calls before it actually spent (read
from their api_run.json), and judge_api.py refuses a call whose worst case does not fit. So the total can
never pass the cap, at the protocol's own max_tokens (an even split cannot: one call's worst case is
~$2 for 22 ballots, the actual spend ~$0.3).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
STORE = Path.home() / "silkroute-eval-data/sch_ballot3_3598"
OUT = STORE / "sealed/judge"
MODEL = "claude-opus-5-5"


def main():
    from select_pairs import salience_module
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-usd", type=float, required=True)
    ap.add_argument("--key-file", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    _, sal_path = salience_module()
    harness = sal_path.parent
    if "--no-salience-floor" not in (harness / "compose_pairs.py").read_text():
        raise SystemExit(f"{harness}/compose_pairs.py has no --no-salience-floor (SR-3584 / PR SR-3597)")
    doc = json.loads((HERE / "pairs.json").read_text())
    png = OUT / "png"
    if not (OUT / "pairs/key.json").exists():
        shutil.rmtree(png, ignore_errors=True)
        for p in doc["pairs"]:
            if p["class"] != "defect":
                continue
            for side in ("clean", "defect"):
                (png / side).mkdir(parents=True, exist_ok=True)
                shutil.copy(STORE / p["sides"][side]["png"], png / side / f"{p['id']}.png")
        subprocess.run([sys.executable, str(harness / "compose_pairs.py"), str(OUT / "pairs"), "--modality",
                        "schematic", "--controls", "4", "--seed", "3598", "--no-salience-floor",
                        f"clean={png / 'clean'}", f"defect={png / 'defect'}"], check=True)
    batches = sorted((OUT / "pairs").glob("batch*"))
    calls = [(b, run, judge) for b in batches for run, judge in (("j_std", "j1"), ("j_mir", "j1_mirrored"))]
    spent = 0.0
    for b, run, judge in calls:
        left = round(a.max_usd - spent, 2)
        cmd = [sys.executable, str(harness / "judge_api.py"), str(b), "--out", str(OUT / run / b.name),
               "--judges", f"{judge}={MODEL}", "--max-usd", str(left), "--key-file", a.key_file]
        r = subprocess.run(cmd + ["--dry-run"], capture_output=True, text=True, check=False)
        print(r.stdout[-400:], r.stderr[-400:])
        if r.returncode == 2:  # 1 = ballots missing, which a dry run always reports
            raise SystemExit(f"STOP: dry run refused for {b.name} {run} (${left} left of ${a.max_usd}); "
                             f"${spent:.2f} spent so far")
        if not a.dry_run:
            with (OUT / "api.log").open("a") as log:
                rc = subprocess.run(cmd, check=False, stdout=log, stderr=log).returncode
            if rc == 2:
                raise SystemExit(f"STOP: judge_api refused {b.name} {run}")
            spent += json.loads((OUT / run / b.name / "api_run.json").read_text()).get("usd_total", 0)
            print(f"{b.name} {run}: exit {rc} (1 = some ballots missing; never re-bought), "
                  f"${spent:.2f} spent of ${a.max_usd}")
    if a.dry_run:
        return
    rep = subprocess.run([sys.executable, str(harness / "judge_report.py"), str(OUT / "pairs"), "--head", "defect",
                          "--runs", str(OUT / "j_std"), str(OUT / "j_mir")], capture_output=True, text=True,
                         check=False)
    (OUT / "report.txt").write_text(rep.stdout + rep.stderr)
    verdicts, spend = {}, 0.0
    for line in rep.stdout.splitlines():
        m = re.match(r"- (\S+) (\S+) (\S+) vs (\S+): panel (\S+) \[[^\]]*\] — (.*)$", line)
        if m:
            verdicts[m.group(2)] = {"compose_pair": m.group(1), "verdict": m.group(5), "reason": m.group(6)}
        m = re.match(r"- (\S+) (\S+) CONTROL: panel (\S+)", line)
        if m:
            verdicts[f"judge_control_{m.group(1)}"] = {"fixture": m.group(2), "verdict": m.group(3)}
    for f in OUT.glob("j_*/*/api_run.json"):
        spend += json.loads(f.read_text()).get("usd_total", 0)
    (OUT / "verdicts.json").write_text(json.dumps({"model": MODEL, "protocol": "both orders, 4 identical "
                                                   "controls, --no-salience-floor", "usd": round(spend, 4),
                                                   "pairs": verdicts}, indent=1) + "\n")
    print(f"sealed: {OUT / 'verdicts.json'}  ({len(verdicts)} entries, ${spend:.2f}); judge_report exit {rep.returncode}")


if __name__ == "__main__":
    main()
