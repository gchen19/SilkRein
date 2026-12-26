"""Free tier: which planted faults do SilkRein's own checks flag? (#643, development boards only)

    python harness/tool_replay.py                        # the pinned SilkRein
    python harness/tool_replay.py --tree ~/my-silkrein   # the pinned one and yours, side by side

No model is called. Every tool call in the sealed ``dev/replay.json`` runs on
the clean board and on each variant, with the same arguments. A fault counts as
flagged when a rule matches a finding on the variant and none on the clean
board. A rule has a place (``where``) and a mechanism (``why``) and needs both on
one finding. ``place only`` means that a new finding names the place but not the
mechanism the rule expects: read it, it is a wrong flag or a flag in words the
rule does not know. The matched findings are kept in the sealed result file. Read
them before you believe a gain. This is for improving SilkRein, never for a claim:
the held-out boards are refused.

A **finding** is a JSON object in the reply that has a severity of warning or
worse, or that sits in a list named in ``FINDING_KEYS``, or that a call's own
``rows`` select. ``replay.json`` holds::

    {"common": [CALL], "boards": {BOARD: {"edits": [{"files": glob, "find": s, "replace": s}],
     "calls": [CALL], "faults": {VARIANT: {"rules": [{"check": id, "where": TEST, "why": TEST}]}}}}}
    TEST = {field: regex or [low, high]}; the field "*" is the whole finding without its suggested fix
    CALL = {"id", "tool", "args", "by_variant": {VARIANT: more args}, "rows": [{"path": "a.b", "where": TEST}]}

A board's call replaces the common call with the same id. A fault with no rules
is one that no existing check covers. To measure a new check, add its call and rule.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from call_tools import call
from sandbox import HOME

DEVELOPMENT = {"b1": "full", "b4": "full", "b6": "full", "b7": "full", "p1": "pilot", "p2": "pilot"}
DEV = HOME / "dev"
FINDING_KEYS = {"violations", "warnings", "findings", "errors", "issues", "contention", "floating", "unprotected"}
BAD = {"warning", "error", "critical", "high", "blocker", "major"}
#: Best first: a fault takes the best result among its rules.
STATUS = ("flagged", "ERROR", "clean too", "place only", "missed", "no check")
REPOSITORY = Path(__file__).resolve().parents[3]


def refuse_held_out(boards: list[str]) -> None:
    bad = sorted(set(boards) - set(DEVELOPMENT))
    if bad:
        raise SystemExit(f"refused: {' '.join(bad)} not in the development set ({' '.join(DEVELOPMENT)})")


def fixture(board: str, variant: str = "") -> Path:
    """The one way to a sealed fixture: a development board, and a plain variant name or none."""
    refuse_held_out([board])
    if not re.fullmatch(r"(clean|v\d)?", variant):
        raise SystemExit(f"refused: {variant!r} is not a variant name")
    return HOME / "sealed/fixtures" / DEVELOPMENT[board] / board / variant


def check_plan(plan: dict) -> None:
    """Refuse a plan that leaves the development set, or that has a rule without a mechanism."""
    for board, b in plan["boards"].items():
        for variant, fault in b["faults"].items():
            fixture(board, variant)
            if not all(r.get("where") and r.get("why") for r in fault["rules"]):
                raise SystemExit(f"refused: a rule of {board}{variant} needs both a place (where) and a mechanism (why)")
        if any(".." in Path(e["files"]).parts for e in b.get("edits", [])):
            raise SystemExit(f"refused: an edit of {board} leaves the copy of the board")


def tree_mounts(tree: Path | None) -> dict:
    """Mounts that put ``tree`` in place of the pinned SilkRein; a checkout keeps the pinned venv."""
    if tree is None:
        return {}
    if (tree / "venv/bin/python").exists():
        return {str(tree): "/opt/silkrein"}
    parts = [tree / "packages", tree / "kicad_mcp"]
    if not all(p.is_dir() for p in parts):
        raise SystemExit("--tree: neither a SilkRein checkout (packages/, kicad_mcp/) nor an install (venv/)")
    return {str(p): f"/opt/silkrein/{p.name}" for p in parts}


def calls_for(plan: dict, board: str, variant: str) -> list[dict]:
    calls = {c["id"]: c for c in [*plan["common"], *plan["boards"][board]["calls"]]}
    return [{"id": c["id"], "tool": c["tool"], "args": {**c["args"], **c.get("by_variant", {}).get(variant, {})}}
            for c in calls.values()]


def replay(plan: dict, board: str, variant: str, mounts: dict) -> dict[str, dict]:
    with tempfile.TemporaryDirectory(prefix="replay_") as tmp:
        copy = Path(tmp) / "board"
        shutil.copytree(fixture(board, variant), copy)
        for e in plan["boards"][board].get("edits", []):
            for f in copy.glob(e["files"]):
                f.write_text(f.read_text().replace(e["find"], e["replace"]))
        out = call(copy, calls_for(plan, board, variant), extra_ro=mounts)
    return {c["id"]: c for c in out["calls"]}


def _fits(row: dict, field: str, want: str | list) -> bool:
    if field == "*":
        return bool(re.search(want, json.dumps({k: v for k, v in row.items() if k != "suggested_fix"}, ensure_ascii=False)))
    got = row.get(field)
    if isinstance(want, list):
        return isinstance(got, int | float) and not isinstance(got, bool) and want[0] <= got <= want[1]
    return field in row and bool(re.search(want, str(got)))


def matches(row: dict, test: dict) -> bool:
    return all(_fits(row, field, want) for field, want in test.items())


def _walk(node: object, listed: bool = False):
    if isinstance(node, dict):
        severity = str(node.get("severity") or "").lower()
        if severity in BAD or (listed and not severity):
            yield node
        for k, v in node.items():
            yield from _walk(v, k in FINDING_KEYS and isinstance(v, list))
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v, listed and isinstance(v, dict))


def _at(data: dict, path: str) -> list:
    for key in path.split("."):
        data = data.get(key) if isinstance(data, dict) else None
    return data if isinstance(data, list) else [data] if data else []


def findings(reply: dict, rows: list[dict]) -> list[dict] | None:
    """The findings in one tool reply, or None if the tool gave no usable answer."""
    if reply.get("missing") or reply.get("is_error"):
        return None
    try:
        data = json.loads(reply["reply"])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or data.get("error"):
        return None
    found = list(_walk(data))
    for r in rows:
        found += [x for x in _at(data, r["path"]) if matches(x, r["where"])]
    return list({json.dumps(x, sort_keys=True): x for x in found}.values())


def judge_rule(rule: dict, clean: list[dict] | None, variant: list[dict] | None) -> tuple[str, list[dict]]:
    """The status of one rule, and the findings on the variant that gave it."""
    if clean is None or variant is None:
        return "ERROR", []
    place = [f for f in variant if matches(f, rule["where"])]
    full = [f for f in place if matches(f, rule["why"])]
    if full:
        on_clean = any(matches(f, rule["where"]) and matches(f, rule["why"]) for f in clean)
        return ("clean too" if on_clean else "flagged"), full
    new = [f for f in place if f not in clean]
    return ("place only" if new else "missed"), new


def judge(rules: list[dict], clean: dict, variant: dict) -> dict:
    """One fault's best status from the findings per check, with the findings behind it."""
    got = [{"status": "no check", "check": None, "findings": []}]
    for r in rules:
        status, found = judge_rule(r, clean[r["check"]], variant[r["check"]])
        got.append({"status": status, "check": r["check"], "findings": found})
    return min(got, key=lambda g: STATUS.index(g["status"]))


def grade(plan: dict, replies: dict) -> dict:
    """``replies[board][variant][check]`` to a status per fault and a finding count per clean board."""
    judged, clean, wide, errors = {}, {}, [], []
    for board, runs in replies.items():
        rows = {c["id"]: c.get("rows", []) for c in [*plan["common"], *plan["boards"][board]["calls"]]}
        found = {v: {i: findings(r, rows[i]) for i, r in run.items()} for v, run in runs.items()}
        clean[board] = {i: None if f is None else len(f) for i, f in found["clean"].items()}
        errors += [f"{board}{v}:{i}" for v, run in found.items() for i, f in run.items() if f is None]
        for v, fault in plan["boards"][board]["faults"].items():
            judged[board + v] = judge(fault["rules"], found["clean"], found[v])
            wide += [f"{board}{v}" for o in found if o not in ("clean", v)
                     and judge(fault["rules"], found["clean"], found[o])["status"] == "flagged"]
    faults = {code: j["status"] for code, j in judged.items()}
    return {"faults": faults, "matched": {code: j for code, j in judged.items() if j["findings"]},
            "flagged": sum(s == "flagged" for s in faults.values()),
            "clean_findings": clean, "clean_total": sum(n or 0 for b in clean.values() for n in b.values()),
            "also_fires_on_another_variant": sorted(set(wide)), "calls_without_an_answer": errors}


def run(plan: dict, trees: dict[str, Path | None], jobs: int) -> dict:
    mounts = {name: tree_mounts(t) for name, t in trees.items()}
    work = [(t, b, v) for b in plan["boards"] for v in ("clean", *plan["boards"][b]["faults"]) for t in trees]
    with ThreadPoolExecutor(jobs) as pool:
        got = list(pool.map(lambda w: replay(plan, w[1], w[2], mounts[w[0]]), work))
    out: dict = {t: {b: {} for b in plan["boards"]} for t in trees}
    for (t, b, v), r in zip(work, got, strict=True):
        out[t][b][v] = r
    return out


def report(graded: dict) -> str:
    names = list(graded)
    lines = ["fault  " + "".join(f"{n:<11}" for n in names)]
    lines += [f"{code:<7}" + "".join(f"{graded[n]['faults'][code]:<11}" for n in names)
              for code in graded[names[0]]["faults"]]
    lines += ["", f"{'findings on the clean boards':<36}" + "".join(f"{n:>8}" for n in names)]
    for i in sorted({i for g in graded.values() for b in g["clean_findings"].values() for i in b}):
        counts = [[b.get(i) for b in graded[n]["clean_findings"].values() if i in b] for n in names]
        lines.append(f"  {i:<34}" + "".join(f"{'ERROR' if None in c else sum(c):>8}" for c in counts))
    lines.append("")
    for n, g in graded.items():
        checked = sum(s != "no check" for s in g["faults"].values())
        lines.append(f"{n}: {g['flagged']} of {len(g['faults'])} faults flagged ({checked} have a check), "
                     f"{g['clean_total']} findings on {len(g['clean_findings'])} clean boards")
        if g["calls_without_an_answer"]:
            lines.append(f"  no answer from {len(g['calls_without_an_answer'])} calls; those are not misses")
        if g["also_fires_on_another_variant"]:
            lines.append(f"  rule also fires on another variant: {' '.join(g['also_fires_on_another_variant'])}")
    if len(names) == 2:
        old, new = (graded[n]["faults"] for n in names)
        for word, a, b in (("gained", new, old), ("lost", old, new)):
            hit = [c for c in old if a[c] == "flagged" != b[c]]
            lines.append(f"{word}: {' '.join(hit) or 'none'}")
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tree", type=Path, help="a SilkRein checkout or install to compare with the pinned one")
    p.add_argument("--boards", nargs="+", help="only these development boards")
    p.add_argument("--plan", type=Path, default=DEV / "replay.json")
    p.add_argument("--out", type=Path, default=DEV / "replay_result.json")
    p.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
    a = p.parse_args()
    if a.out.resolve().is_relative_to(REPOSITORY):
        raise SystemExit("refused: the result describes the faults, so it stays out of the repository")
    raw = a.plan.read_bytes()
    plan = json.loads(raw)
    boards = a.boards or list(plan["boards"])
    refuse_held_out([*boards, *plan["boards"]])
    check_plan(plan)
    plan["boards"] = {b: plan["boards"][b] for b in boards}
    trees = {"pinned": None, **({"tree": a.tree.expanduser().resolve()} if a.tree else {})}
    t0 = time.monotonic()
    replies = run(plan, trees, a.jobs)
    graded = {t: grade(plan, r) for t, r in replies.items()}
    wall = round(time.monotonic() - t0, 1)
    a.out.write_text(json.dumps({"plan_sha256": hashlib.sha256(raw).hexdigest(), "wall_s": wall,
                                 "results": graded}, indent=1))
    a.out.with_name(a.out.stem + "_replies.json").write_text(json.dumps(replies))
    print(f"{report(graded)}\nread the matched finding before believing a gain: \"matched\" in {a.out}\n"
          f"{wall:.0f} s; for improving SilkRein only, not evidence for a claim")


if __name__ == "__main__":
    main()
