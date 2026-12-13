"""SR-3432 — the pair list for schematic human-anchor ballot 2 (text-legibility pairs, no motif change).

usage (repo root, kicad_mcp/.venv/bin/python):
  select_pairs.py render  --work DIR    extract each judged fixture's golden at the judge-record commit
                                        (head) and its parent (base); render both with the judge harness
  select_pairs.py collect --work DIR    recompose every pair with compose.pair_image and require its size to
                                        equal the px_disk the committed api_run.json recorded; copy the
                                        sides to the data store; draw the ballot's pairs; write pairs.json
  select_pairs.py --check               the data store still holds the pixels pairs.json names

Sources (the judge records are committed on main; the images are not, so they are rebuilt):
  SR-2387 / PR SR-2403  judging/pr_2387/main   11 pairs  (judge head 6 / TIE 5 / base 0)
  SR-2310 / PR SR-2350  judging/pr_2310/main   63 pairs  (judge head 51 / TIE 12 / base 0)
Ballot: all 11 SR-2387 pairs, 25 of SR-2310 drawn per judge verdict in proportion (seeded), and 4
pixel-identical controls drawn from the 36.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PAIRS = HERE / "pairs.json"
STORE = Path.home() / "silkroute-eval-data/sch_anchor2_3432"
SEED = "3432:schematic-anchor-2"
J = "experiments/authoring_ab_1792/judging"
G = "kicad_mcp/tests/goldens/sch_gd_emit"
HARNESS = REPO / "experiments/authoring_ab_1792/harness"
# set -> (judge dir, PR whose ref carries the record commit, pairs drawn: None = all)
SETS = {"p2387": ("pr_2387/main", 2403, None), "p2310": ("pr_2310/main", 2350, 25)}
N_CONTROLS = 4
SIDE = {"main": "base", "head": "head", "base": "base"}


def git(*a) -> str:
    return subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True, check=True).stdout


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def record_commit(jdir: str, pr: int) -> str:
    git("fetch", "-q", "origin", f"pull/{pr}/head:refs/remotes/pr/{pr}")
    return git("log", "--format=%H", "-1", f"pr/{pr}", "--", f"{J}/{jdir}/report.txt").strip()


def judged(jdir: str) -> dict:
    """{pair id: {fixture, left, right, judge}} for the scored pairs of a committed run."""
    key = json.loads(git("show", f"origin/main:{J}/{jdir}/key.json"))
    verdict = {}
    for line in git("show", f"origin/main:{J}/{jdir}/report.txt").splitlines():
        parts = line.split()
        if line.startswith("- b") and "CONTROL" not in line and "panel" in parts:
            v = parts[parts.index("panel") + 1]
            verdict[parts[1]] = SIDE.get(v, v)          # main -> base; TIE stays
    out = {}
    for pid, k in key.items():
        if k["control"]:
            continue
        bid = pid if pid.startswith("b") else f"b{k['batch']}_{pid}"
        out[pid] = {**k, "judge": verdict[bid], "judge_pair": bid}
    return out


def px_disk(jdir: str) -> dict:
    files = git("ls-tree", "-r", "--name-only", "origin/main", f"{J}/{jdir}/j_std").split()
    disk = {}
    for f in files:
        if f.endswith("api_run.json"):
            for b in json.loads(git("show", f"origin/main:{f}"))["ballots"]:
                disk[b["pair"]] = tuple(b["px_disk"])
    return disk


def cmd_render(a):
    work = Path(a.work)
    for name, (jdir, pr, _) in SETS.items():
        head = record_commit(jdir, pr)
        base = git("rev-parse", f"{head}^1").strip()
        for side, rev in (("base", base), ("head", head)):
            d = work / name / "sch" / side
            d.mkdir(parents=True, exist_ok=True)
            for k in judged(jdir).values():
                (d / f"{k['fixture']}.canon.sch").write_text(git("show", f"{rev}:{G}/{k['fixture']}.canon.sch"))
            subprocess.run([sys.executable, str(HARNESS / "render_sheets.py"), str(work / name / "png" / side), str(d)],
                           check=True)
        (work / name / "commits.json").write_text(json.dumps({"base": base, "head": head}))


def cmd_collect(a):
    sys.path.insert(0, str(HARNESS))
    from compose import pair_image
    from PIL import Image
    work, rng, pool = Path(a.work), random.Random(SEED), []
    commits = {}
    for name, (jdir, _pr, n_draw) in SETS.items():
        disk, cands = px_disk(jdir), []
        commits[name] = json.loads((work / name / "commits.json").read_text())
        for k in judged(jdir).values():
            png = {s: work / name / "png" / s / f"{k['fixture']}.png" for s in ("base", "head")}
            with Image.open(png[SIDE[k["left"]]]) as L, Image.open(png[SIDE[k["right"]]]) as R:
                size = pair_image(L, R, False).size
            if size != disk[k["judge_pair"]]:
                raise SystemExit(f"{name} {k['fixture']}: recomposed {size} != judged {disk[k['judge_pair']]}")
            cands.append({"id": f"{name}_{k['fixture']}", "class": "judged", "round": name, "circuit": k["fixture"],
                          "judge_pair": k["judge_pair"], "judge": k["judge"], "png": png})
        print(f"{name}: {len(cands)} pairs, every recomposed size equals the judged px_disk")
        if n_draw:      # per verdict, in proportion, largest remainder; seeded
            by = {}
            for c in sorted(cands, key=lambda c: c["id"]):
                by.setdefault(c["judge"], []).append(c)
            quota = {v: n_draw * len(cs) // len(cands) for v, cs in by.items()}
            rest = sorted(by, key=lambda v: -(n_draw * len(by[v]) % len(cands)))
            for v in rest[: n_draw - sum(quota.values())]:
                quota[v] += 1
            cands = [c for v in sorted(by) for c in rng.sample(by[v], quota[v])]
        pool += cands
    pairs = []
    for c in pool:
        sides = {}
        for s, src in c.pop("png").items():
            rel = Path("sources") / c["round"] / s / src.name
            (STORE / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, STORE / rel)
            sides[s] = {"png": str(rel), "sha256": sha(src)}
        pairs.append({**c, "sides": sides})
    for p in rng.sample(sorted(pairs, key=lambda p: p["id"]), N_CONTROLS):
        side = rng.choice(["base", "head"])
        pairs.append({"id": f"ctl_{p['id']}_{side}", "class": "control", "round": p["round"],
                      "circuit": p["circuit"], "judge": "TIE", "sides": {side: p["sides"][side]}})
    doc = {"ballot_id": "sch_anchor2_3432", "seed": SEED, "sources": {n: {"judge_dir": f"{J}/{v[0]}", "pr": v[1],
           **commits[n]} for n, v in SETS.items()}, "pairs": pairs}
    PAIRS.write_text(json.dumps(doc, indent=1) + "\n")
    n = sum(p["class"] == "judged" for p in pairs)
    print(f"{n} judged + {len(pairs) - n} controls -> {PAIRS}")


def cmd_check(a):
    doc, bad = json.loads(PAIRS.read_text()), []
    for p in doc["pairs"]:
        for s in p["sides"].values():
            f = STORE / s["png"]
            if not f.exists() or sha(f) != s["sha256"]:
                bad.append(str(f))
    if bad:
        raise SystemExit("missing or changed:\n  " + "\n  ".join(bad))
    print(f"OK: {len(doc['pairs'])} pairs, every image present and unchanged")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", choices=["render", "collect"])
    ap.add_argument("--work", default=str(STORE / "work"))
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if a.check or not a.cmd:
        cmd_check(a)
    else:
        {"render": cmd_render, "collect": cmd_collect}[a.cmd](a)
