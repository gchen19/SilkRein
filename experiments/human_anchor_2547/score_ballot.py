"""SR-2547 — score the second engineer ballot against the judge panel.

usage: score_ballot.py [ANSWERS.json] [--key F] [--natural-ballots DIR] [--planted-ballots DIR]
                       [--allow-synthetic]

ANSWERS defaults to ~/silkroute-eval-data/pcb_anchor2_2547/answers/pcb_anchor2_answers.json, the
file the ballot page downloads. The key is the committed sealed/key.json; the judge ballots are the
committed panel-stack ones (stimulus_2541 for arm pairs, judge_planted_defects_2542/judging/stack_v1
for planted pairs). Point --planted-ballots / --natural-ballots at a later re-judge (SR-2559) to score
against that instead: ballots are found by fixture and arms, not by pair id.

Prints, in this order: one row per pair; human vs judge agreement by pair class with an exact
(Clopper-Pearson) 95 % interval, the 13-pair first anchor (SR-2139) beside it and pooled; the human's
detection rate on planted defects beside the panel's on the same pairs; the identical pairs; time.

"agree" is the same answer of three (one side, the other, TIE). "tie-move" is one says TIE and the
other names a side; "flip" is opposite sides. The first anchor used the same three outcomes.

An answers file carrying "synthetic": true is refused without --allow-synthetic, and every table it
produces is headed SYNTHETIC: it exists to test this script, never as a result.
"""
from __future__ import annotations

import argparse
import collections
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import anchor_lib as L  # noqa: E402

DEFAULT_ANSWERS = Path.home() / "silkroute-eval-data/pcb_anchor2_2547/answers/pcb_anchor2_answers.json"
DESIGNS = ("panel", "opus", "sonnet", "fable")
GROUPS = [("fab-clean, 2-layer", ("fabclean_2L",)), ("fab-clean, 4-layer", ("fabclean_4L",)),
          ("near-clean, 4-layer", ("nearclean_4L",)), ("planted, panel saw it", ("planted_seen",)),
          ("planted, panel tied", ("planted_missed",)),
          ("all fab-clean arm pairs", ("fabclean_2L", "fabclean_4L")),
          ("all arm pairs", ("fabclean_2L", "fabclean_4L", "nearclean_4L")),
          ("all planted pairs", ("planted_seen", "planted_missed")),
          ("ALL (controls excluded)", ("fabclean_2L", "fabclean_4L", "nearclean_4L", "planted_seen", "planted_missed"))]


def classify(vote, human):
    if vote == human:
        return "agree"
    return "flip" if "TIE" not in (vote, human) else "tie-move"


def load(answers_f, key_f, natural, planted):
    """One record per ballot pair: the pre-registered pair, the human's answer and the judges', all
    in the pair's own side names."""
    ans = json.loads(Path(answers_f).read_text())
    key = json.loads(Path(key_f).read_text())
    pairs = json.loads((HERE / "pairs.json").read_text())
    by_id = {p["id"]: p for p in pairs["pairs"]}
    if ans.get("ballot_id") != pairs["ballot_id"]:
        raise SystemExit(f"{answers_f} is ballot {ans.get('ballot_id')!r}, not {pairs['ballot_id']!r}")
    unknown = sorted(set(ans.get("answers", {})) - set(key))
    if unknown:
        raise SystemExit(f"{answers_f} answers pairs the key does not have: {unknown}")
    rows = []
    for pid, k in key.items():
        pair, a = by_id[k["pair"]], ans.get("answers", {}).get(pid)
        human = None
        if a and a.get("vote") in ("A", "B", "TIE"):
            human = "TIE" if a["vote"] == "TIE" else k[a["vote"]]
        rows.append({"pid": pid, "pair": pair, "key": k, "human": human, "raw": (a or {}).get("vote"),
                     "reason": (a or {}).get("reason", ""), "seconds": (a or {}).get("seconds"),
                     "judge": L.judge_votes(pair, natural, planted)})
    return ans, rows


def tally(rows, classes, design):
    c = collections.Counter()
    for r in rows:
        if r["pair"]["class"] in classes and r["human"] and r["judge"]:
            c[classify(r["judge"][design], r["human"])] += 1
    return c


def first_anchor():
    """{design: Counter} on the 13 PCB pairs of the SR-2139 ballot (round-4 boards, three-panel image)."""
    from anchor_breakdown import breakdown
    _, tallies = breakdown(*L.FIRST_ANCHOR)
    return {d: tallies[(d, "pcb")] for d in DESIGNS}


def report(ans, rows, out=print):
    synthetic = bool(ans.get("synthetic"))
    tag = "SYNTHETIC — NOT A RESULT — " if synthetic else ""
    answered = [r for r in rows if r["human"]]
    out(f"# {tag}second engineer ballot (SR-2547): {len(answered)} of {len(rows)} pairs answered")
    missing = [r["pid"] for r in rows if not r["human"]]
    if missing:
        out(f"unanswered: {' '.join(missing)}")
    unjudged = [r["pid"] for r in rows if not r["judge"] and r["pair"]["class"] != "control"]
    if unjudged:
        out(f"no judge ballots (left out of agreement, counted nowhere): {' '.join(unjudged)}")
    out("")
    out("| pair | class | layers | what | A | B | human | panel | opus | sonnet | fable | vs panel | human's reason |")
    out("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        p, j = r["pair"], r["judge"] or {}
        cls = classify(j["panel"], r["human"]) if j and r["human"] else ""
        out(f"| {r['pid']} | {p['class']} | {p['layers']} | {p['id']} | {r['key']['A']} | {r['key']['B']} | "
            f"**{r['human'] or '—'}** | " + " | ".join(j.get(d, "—") for d in DESIGNS) + f" | {cls} | {r['reason']} |")

    out("")
    out(f"## {tag}agreement, human vs judge (both orders; agree / tie-move / flip, then agree with its exact 95 % interval)")
    out("| pairs | n | " + " | ".join(DESIGNS) + " | panel agree |")
    out("|---|---|" + "---|" * (len(DESIGNS) + 1))
    for name, classes in GROUPS:
        cs = {d: tally(rows, classes, d) for d in DESIGNS}
        n = sum(cs["panel"].values())
        out(f"| {name} | {n} | " + " | ".join(f"{c['agree']} / {c['tie-move']} / {c['flip']}" for c in cs.values())
            + f" | {L.rate(cs['panel']['agree'], n)} |")
    first, new = first_anchor(), {d: tally(rows, GROUPS[-1][1], d) for d in DESIGNS}
    n1, n2 = sum(first["panel"].values()), sum(new["panel"].values())
    out(f"| first anchor (SR-2139), {n1} PCB pairs | {n1} | "
        + " | ".join(f"{c['agree']} / {c['tie-move']} / {c['flip']}" for c in first.values())
        + f" | {L.rate(first['panel']['agree'], n1)} |")
    out(f"| pooled, first + ALL | {n1 + n2} | "
        + " | ".join(f"{first[d]['agree'] + new[d]['agree']} / {first[d]['tie-move'] + new[d]['tie-move']} / "
                     f"{first[d]['flip'] + new[d]['flip']}" for d in DESIGNS)
        + f" | {L.rate(first['panel']['agree'] + new['panel']['agree'], n1 + n2)} |")
    out("")
    out("The pooled row adds two different instruments (round-4 boards on the three-panel image under the "
        "pre-SR-2145 prompt; these pairs on the panel stack). Read it as a count, not as one agreement rate.")
    arm = [r for r in rows if r["pair"]["class"] in GROUPS[6][1] and r["human"] and r["judge"]]
    if arm:
        decided = [r for r in arm if r["human"] != "TIE"]
        same = sum(r["judge"]["panel"] == r["human"] for r in decided)
        out(f"Arm pairs the human decided: {len(decided)} of {len(arm)}; panel on the same side "
            f"{L.rate(same, len(decided))}, opposite {sum(classify(r['judge']['panel'], r['human']) == 'flip' for r in decided)}.")

    out("")
    out(f"## {tag}planted defects: does the human prefer the unchanged board?")
    out("| pairs | n | human: unchanged / TIE / the planted board | human detection | panel on the same pairs |")
    out("|---|---|---|---|---|")
    for name, classes in (("panel saw it (stack_v1)", ("planted_seen",)), ("panel tied (stack_v1)", ("planted_missed",)),
                          ("all planted", ("planted_seen", "planted_missed"))):
        rs = [r for r in rows if r["pair"]["class"] in classes and r["human"]]
        h = collections.Counter(r["human"] for r in rs)
        pj = [r["judge"]["panel"] for r in rs if r["judge"]]
        out(f"| {name} | {len(rs)} | {h['clean']} / {h['TIE']} / {h['defect']} | {L.rate(h['clean'], len(rs))} | "
            f"{L.rate(pj.count('clean'), len(pj))} |")
    out("")
    out("Preferring the unchanged board is not yet detection: read each reason below against what was planted "
        "(SR-2542 counted a ballot as detected only when its reason names the change). `names it?` is "
        "planted.py's keyword rule, a first pass to correct by hand.")
    sys.path.insert(0, str(L.PLANTED))
    from planted import names_defect
    out("| pair | layers | planted | priority | human | names it? | panel (ballots of 6 preferring the unchanged board, at registration) | human's reason |")
    out("|---|---|---|---|---|---|---|---|")
    for r in rows:
        p = r["pair"]
        if p["class"].startswith("planted"):
            hint = "" if not r["reason"] else "yes" if names_defect(p["defect"], r["reason"]) else "no"
            out(f"| {r['pid']} | {p['layers']} | {p['defect']} {p['magnitude']} | {p['priority']} | {r['human'] or '—'} | {hint} | "
                f"{(r['judge'] or {}).get('panel', '—')} ({p['clean_ballots_at_registration']}) | {r['reason']} |")

    out("")
    out(f"## {tag}identical pairs (the human's own false-preference floor)")
    ctrl = [r for r in rows if r["pair"]["class"] == "control"]
    fp = sum(r["raw"] in ("A", "B") for r in ctrl)
    out(f"{fp} preference on {sum(bool(r['raw']) for r in ctrl)} answered identical pairs "
        f"({', '.join(r['pid'] + '=' + (r['raw'] or '—') for r in ctrl)}). The panel: 0 of 24 on the panel stack "
        "(stimulus_2541 16, planted stack_v1 8).")
    secs = [r["seconds"] for r in answered if r["seconds"]]
    if secs:
        out("")
        out(f"Time on pairs: {sum(secs) / 60:.0f} min total, median {statistics.median(secs):.0f} s per pair.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("answers", nargs="?", default=str(DEFAULT_ANSWERS))
    ap.add_argument("--key", default=str(HERE / "sealed/key.json"))
    ap.add_argument("--natural-ballots", default=str(L.NATURAL_BALLOTS))
    ap.add_argument("--planted-ballots", default=str(L.PLANTED_BALLOTS))
    ap.add_argument("--allow-synthetic", action="store_true")
    a = ap.parse_args(argv)
    if not Path(a.answers).exists():
        raise SystemExit(f"no answers file at {a.answers} — download it from the ballot page and put it there")
    ans, rows = load(a.answers, a.key, a.natural_ballots, a.planted_ballots)
    if ans.get("synthetic") and not a.allow_synthetic:
        raise SystemExit(f"REFUSED: {a.answers} is marked synthetic (a test input, not a ballot); --allow-synthetic to run it")
    return report(ans, rows)


if __name__ == "__main__":
    sys.exit(main())
