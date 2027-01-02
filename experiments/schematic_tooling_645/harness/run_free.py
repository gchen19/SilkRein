"""#645 — rerun the one-shot arms on any commit, for free. No model is called and nothing leaves the machine.

    run_free.py WORK SHA [SHA2]                       # sets "seen" and "open", builds + checks + renders + blind pairs
    run_free.py WORK SHA SHA2 --sets open --only afe4ch
    run_free.py WORK SHA SHA2 --look small1           # a held-out look: only when the pre-registration allows it
    run_free.py WORK --extern K=DIR A=DIR ...         # also grade sheets drawn by other arms: DIR/<fixture>/<fixture>.kicad_sch

WORK is a directory outside every checkout. Each SHA must be a full commit id; it is exported with `git archive` to
WORK/trees/<sha>, so no branch is checked out and no other worktree is touched. A finished (sha, spec) pair is not
built again. The checker, the owner's rules and the renderer come from ONE pinned commit (sets.json) for every arm.

Writes WORK/scores/<arm>.json, WORK/table.md and WORK/pairs/<a>_vs_<b>/ in judge_api.py's layout, sides sealed.
Judging is a separate, paid step: judge_paid.py. This script cannot start it.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
AB = REPO / "experiments/authoring_ab_1792/harness"
CFG = json.loads((HERE / "sets.json").read_text())
LOOKS = HERE.parent / "looks.jsonl"


def die(msg):
    raise SystemExit(f"run_free: {msg}")


def export(work, sha):
    """The files of one commit in a directory of its own."""
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        die(f"{sha!r} is not a full 40-character commit id: a branch name would mean another commit tomorrow")
    tree = work / "trees" / sha
    if not (tree / ".complete").exists():
        tree.mkdir(parents=True, exist_ok=True)
        have = subprocess.run(["git", "-C", str(REPO), "ls-tree", "--name-only", sha, "experiments/rule_layout", "experiments/open_schematics_366"],
                              capture_output=True, text=True, check=True).stdout.split()
        what = ["packages", "kicad_mcp/kicad_mcp", "kicad_mcp/tests/goldens/sch_gd_emit",
                "kicad_mcp/tests/datasets/hand_authored_references", *have]
        with subprocess.Popen(["git", "-C", str(REPO), "archive", sha, *what], stdout=subprocess.PIPE) as p:
            subprocess.run(["tar", "-x", "-C", str(tree)], stdin=p.stdout, check=True)
        if p.returncode:
            die(f"git archive {sha} failed")
        (tree / ".complete").write_text("")
    return tree


def env_for(tree, *extra):
    env = {k: v for k, v in os.environ.items() if k not in ("KICAD_API_SOCKET", "ANTHROPIC_API_KEY", "PYTHONPATH")}
    paths = [*map(str, sorted(tree.glob("packages/*/src"))), str(tree / "kicad_mcp"), *map(str, extra)]
    return env | {"PYTHONPATH": os.pathsep.join(paths), "KICAD_MCP_NO_IPC": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def fixtures(names, only, look):
    """{fixture: spec path} of the open sets, or of one registered look at a held-out set."""
    out = {}
    for s in names:
        c = CFG["sets"][s]
        if c["held_out"] and not look:
            die(f"set {s} is held out: use --look, and only as PREREGISTRATION.md says")
        for n in c.get("specs", []):
            out[n] = REPO / c["root"].format(n)
    return {n: p for n, p in out.items() if not only or n in only}


def symbol_dir():
    """KiCad's stock symbols, beside the kicad-cli in use."""
    import shutil
    cli = Path(shutil.which("kicad-cli") or die("kicad-cli is not on PATH")).resolve()
    return next((p / "share/kicad/symbols" for p in cli.parents if (p / "share/kicad/symbols").is_dir()), None) or die("no stock symbols found")


def in_order(names):
    """A fixed shuffle, so that nobody picks which circuits a look or a stage gets."""
    return sorted(names, key=lambda n: hashlib.sha256(f"645:{n}".encode()).hexdigest())


def sealed(split, most=10**6):
    root = REPO / "experiments/sealed_large_1777"
    pool = {u["name"]: root / "fixtures" / u["name"] / "spec.json" for u in json.loads((root / "sealed.json").read_text())["usable"]
            if u["split"] == split and u["parts"] <= most}
    return {n: p for n, p in pool.items() if p.exists()}         # some designs are not in the public repository


def stage_fixtures(stage):
    """The circuits the agent arms draw in one stage of the paid test."""
    c = CFG["sets"][f"agent_stage{stage}"]
    pool = sealed("dev", 15) if stage == 1 else sealed("test")
    order = in_order(pool)
    out = {n: pool[n] for n in (order[:c["take"]] if c["take"] > 0 else order[c["take"]:])}
    return out | {n: REPO / CFG["sets"]["open"]["root"].format(n) for n in c.get("plus", [])}


def look_fixtures(work, look):
    """The specs of one held-out look. Each look has its own circuits, so no circuit is ever looked at twice."""
    m = re.fullmatch(r"(small|large)(\d)", look)
    allowed = CFG["looks"].get(f"held_{m[1]}", 0) if m else 0
    if not m or not 1 <= int(m[2]) <= allowed:
        die(f"no such look: {look}. Registered: {CFG['looks']}")
    c, k = CFG["sets"][f"held_{m[1]}"], int(m[2])
    folder = work / "held_out" / c["source"].replace(":", "_")
    if m[1] == "large":
        pool = sealed("test")
    else:
        pool = {p.parent.name: p for p in folder.glob("test*/spec.json")}
        if not pool:
            die(f"fetch the circuits first (free, needs network): corpus.py fetch {folder} --split test")
    order = in_order(pool)
    return {n: pool[n] for n in order[(k - 1) * c["per_look"]: k * c["per_look"]]}


def netlist_only(work, name, spec):
    """The spec without any drawing hint. A stored at_mm sends the branch to the old search engine without a word in
    the drawing, so an unstripped spec would compare hints, not tools. Every arm gets this file."""
    d = json.loads(spec.read_text())
    for p in d["parts"]:
        for k in ("at_mm", "rotation_deg", "sch_at_mm", "sch_rotation_deg", "sheet"):
            p.pop(k, None)
    for k in ("draw", "sheets", "sheet_layout"):
        d.pop(k, None)
    out = work / "specs" / f"{name}.spec.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(d, indent=1) + "\n")
    return out


def child(script, args, env, log, limit):
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w") as f:
        try:
            subprocess.run([sys.executable, str(script), *map(str, args)], env=env, stdout=f, stderr=f, timeout=limit, check=False)
        except subprocess.TimeoutExpired:
            return "timeout"
    return None


def build(work, sha, tree, name, spec, limit):
    out = work / "runs" / sha / name
    row = out / "build.json"
    stamp = hashlib.sha256(spec.read_bytes()).hexdigest()
    old = json.loads(row.read_text()) if row.exists() else {}
    if old.get("spec_sha256") == stamp:
        return
    late = child(HERE / "build_one.py", [spec, out, name, row], env_for(tree), out / "build.log", limit)
    got = json.loads(row.read_text()) if row.exists() else {"ok": False, "error": late or "the build process died: see build.log"}
    row.write_text(json.dumps(got | {"spec_sha256": stamp, "sha": sha, "timeout_s": limit if late else None}, indent=1) + "\n")


def grade(work, arm, name, sch, spec, instrument):
    out = work / "graded" / arm
    out.mkdir(parents=True, exist_ok=True)
    row = out / f"{name}.json"
    env = env_for(instrument, instrument / "experiments/rule_layout")
    child(HERE / "check_one.py", [sch, spec, row], env, out / f"{name}.log", 900)
    got = json.loads(row.read_text()) if row.exists() else {"sheet": sch.exists(), "error": "the checker died"}
    if sch.exists():
        child(AB / "render_sheets.py", [out / "png", sch], env, out / f"{name}.png.log", 600)
        got["png"] = (out / "png" / f"{sch.stem}.png").exists()
    return got


def passes(row):
    """The hard gate: KiCad's netlist equals the spec, no ERC error, and there is a picture."""
    return bool(row.get("sheet") and (row.get("netlist") or {}).get("ok") and not row.get("erc_errors", {"none": 1}) and row.get("png"))


def table(scores, names):
    lines = ["| fixture | arm | netlist | ERC errors | owner rules broken | eyeball lex | build s | drawn by |", "|---|---|---|---|---|---|---|---|"]
    for n in names:
        for arm, rows in scores.items():
            r = rows.get(n) or {}
            rules = r.get("owner_rules") or {}
            broken = " ".join(k for k, v in rules.items() if isinstance(v, dict) and v.get("ok") is False) or ("?" if "error" in rules else "-")
            nl = {True: "exact", False: "WRONG"}.get((r.get("netlist") or {}).get("ok"), "no sheet")
            b = r.get("build") or {}
            by = b.get("sheet_layout")
            by = by.get("drawn_by") if isinstance(by, dict) else by
            lines.append(f"| {n} | {arm[:12]} | {nl} | {sum((r.get('erc_errors') or {}).values())} | {broken} | {r.get('eyeball')} | "
                         f"{b.get('wall_s', '')} | {by or ''} |")
    return "\n".join(lines) + "\n"


def pair_up(work, a, b, scores, names, env):
    """Blind pairs of the fixtures where both arms pass the hard gate. The others are decided by the gate, not a judge."""
    both = [n for n in names if passes(scores[a].get(n) or {}) and passes(scores[b].get(n) or {})]
    out = work / "pairs" / f"{a[:12]}_vs_{b[:12]}"
    if out.exists():
        out = out.with_name(f"{out.name}_{time.strftime('%Y%m%d_%H%M%S')}")
    for arm in (a, b):
        d = out / "sides" / arm[:12]
        d.mkdir(parents=True, exist_ok=True)
        for n in both:
            (d / f"{n}.png").write_bytes((work / "graded" / arm / "png" / f"{n}.png").read_bytes())
    gate = {n: {arm[:12]: passes(scores[arm].get(n) or {}) for arm in (a, b)} for n in names if n not in both}
    (out / "decided_by_gate.json").write_text(json.dumps(gate, indent=1) + "\n")
    if both:
        subprocess.run([sys.executable, str(AB / "compose_pairs.py"), str(out / "judge"), "--modality", "schematic", "--controls", "4",
                        "--controls-both-arms", "--seed", str(int(hashlib.sha256((a + b).encode()).hexdigest()[:6], 16)),
                        f"{a[:12]}={out / 'sides' / a[:12]}", f"{b[:12]}={out / 'sides' / b[:12]}"], env=env, check=True)
    print(f"pairs {a[:12]} vs {b[:12]}: {len(both)} to judge, {len(gate)} decided by the gate -> {out}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("work", type=Path)
    ap.add_argument("shas", nargs="*")
    ap.add_argument("--sets", nargs="*", default=["seen", "open"])
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--look", help="small1, small2, large1 or large2")
    ap.add_argument("--stage", type=int, choices=(1, 2), help="grade the agent arms of one stage; use with --extern")
    ap.add_argument("--dry-run-look", action="store_true", help="with --look: name the count, build nothing, log nothing")
    ap.add_argument("--extern", nargs="*", default=[], metavar="ARM=DIR")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--build-timeout", type=int, default=3600)
    a = ap.parse_args()
    work = a.work.resolve()
    if work.is_relative_to(REPO):
        die("WORK must be outside the checkout")
    work.mkdir(parents=True, exist_ok=True)
    if a.stage:
        specs = stage_fixtures(a.stage)
        specs = {n: p for n, p in specs.items() if not a.only or n in a.only}
    elif a.look:
        specs = look_fixtures(work, a.look)
        if a.dry_run_look:
            print(f"look {a.look}: {len(specs)} circuits, nothing built")
            return
        used = [json.loads(x) for x in LOOKS.read_text().splitlines()] if LOOKS.exists() else []
        if any(u["look"] == a.look and u["shas"] != a.shas for u in used):
            die(f"look {a.look} was already used on other commits; it is a development set now")
        if not any(u["look"] == a.look for u in used):
            with LOOKS.open("a") as f:
                f.write(json.dumps({"look": a.look, "shas": a.shas, "when": time.strftime("%Y-%m-%d"), "circuits": len(specs)}) + "\n")
    else:
        specs = fixtures(a.sets, a.only, None)
    specs = {n: netlist_only(work, n, p) for n, p in specs.items()}
    instrument = export(work, CFG["instrument_sha"])
    trees = {s: export(work, s) for s in a.shas}
    with ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(lambda t: build(work, t[0], trees[t[0]], t[1], specs[t[1]], a.build_timeout), [(s, n) for n in specs for s in a.shas]))
    arms = {s: work / "runs" / s for s in a.shas} | {k: Path(v).resolve() for k, v in (e.split("=", 1) for e in a.extern)}
    scores = {}
    for arm, d in arms.items():
        with ThreadPoolExecutor(a.jobs) as ex:
            rows = dict(zip(specs, ex.map(lambda n, arm=arm, d=d: grade(work, arm, n, d / n / f"{n}.kicad_sch", specs[n], instrument), specs), strict=True))
        for n, r in rows.items():
            b = d / n / "build.json"
            r["build"] = json.loads(b.read_text()) if b.exists() else None
            r["passes_gate"] = passes(r)
        scores[arm] = rows
        (work / "scores").mkdir(exist_ok=True)
        (work / "scores" / f"{arm}.json").write_text(json.dumps(
            {"arm": arm, "instrument": CFG["instrument_sha"], "look": a.look, "fixtures": rows}, indent=1) + "\n")
    (work / "table.md").write_text(table(scores, specs))
    print((work / "table.md").read_text())
    ids = list(arms)
    for i, x in enumerate(ids):
        for y in ids[i + 1:]:
            pair_up(work, x, y, scores, specs, env_for(instrument))


if __name__ == "__main__":
    main()
