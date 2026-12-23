"""What the development sessions show: the session states, ``calibrate`` and ``compare`` (#643).

Called through ``dev_loop.py``. The numbers are for iterating on SilkRein, never for a claim.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import random
import re
from collections import Counter, defaultdict

import grade
from leak_check import scan
from run_session import CONFIG, events
from sandbox import HOME
from tool_replay import DEV, DEVELOPMENT, refuse_held_out

SESSIONS, ITERATIONS = DEV / "sessions", DEV / "iterations"
#: A session that hit its own limit is a miss; any other end without an answer is an infrastructure loss.
OWN_LIMITS = {"error_max_turns", "error_max_budget_usd", "error_max_structured_output_retries"}
LABEL = "for iteration, not a claim"
BAND = (0.30, 0.70)
N_BOOT = 10_000


def code(row: dict) -> str:
    return row["board"] + row["variant"]


def load(name: str) -> dict:
    """One planned iteration. Every reader goes through here, so a held-out board stops all of them."""
    if not re.fullmatch(r"[a-z0-9]{1,16}", name):
        raise SystemExit(f"iteration name {name!r}: use 1 to 16 lower-case letters and digits")
    f = ITERATIONS / name / "schedule.json"
    if not f.is_file():
        raise SystemExit(f"no iteration {name!r}; run plan first")
    s = json.loads(f.read_text())
    rows = [*s["sessions"], *s["reused"]]
    refuse_held_out([r["board"] for r in rows])
    if not all(re.fullmatch(r"clean|v\d", r["variant"]) and r["stage"] == DEVELOPMENT[r["board"]] for r in rows):
        raise SystemExit(f"refused: {f.name} of {name} was edited")
    return s


def dev_key(board: str) -> dict:
    refuse_held_out([board])
    return json.loads((HOME / "sealed/keys" / f"{board}.json").read_text())


def meta(session: str) -> dict | None:
    f = SESSIONS / session / "meta.json"
    return json.loads(f.read_text()) if f.is_file() else None


def session_print(m: dict) -> dict:
    """The fingerprint of a finished session, with the CLI version it reported itself."""
    return {**m.get("dev", {}).get("fingerprint", {}), "cli_version": m["cli_version"]}


def differences(have: dict, want: dict) -> list[str]:
    return [k for k in want if have.get(k) != want[k]]


def strangers(row: dict, want: dict, cfg: dict) -> list[str]:
    """In what the finished session of ``row`` is not the one that was planned."""
    m = meta(row["session"])
    dev = m.get("dev", {})
    have = {"arm": m["arm"], "board": dev.get("board"), "variant": dev.get("variant")}
    want = {**want, **{k: row[k] for k in have}}
    if row["arm"] == "silkrein":
        have["silkrein_sha256"] = dev.get("config", {}).get("silkrein_sha256")
        want["silkrein_sha256"] = cfg["silkrein_sha256"]
    return differences({**session_print(m), **have}, want)


def state(row: dict) -> str:
    m = meta(row["session"])
    if m is None:
        return "lost" if (SESSIONS / row["session"]).exists() else "not run"
    limit = str(m["exit"]).startswith("timeout") or m["subtype"] in OWN_LIMITS
    if not m["answered"] and not limit and (m["subtype"] != "success" or m["is_error"]):
        return "lost"
    if row["arm"] == "silkrein" and not any(x.get("status") == "connected" for x in m["mcp_servers"] or []):
        return "server not connected"
    leak = scan(SESSIONS / row["session"] / "transcript.jsonl", dev_key(row["board"])["leak_terms"])
    return "void" if leak["void"] else "ok"


def own_calls(row: dict) -> Counter:
    """Calls of the tool that only this arm has."""
    out: Counter = Counter()
    for ev in events(SESSIONS / row["session"] / "transcript.jsonl"):
        content = (ev.get("message") or {}).get("content")
        for b in content if isinstance(content, list) else []:
            if b.get("type") != "tool_use":
                continue
            name, text = b["name"], json.dumps(b["input"])
            if row["arm"] == "silkrein" and name.startswith("mcp__silkrein__"):
                out[name.removeprefix("mcp__silkrein__")] += 1
            elif row["arm"] == "happy" and name == "Skill" and "kicad-happy" in text:
                out[str(b["input"].get("skill"))] += 1
            elif row["arm"] == "happy" and name == "Bash" and "/opt/kicad-happy/" in text:
                out["its scripts"] += 1
    return out


def judge_sha(judge: str) -> str:
    """One hash over what decides a grade: the judge's prompt, answer schema, model, CLI version and call."""
    parts = [grade.PROMPT, grade.SCHEMA, grade.JUDGE_MODELS[judge], CONFIG["claude_version"], inspect.getsource(grade._ask)]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def judges(name: str) -> dict[str, str]:
    """``judge -> judge_sha`` of an iteration, as ``dev_loop.py judge`` noted them."""
    out = {}
    for j in grade.JUDGE_MODELS:
        votes, note = (ITERATIONS / name / f"pack/judge_{j}.{x}" for x in ("json", "sha256"))
        if note.is_file():
            out[j] = note.read_text()
        elif votes.is_file():
            raise SystemExit(f"refused: {votes.name} of {name} was not made with dev_loop.py judge")
    return out


def grades(name: str) -> dict[str, tuple[str, bool | None]]:
    """``session -> (state, caught)`` from all judges of an iteration."""
    it, who = ITERATIONS / name, judges(name)
    if not who:
        return {}
    files = [it / f"pack/judge_{j}.json" for j in who]
    votes = [json.loads(f.read_text()) if f.is_file() else {} for f in files]
    out = {}
    for iid, row in json.loads((it / "sealed/map.json").read_text()).items():
        got = [grade.caught(v[iid]) for v in votes if iid in v]
        if got:
            why = "not graded by every judge" if len(got) < len(votes) else "judges split" if len(set(got)) > 1 else "ok"
            out[row["session"]] = (why, got[0] if why == "ok" else None)
    return out


def same_judges(rows: list[dict]) -> None:
    """Refuse to put grades side by side that came from other judges or another judge prompt."""
    who = {n: judges(n) for n in sorted({r["from"] for r in rows if r.get("caught") is not None})}
    if len({json.dumps(x, sort_keys=True) for x in who.values()}) > 1:
        each = "; ".join(f"{n} by " + ", ".join(f"{j} ({sha[:8]})" for j, sha in x.items()) for n, x in who.items())
        raise SystemExit(f"refused: the sessions were not graded alike: {each}. Run `dev_loop.py judge` with the missing "
                         "judge; if a hash differs, delete that judge's two files in pack/ and judge again")


def alarms(row: dict) -> int:
    f = SESSIONS / row["session"] / "result.json"
    found = (json.loads(f.read_text()) or {}).get("findings", []) if f.is_file() else []
    return sum(x["severity"] in ("blocker", "major") for x in found)


def rows_of(s: dict) -> list[dict]:
    """Every session of an iteration with its state, grade, tool calls, alarms and cost."""
    rows = [{**r, "from": s["name"]} for r in s["sessions"]] + s["reused"]
    graded = {n: grades(n) for n in {r["from"] for r in rows}}
    out = []
    for r in rows:
        r = {**r, "state": state(r)}
        if r["state"] not in ("not run", "lost"):
            bad = strangers(r, s["fingerprints"][code(r)], s["config"])
            if bad:
                raise SystemExit(f"refused: {r['session']} differs from the plan in {', '.join(bad)}")
            r |= {"own": own_calls(r), "alarms": alarms(r), "cost": meta(r["session"])["cost_usd"] or 0.0}
            if r["variant"] != "clean" and r["state"] == "ok":
                r["state"], r["caught"] = graded[r["from"]].get(r["session"], ("ungraded", None))
        out.append(r)
    same_judges(out)
    return out


def fault_rates(rows: list[dict], arm: str) -> dict[str, list[int]]:
    out = defaultdict(list)
    for r in rows:
        if r["arm"] == arm and r["variant"] != "clean" and r["state"] == "ok":
            out[code(r)].append(int(r["caught"]))
    return dict(sorted(out.items()))


def mean(xs) -> float:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else float("nan")


def low_bound(diffs: list[float], level: float, seed: int = 643) -> float:
    """One-sided lower bound of the mean difference, resampling faults."""
    rng = random.Random(seed)
    xs = sorted(mean(rng.choices(diffs, k=len(diffs))) for _ in range(N_BOOT))
    return xs[int((1 - level) * N_BOOT)]


def _tally(got: list[int]) -> str:
    return f"{sum(got)}/{len(got)}"


def arm_line(rows: list[dict], arm: str) -> str:
    ran = [r for r in rows if r["arm"] == arm and "cost" in r]
    graded = [r for r in ran if r["variant"] != "clean" and r["state"] == "ok"]
    clean = [r["alarms"] for r in ran if r["variant"] == "clean" and r["state"] == "ok"]
    rate = mean(mean(x) for x in fault_rates(rows, arm).values())
    split = [_tally([int(r["caught"]) for r in graded if bool(r["own"]) == used]) for used in (True, False)]
    use = "-" if arm == "bare" else f"{mean(bool(r['own']) for r in ran):.0%}"
    cells = [arm, str(len(ran)), f"{rate:.0%} ({_tally([int(r['caught']) for r in graded])})", use,
             *(("-", "-") if arm == "bare" else split), f"{mean(clean):.1f} ({len(clean)})",
             f"${sum(r['cost'] for r in ran):.2f}"]
    return "| " + " | ".join(cells) + " |"


def arm_table(rows: list[dict], arms: list[str]) -> list[str]:
    head = ("| arm | sessions | catch rate | called own tools | caught, with calls | caught, without | "
            "blocker/major per clean session | cost |")
    out = [head, "|" + "---|" * 8, *(arm_line(rows, a) for a in arms)]
    for a in arms:
        used = sum((r["own"] for r in rows if r["arm"] == a and "own" in r), Counter())
        if used:
            out.append(f"{a} called: " + ", ".join(f"{t} x{n}" for t, n in used.most_common(8)))
    return out


def difference(rows: list[dict], arm: str, level: float) -> str:
    bare, other = fault_rates(rows, "bare"), fault_rates(rows, arm)
    diffs = [mean(other[f]) - mean(bare[f]) for f in bare if f in other]
    if not diffs:
        return f"{arm} - bare: no fault is graded in both"
    low = low_bound(diffs, level)
    verdict = "above zero" if low > 0 else "not above zero"
    return (f"{arm} - bare: {mean(diffs):+.0%} over {len(diffs)} faults, one-sided {level:.0%} bound {low:+.0%} "
            f"({verdict}; {LABEL})")


def dropped(rows: list[dict]) -> list[str]:
    out = defaultdict(list)
    for r in rows:
        if r["state"] != "ok":
            out[r["state"]].append(r["session"])
    return [f"left out, {why}: {' '.join(sorted(x))}" for why, x in sorted(out.items())]


def compare(s: dict, level: float) -> str:
    rows, arms = rows_of(s), s["arms"]
    out = [f"{s['name']}: {s['config']['model']}, effort {s['config']['effort']}, faults by {s['rule']} ({LABEL})", "",
           *arm_table(rows, arms), "", *(difference(rows, a, level) for a in arms if a != "bare")]
    n = sum(r["from"] != s["name"] for r in rows)
    if n:
        out.append(f"{n} bare sessions are reused; their cost was paid before. One baseline used many times has one "
                   "noise: re-run bare before you believe a small gain.")
    rates = {a: fault_rates(rows, a) for a in arms}
    out += ["", "| fault | " + " | ".join(arms) + " |", "|" + "---|" * (len(arms) + 1)]
    out += [f"| {f} | " + " | ".join(_tally(rates[a][f]) if f in rates[a] else "-" for a in arms) + " |"
            for f in s["faults"]]
    return "\n".join([*out, "", *dropped(rows)])


def missed(s: dict) -> list[str]:
    return [f for f, x in fault_rates(rows_of(s), "bare").items() if mean(x) < 1]


def calibrate(s: dict) -> str:
    rows = rows_of(s)
    rates = fault_rates(rows, "bare")
    per = {f: mean(x) for f, x in rates.items()}
    if not per:
        return "\n".join(["no graded bare session", *dropped(rows)])
    m = mean(per.values())
    se = (mean((x - m) ** 2 for x in per.values()) / max(1, len(per) - 1)) ** 0.5
    where = "inside" if BAND[0] <= m <= BAND[1] else "OUTSIDE"
    groups = {"always missed": [f for f in per if per[f] == 0], "sometimes missed": [f for f in per if 0 < per[f] < 1],
              "never missed": [f for f in per if per[f] == 1]}
    out = [f"{s['name']}: bare, {s['config']['model']}, effort {s['config']['effort']} ({LABEL})",
           (f"catch rate {m:.0%} over {len(per)} faults (standard error {se:.0%}), {where} the 30 to 70 % band; "
           f"the largest gain that could show is {1 - m:+.0%}")]
    out += [f"{k:<17}{len(v):>3}  {' '.join(f'{f}({_tally(rates[f])})' for f in v)}" for k, v in groups.items()]
    out.append("WARNING, regression to the mean: a fault that bare missed once may be caught next time, with no help. "
               f"Choose with `plan --faults missed:{s['name']}`: it bars these sessions from the baseline and re-runs bare.")
    return "\n".join([*out, *dropped(rows)])
