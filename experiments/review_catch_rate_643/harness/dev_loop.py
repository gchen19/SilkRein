"""The cheap paid tier: a small set of development boards for improving SilkRein (#643).

    python harness/dev_loop.py plan cal1 --arms bare --model claude-haiku-5-5 --max-usd-each 0.5
    python harness/dev_loop.py run cal1 --key-file FILE --max-usd 10 < /dev/null
    python harness/dev_loop.py pack cal1
    python harness/dev_loop.py judge cal1 --judge sonnet --key-file FILE --max-usd 5
    python harness/dev_loop.py calibrate cal1
    python harness/dev_loop.py plan it1 --faults missed:cal1 --silkrein ~/my-checkout ...
    python harness/dev_loop.py compare it1 [--level 0.95]

FOR ITERATION ONLY, NEVER FOR A CLAIM. The held-out boards are refused here by code. An
iteration may use another reviewer model, effort, session cap or SilkRein than the
registered ``config.json``; what it used is in every ``meta.json``. Bare sessions are kept
and reused as the baseline when model, effort, limits, prompt, schema, CLI version and
fixture are all equal, and not otherwise. ``compare`` also needs the same judges, with the same
prompt, on both sides. Before the first SilkRein session ``run`` starts the planned server, free,
and stops if it fails or offers fewer tools than the pinned one. Everything is written under
``REVIEW_EVAL_HOME/dev``, outside the repository.

One new check: do not judge it with this loop on the whole set, which cannot see it (``dev_power.py``).
Measure it free with ``tool_replay.py``. Then see whether agents use it, on a few faults it
should flag: ``plan it2 --faults b1v2,b4v1,... --clean none --repeats 4``. The set of 16 faults x 2
repeats is for a large change only, such as whether the tools are used at all.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import grade
from call_tools import call
from dev_report import (
    ITERATIONS,
    SESSIONS,
    calibrate,
    code,
    compare,
    dev_key,
    differences,
    judge_sha,
    load,
    meta,
    missed,
    state,
    strangers,
)
from run_batch import execute
from run_session import CONFIG, command, fingerprint, tree_sha
from sandbox import ARMS, HOME
from tool_replay import DEV, DEVELOPMENT, fixture, refuse_held_out

SKIP = ("__pycache__", "venv", ".venv", ".git")
SOURCE = ("packages", "kicad_mcp/kicad_mcp")


# ------------------------------------------------------------------- configuration

def source_sha(tree: Path) -> str:
    return "-".join(tree_sha(tree / part, SKIP)[:16] for part in SOURCE)


def silkrein(tree: Path | None, dest: Path) -> dict:
    """The mounts for ``tree``. A checkout is copied, so editing it cannot change a running batch."""
    if tree is None:
        return {"silkrein_mounts": {}, "silkrein_sha256": source_sha(HOME / "opt/silkrein")}
    tree = tree.expanduser().resolve()
    if (HOME / "sealed").resolve().is_relative_to(tree) or not all((tree / p).is_dir() for p in SOURCE):
        raise SystemExit("--silkrein: not a SilkRein checkout or install (packages/, kicad_mcp/kicad_mcp/)")
    if (tree / "venv/bin/python").exists():
        return {"silkrein_mounts": {str(tree): "/opt/silkrein"}, "silkrein_sha256": source_sha(tree),
                "silkrein_commit": None}
    shutil.rmtree(dest, ignore_errors=True)  # what a plan that failed left
    for part in SOURCE:
        shutil.copytree(tree / part, dest / part, ignore=shutil.ignore_patterns(*SKIP))
    git = subprocess.run(["git", "-C", str(tree), "describe", "--always", "--dirty", "--exclude", "*"],
                         capture_output=True, text=True, check=False)
    return {"silkrein_mounts": {str(dest / p): f"/opt/silkrein/{p}" for p in SOURCE},
            "silkrein_sha256": source_sha(dest), "silkrein_commit": git.stdout.strip() or None}


def dev_config(a) -> dict:
    """The registered configuration with the development file's and the command line's changes."""
    given = json.loads(a.config.read_text()) if a.config else {}
    unknown = set(given) - set(CONFIG) - {"silkrein_dir"}
    if unknown:
        raise SystemExit(f"--config: unknown keys {sorted(unknown)}")
    given |= {k: v for k, v in (("model", a.model), ("effort", a.effort), ("silkrein_dir", a.silkrein),
                                ("max_usd_per_session", a.max_usd_each)) if v is not None}
    tree = given.pop("silkrein_dir", None)
    cfg = {**CONFIG, **given}
    if not 1 <= cfg["parallel"] <= 4 or cfg["max_usd_per_session"] <= 0:
        raise SystemExit("parallel must be 1 to 4 and the session cap above 0")
    if "silkrein" in a.arms:
        cfg |= silkrein(Path(tree) if tree else None, ITERATIONS / a.name / "silkrein")
    return cfg


# ---------------------------------------------------------------------------- plan

def all_faults() -> list[str]:
    return [b + v.name for b in DEVELOPMENT for v in sorted(fixture(b).glob("v*"))]


def iterations() -> list[dict]:
    return [load(p.parent.name) for p in sorted(ITERATIONS.glob("*/schedule.json"), key=lambda p: p.stat().st_mtime)]


def bare_ids(s: dict, faults: list[str]) -> list[str]:
    return [r["session"] for r in [*s["sessions"], *s["reused"]] if r["arm"] == "bare" and code(r) in faults]


def choose(rule: str, seed: int) -> tuple[list[str], list[str]]:
    """The faults, and the bare sessions that may not be the baseline because they chose them."""
    if rule == "all":
        return all_faults(), []
    kind, _, arg = rule.partition(":")
    if kind == "random" and arg.isdigit():
        return sorted(random.Random(seed).sample(all_faults(), int(arg))), []
    if kind == "missed":
        s = load(arg)
        faults = missed(s)
        return faults, [*s["barred"], *bare_ids(s, faults)]
    faults = sorted(set(rule.split(",")))
    refuse_held_out([re.sub(r"v\d+$", "", f) for f in faults])
    if not set(faults) <= set(all_faults()):
        raise SystemExit(f"--faults: no such fault {sorted(set(faults) - set(all_faults()))}")
    # Picked by hand, perhaps after a look at results: only a baseline made for exactly these is fair.
    return faults, [i for s in iterations() if s["faults"] != faults for i in bare_ids(s, faults)]


def clean_boards(text: str) -> list[str]:
    boards = {"all": list(DEVELOPMENT), "none": []}.get(text, text.split(","))
    refuse_held_out(boards)
    return boards


def wanted(faults: list[str], clean: list[str], arms: list[str], n: dict[str, int], n_clean: int) -> list[dict]:
    cells = [(f[:-2], f[-2:]) for f in faults]
    rows = [{"board": b, "variant": v, "arm": x, "rep": k} for b, v in cells for x in arms for k in range(n[x])]
    rows += [{"board": b, "variant": "clean", "arm": x, "rep": k} for b in clean for x in arms for k in range(n_clean)]
    return [{**r, "stage": DEVELOPMENT[r["board"]]} for r in rows]


def baseline(prints: dict[str, dict], barred: list[str]) -> tuple[dict[str, list[dict]], Counter]:
    """Kept bare sessions that match, oldest first, and why the others do not."""
    fit, why = {}, Counter()
    for s in iterations():
        for r in s["sessions"]:
            if r["arm"] != "bare" or code(r) not in prints:
                continue
            st = state(r)
            if st == "not run":
                continue
            if st != "ok":
                why[st] += 1
            elif r["session"] in barred:
                why["it was used to choose these faults"] += 1
            elif bad := strangers(r, prints[code(r)], {}):
                why["another " + ", ".join(bad)] += 1
            else:
                fit.setdefault(code(r), []).append({**r, "from": s["name"]})
    return fit, why


def split_reused(rows: list[dict], fit: dict[str, list[dict]]) -> tuple[list[dict], list[dict]]:
    new, reused = [], []
    for r in rows:
        have = fit.get(code(r), []) if r["arm"] == "bare" else []
        if have:
            reused.append({**have.pop(0), "rep": r["rep"]})
        else:
            new.append(r)
    return new, reused


def plan(a) -> None:
    it = ITERATIONS / a.name
    a.arms = ["bare", *(x for x in a.arms.split(",") if x != "bare")]
    if not re.fullmatch(r"[a-z0-9]{1,16}", a.name) or (it / "schedule.json").exists() or not set(a.arms) <= set(ARMS):
        raise SystemExit(f"plan: {a.name!r} exists or is not 1 to 16 letters and digits, or an arm is not in {ARMS}")
    if any(SESSIONS.glob(f"{a.name}-*")):
        raise SystemExit(f"plan: sessions of an earlier {a.name!r} exist and would be taken for new ones; use another name")
    faults, barred = choose(a.faults, a.seed)
    clean = clean_boards(a.clean)
    cfg = dev_config(a)
    n = {**dict.fromkeys(a.arms, a.repeats), "bare": a.bare_repeats or a.repeats}
    rows = wanted(faults, clean, a.arms, n, a.clean_repeats)
    prints = {code(r): fingerprint(cfg, command("bare", cfg), fixture(r["board"], r["variant"])) for r in rows}
    fit, why = baseline(prints, barred)
    new, reused = split_reused(rows, fit)
    random.Random(a.seed).shuffle(new)
    for i, r in enumerate(new):
        r["session"] = f"{a.name}-{i + 1:03d}"
    it.mkdir(parents=True, exist_ok=True)
    (it / "schedule.json").write_text(json.dumps(
        {"name": a.name, "stage": "development", "purpose": "for iteration, not a claim", "seed": a.seed, "rule": a.faults, "faults": faults,
         "arms": a.arms, "config": cfg, "barred": barred, "fingerprints": prints, "sessions": new, "reused": reused}, indent=1))
    print(f"{a.name}: {len(faults)} faults, {len(clean)} clean boards, {', '.join(a.arms)}; {cfg['model']}")
    print(f"{len(new)} new sessions, at most ${len(new) * cfg['max_usd_per_session']:.2f}; {len(reused)} bare sessions reused")
    for reason, k in why.most_common():
        print(f"  {k} bare sessions NOT reused: {reason}")


# --------------------------------------------------------------------- run and pack

def unchanged(s: dict) -> None:
    """Refuse a plan whose prompt, fixtures or SilkRein changed after it was made."""
    cfg = s["config"]
    for r in s["sessions"]:
        now = fingerprint(cfg, command("bare", cfg), fixture(r["board"], r["variant"]))
        if bad := differences(now, s["fingerprints"][code(r)]):
            raise SystemExit(f"refused: {', '.join(bad)} changed since the plan; make a new one")
    if "silkrein" in s["arms"]:
        whole = [src for src, dst in cfg["silkrein_mounts"].items() if dst == "/opt/silkrein"]
        tree = Path(whole[0]) if whole else ITERATIONS / s["name"] / "silkrein"
        if source_sha(tree if tree.is_dir() else HOME / "opt/silkrein") != cfg["silkrein_sha256"]:
            raise SystemExit("refused: SilkRein changed since the plan; make a new one")


def offered(cfg: dict, mounts: dict) -> set[str]:
    """The tools that the server offers when it starts with ``mounts`` in the sandbox. No model."""
    with tempfile.TemporaryDirectory() as empty:
        try:
            return set(call(Path(empty), [], timeout=300, extra_ro=mounts,
                            env={"KICAD_MCP_TOOL_PROFILE": cfg["silkrein_profile"]})["tools"])
        except (SystemExit, subprocess.TimeoutExpired) as exc:
            raise SystemExit(f"refused: SilkRein does not start, so no session was started\n{exc}") from exc


def start_check(s: dict, least: int | None) -> None:
    """Before a SilkRein session is paid for: does the planned server start, with all its tools?"""
    if not any(r["arm"] == "silkrein" and not (SESSIONS / r["session"]).exists() for r in s["sessions"]):
        return
    mounts = s["config"]["silkrein_mounts"]
    have = offered(s["config"], mounts)
    pinned = offered(s["config"], {}) if mounts and least is None else have
    need = max(1, len(pinned) if least is None else least)
    if len(have) < need:
        raise SystemExit(f"refused: SilkRein offers {len(have)} tools and {need} are expected; no session was started. "
                         f"Gone: {' '.join(sorted(pinned - have)[:10]) or '-'}. If you meant it, use --min-tools")
    print(f"SilkRein starts and offers {len(have)} tools", flush=True)


def spent(s: dict) -> float:
    """What this iteration has cost. A session that left no ``meta.json`` counts as its whole cap."""
    started = [r["session"] for r in s["sessions"] if (SESSIONS / r["session"]).exists()]
    cap = s["config"]["max_usd_per_session"]
    return sum((m["cost_usd"] or 0.0) if (m := meta(i)) else cap for i in started)


def run(a) -> int:
    s = load(a.name)
    if (ITERATIONS / a.name / "pack").exists():
        raise SystemExit("refused: already packed for grading; plan a new iteration")
    unchanged(s)
    start_check(s, a.min_tools)
    key = a.key_file.expanduser().read_text().strip()
    return execute(s, HOME / "sealed/fixtures", SESSIONS, key, a.max_usd, s["config"], spent(s))


def pack(a) -> None:
    """Blind the answers with ``grade.py pack``, with a key that holds the development boards only."""
    s, it = load(a.name), ITERATIONS / a.name
    left = [r["session"] for r in s["sessions"] if meta(r["session"]) is None]
    if (it / "pack").exists() or (left and not a.partial):
        raise SystemExit(f"refused: already packed, or {len(left)} sessions did not finish (--partial grades without them)")
    done = [r for r in s["sessions"] if r["session"] not in left]
    (it / "packed.json").write_text(json.dumps({"sessions": done}))
    (it / "key.json").write_text(json.dumps({"boards": {b: dev_key(b) for b in sorted({r["board"] for r in done})}}))
    grade.pack(argparse.Namespace(key=it / "key.json", schedule=it / "packed.json", runs=SESSIONS, out=it / "pack",
                                  sealed=it / "sealed", seed=f"{s['seed']}{a.name}"))
    print(f"next: python harness/dev_loop.py judge {a.name} --judge sonnet --max-usd N --key-file FILE")


def judge(a) -> None:
    """``grade.py judge``, with a note of the judge's prompt so that ``compare`` can refuse a mix."""
    load(a.name)
    folder = ITERATIONS / a.name / "pack"
    if not (folder / "items.json").is_file():
        raise SystemExit("refused: run pack first")
    votes, note, sha = folder / f"judge_{a.judge}.json", folder / f"judge_{a.judge}.sha256", judge_sha(a.judge)
    if (votes.is_file() or note.is_file()) and (not note.is_file() or note.read_text() != sha):
        raise SystemExit(f"refused: {votes.name} was made with another judge prompt; delete it and {note.name} to judge again")
    note.write_text(sha)
    grade.judge(argparse.Namespace(pack=folder, judge=a.judge, key_file=a.key_file, max_usd=a.max_usd, workers=4))


# ----------------------------------------------------------------------------- CLI

def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p, r, k, j, c, d = (sub.add_parser(x) for x in ("plan", "run", "pack", "judge", "calibrate", "compare"))
    for x in (p, r, k, j, c, d):
        x.add_argument("name", help="the iteration")
    p.add_argument("--faults", default="all", help="all, random:N, missed:ITERATION, or codes such as b1v1,p2v3")
    p.add_argument("--clean", default="all", help="all, none, or board codes")
    p.add_argument("--arms", default="bare,silkrein", help="bare is always in")
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--bare-repeats", type=int, help="more repeats for the baseline, which is paid once")
    p.add_argument("--clean-repeats", type=int, default=1)
    p.add_argument("--seed", type=int, default=643)
    p.add_argument("--config", type=Path, help="JSON with any key of config.json, and silkrein_dir")
    p.add_argument("--model")
    p.add_argument("--effort")
    p.add_argument("--max-usd-each", type=float)
    p.add_argument("--silkrein", type=Path, help="a SilkRein checkout (copied) or an install with its own venv")
    for x in (r, j):
        x.add_argument("--key-file", type=Path, required=True)
        x.add_argument("--max-usd", type=float, required=True)
    r.add_argument("--min-tools", type=int, help="fewest tools SilkRein must offer; default: as many as the pinned one")
    j.add_argument("--judge", choices=tuple(grade.JUDGE_MODELS), required=True)
    k.add_argument("--partial", action="store_true")
    d.add_argument("--level", type=float, choices=(0.90, 0.95), default=0.90)
    return ap


def main() -> int:
    a = parser().parse_args()
    DEV.mkdir(parents=True, exist_ok=True)
    if a.cmd == "calibrate":
        print(calibrate(load(a.name)))
    elif a.cmd == "compare":
        print(compare(load(a.name), a.level))
    else:
        return {"plan": plan, "run": run, "pack": pack, "judge": judge}[a.cmd](a) or 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
