"""SR-3584 — re-score past schematic judge records with the salience floor (no API spend).

usage (repo root): kicad_mcp/.venv/bin/python experiments/authoring_ab_1792/judging/salience_3584/rescore.py
                   [--floor N] [--only RECORD ...]
writes rescore.json beside this script and prints, per record, the tally before and after scoring every
below-floor pair as TIE, then the pairs whose verdict that changes.

The judged PNGs were not committed, so each side is rebuilt from the emit golden at the commit the run
judged (render_sheets.py, the judge harness renderer) and the recomposed pair must have exactly the size
api_run.json recorded as px_disk, as select_pairs.py of SR-3432 does; a pair that does not is reported as
`UNVERIFIED` and still scored. The SR-3000 rounds' r4 has no api_run.json; its PNGs are the judge folder's
own (copied by the SR-3281 ballot, which checked each round's report byte for byte): `exact_png`. Renders are cached under ~/silkroute-eval-data/salience_3584/png/<rev>/.
The SR-3000 rounds use the exact PNGs the SR-3281 ballot copied from the judge folders.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
HARNESS = REPO / "experiments/authoring_ab_1792/harness"
sys.path.insert(0, str(HARNESS))
import salience

J = REPO / "experiments/authoring_ab_1792/judging"
G = "kicad_mcp/tests/goldens/sch_gd_emit"
DATA = Path.home() / "silkroute-eval-data"
CACHE = DATA / "salience_3584/png"
NOW, M1, R6 = "43d069a58e814bbda9ee814c1e9167968c5a119a", "d053bdbe24a9d6eef0556bf860b77069c604105b", \
    "0ef4f61743d41f357b82c9a62a5a7bb20672e60d"
H2387, B2387 = "be9cac0841f92f56c56e55c7b44295f13b806a6c", "d183626281194e47e6bb1b7020449e7e375047c1"
H2310, B2310 = "9f293e19fe2be9068fc8e8e794bd07b4474f530d", "24a9bdd3d53482d234169c7fc8a9adfd926968cc"
S3281 = DATA / "sch_anchor_3281/sources"
W3432 = DATA / "sch_anchor2_3432/work"       # select_pairs.py render output of SR-3432, already size-verified
# record -> {arm name: commit sha, or a directory of <fixture>.png}
RECORDS = {
    "pr_2387/main": {"main": W3432 / "p2387/png/base", "head": W3432 / "p2387/png/head"},
    "pr_2387/r6": {"r6": R6, "head": H2387},
    "pr_2310/main": {"main": W3432 / "p2310/png/base", "head": W3432 / "p2310/png/head"},
    "pr_2310/r6": {"r6": R6, "head": H2310},
    "drift_2026-10-30/m1": {"m1": M1, "now": NOW},
    "drift_2026-10-30/r6": {"r6": R6, "now": NOW},
    "osc4_3000": {"base": S3281 / "r2/base", "head": S3281 / "r2/head"},
    "osc4_3000/r3": {"base": S3281 / "r3/base", "head": S3281 / "r3/head"},
    "osc4_3000/r4": {"base": S3281 / "r4/base", "head": S3281 / "r4/head"},
}
LINE = re.compile(r"^- (b\d+_pair_\d+) (\S+) (?:CONTROL|(\S+) vs (\S+)): panel (\S+) \[(.*?)\]")


def git(*a) -> str:
    return subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True, check=True).stdout


def side_png(arm_src, fixture: str) -> Path:
    if isinstance(arm_src, Path):
        return arm_src / f"{fixture}.png"
    out = CACHE / arm_src[:12] / f"{fixture}.png"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as td:
            src = Path(td, f"{fixture}.canon.sch")
            src.write_text(git("show", f"{arm_src}:{G}/{fixture}.canon.sch"))
            subprocess.run([sys.executable, str(HARNESS / "render_sheets.py"), str(out.parent), str(src)],
                           check=True, capture_output=True)
    return out


def px_disk(rec: str) -> dict:
    disk = {}
    for f in sorted((J / rec).glob("j_std/*/api_run.json")) + sorted((J / rec).glob("ballots/api_run_std.json")):
        for b in json.loads(f.read_text())["ballots"]:
            disk[b["pair"]] = tuple(b["px_disk"])
    return disk


def verdicts(rec: str) -> tuple[str, dict]:
    text = (J / rec / "report.txt").read_text()
    head = text.split()[0]
    out = {}
    for line in text.splitlines():
        m = LINE.match(line)
        if m:
            out[m.group(1)] = {"fixture": m.group(2), "control": m.group(3) is None, "panel": m.group(5),
                               "ballots": m.group(6)}
    return head, out


def rescore(rec: str, floor: float) -> dict:
    from compose import pair_image
    from PIL import Image
    arms = RECORDS[rec]
    key = json.loads((J / rec / "key.json").read_text())
    head, ver = verdicts(rec)
    disk = px_disk(rec)
    rows = []
    for pid, k in sorted(key.items()):
        if k["control"]:
            continue
        L, R = side_png(arms[k["left"]], k["fixture"]), side_png(arms[k["right"]], k["fixture"])
        with Image.open(L) as li, Image.open(R) as ri:
            size = pair_image(li.convert("RGB"), ri.convert("RGB"), False).size
        m = salience.measure(L, R)
        v = ver[pid]["panel"]
        rows.append({"pair": pid, "fixture": k["fixture"], "panel": v, "ballots": ver[pid]["ballots"],
                     "verified": ("px_disk" if pid in disk and size == disk[pid] else "exact_png"
                                  if pid not in disk and str(L).startswith(str(S3281)) else "UNVERIFIED"),
                     "size": list(size),
                     "px_disk": list(disk.get(pid, ())), **m, "below": m["score"] < floor})
        print(f"  {rec:22} {pid:11} {k['fixture'][:28]:28} panel={v:5} score={m['score']:.4f} "
              f"{'BELOW' if m['score'] < floor else '     '} {rows[-1]['verified']}",
              flush=True)
    base = next(a for a in arms if a != head)

    def tally(after: bool):
        t = {"win": 0, "tie": 0, "loss": 0}
        for r in rows:
            v = "TIE" if after and r["below"] else r["panel"]
            t["win" if v == head else "tie" if v == "TIE" else "loss"] += 1
        return t
    return {"record": rec, "head": head, "base": base, "floor": floor, "n": len(rows),
            "below": sum(r["below"] for r in rows), "unverified": sum(r["verified"] == "UNVERIFIED" for r in rows),
            "before": tally(False), "after": tally(True), "pairs": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--floor", type=float, default=salience.FLOOR)
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    if a.floor is None:
        raise SystemExit("no floor: salience.FLOOR is unset, pass --floor")
    out = []
    for rec in a.only or RECORDS:
        out.append(rescore(rec, a.floor))
    print("\n| record | head vs base | n | below floor | unverified | judge before (W/T/L) | after (W/T/L) |")
    print("|---|---|---|---|---|---|---|")
    for r in out:
        b, f = r["before"], r["after"]
        print(f"| {r['record']} | {r['head']} vs {r['base']} | {r['n']} | {r['below']} | {r['unverified']} | "
              f"{b['win']}/{b['tie']}/{b['loss']} | {f['win']}/{f['tie']}/{f['loss']} |")
    (HERE / "rescore.json").write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
