"""SR-3115 — the proposed PCB judge wording against the current one, on the second engineer ballot's pairs.

usage: score_3115.py [--fable-queue]

Runs from the repo alone. Reads the engineer's answers from
experiments/human_anchor_2547/reasons_coded.json, the current-prompt ballots where they are
committed (judging/stimulus_2541, judge_planted_defects_2542/judging/stack_v1, and p10 from
ballots/p10_current here) and the proposed-prompt ballots from ballots/proposed here. The same pair
images were judged under both prompts (assemble.py), so a pair's LEFT and RIGHT are the same boards
in both columns.

A judge's vote is its two orders when they agree, else TIE; the panel is >= 2 of the three judges,
else TIE (judge-schematic skill). Where a judge was not bought for a pair under the proposed prompt
(PREREGISTRATION.md, "What was cut") its cell is `·` and the panel cell lists every verdict the
missing ballots could still produce.

--fable-queue prints only the pre-registered purchase order of the pairs whose panel verdict Opus
and Sonnet leave open, as ids of the proposed batch. It reads no key.
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
ANCHOR = REPO / "experiments/human_anchor_2547"
sys.path.insert(0, str(ANCHOR))
import anchor_lib as L  # noqa: E402
from analyze_designs import load_design, plurality  # noqa: E402  (anchor_lib puts harness/ on the path)

JUDGES = (("j1", "opus"), ("j2", "sonnet"), ("j3", "fable"))
NEW = f"{HERE / 'ballots/proposed/std'}+{HERE / 'ballots/proposed/mir'}"
P10 = f"{HERE / 'ballots/p10_current/std'}+{HERE / 'ballots/p10_current/mir'}"
SEEN = ("p11", "p14", "p05", "p16")       # planted pairs the current panel prefers the unchanged board on
FLIP = {"LEFT": "RIGHT", "RIGHT": "LEFT", "TIE": "TIE"}
MENTIONS = {    # does a reason use the words of a proposed line? (a count of words, not of decisions)
    "pour / emissions (line 1)": r"pour|emission|radiat|return path",
    "enclosure / edge (line 2)": r"enclosure|housing|mechanical|which edge|board size|footprint of the board",
    "decap on the back (line 3)": r"(back|bottom|underside|B\.Cu|under (the|its) (IC|MCU|chip)).{0,60}(decoupl|cap)|(decoupl|cap).{0,60}(back|bottom|underside|B\.Cu)",
    "measurement would settle it (line 4)": r"measur|simulat|impedance|cannot (be )?(settle|tell|judge)|can't (settle|tell)",
    "scale / legibility (line 4)": r"scale|resolution|too small|illegible|hard to read|cannot (read|resolve|distinguish)|indistinguishable",
    # added after the ballots were read (not pre-registered): the criterion line 2 tells the judge to discount
    "compact / board size (post hoc)": r"compact|smaller board|larger board|spread|sprawl",
}


def hits(rx, reasons):
    return sum(bool(re.search(rx, w, re.IGNORECASE)) for w in reasons)


def classify(vote, human):
    if vote == human:
        return "agree"
    return "flip" if "TIE" not in (vote, human) else "tie-move"


def judge_vote(ballots, j, pid):
    """The judge's both-order vote, or None unless both orders were bought."""
    got = ballots.get(j, {}).get(pid, [])
    return plurality([v for _, v in got]) if len({o for o, _ in got}) == 2 else None


def panel_set(votes):
    """Every panel verdict three judges could reach, given the votes in hand (None = not bought)."""
    out = set()
    for fill in ("LEFT", "RIGHT", "TIE"):
        vs = [v or fill for v in votes]
        top, n = collections.Counter(vs).most_common(1)[0]
        out.add(top if n >= 2 else "TIE")
        if None not in votes:
            break
    return out


def orders(ballots, j, pid):
    got = dict(ballots.get(j, {}).get(pid, []))
    return "".join(got.get(o, "·")[0] for o in "om")


def fable_queue(new, key_ids):
    """Proposed-batch ids still open after Opus and Sonnet, in the pre-registered order. The order
    file (pairs/proposed/fable_order.json) was written by assemble time from the ballot ids alone."""
    order = json.loads((HERE / "pairs/proposed/fable_order.json").read_text())
    out = []
    for q in order:
        o, s = judge_vote(new, "j1", q), judge_vote(new, "j2", q)
        if o is None or s is None:
            raise SystemExit(f"{q}: Opus and Sonnet are not both in yet")
        if judge_vote(new, "j3", q) is None and len(panel_set([o, s, None])) > 1:
            out.append(q)
    return out


def usd(paths):
    rows = []
    for f in sorted(paths):
        d = json.loads(Path(f).read_text())
        for r in d.get("runs", []):
            bs = [b for b in d["ballots"] if b["batch"] == r["batch"]]
            rows.append({"run": str(Path(f).parent.relative_to(HERE)), "judges": ",".join(sorted(set(r["judges"].values()))),
                         "max_tokens": r["max_tokens"], "requests": r["requests"], "bound": r["worst_case_usd"],
                         "billed": sum(b["usd"] for b in bs), "failed": sum(1 for b in bs if b["failure"]),
                         "max_out": max((b.get("output_tokens", 0) for b in bs), default=0),
                         "sha": r["system_sha256"]["pcb"][:8]})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--fable-queue", action="store_true")
    a = ap.parse_args(argv)
    new, new_why, _ = load_design(NEW)
    if a.fable_queue:
        print(" ".join(fable_queue(new, None)))
        return 0
    out = print
    key = json.loads((HERE / "pairs/proposed/key.json").read_text())
    coded = {c["pair"]: c for c in json.loads((ANCHOR / "reasons_coded.json").read_text())["pairs"]}
    ballot_pid = {k["pair"]: p for p, k in json.loads((ANCHOR / "sealed/key.json").read_text()).items()}
    old_cache = {}

    def old_of(q):
        """(ballots, reasons, pid) of the current-prompt run a proposed pair's images came from."""
        src = key[q]["source"]
        if src["set"] == "p10_current":
            spec = P10
        else:
            spec = L.judge_root({"set": src["set"]}, L.NATURAL_BALLOTS, L.PLANTED_BALLOTS)[1]
        if spec not in old_cache:
            old_cache[spec] = load_design(spec)[:2]
        return (*old_cache[spec], src["pid"])

    rows = []
    for q, k in sorted(key.items()):
        side = {"LEFT": k["left"], "RIGHT": k["right"], "TIE": "TIE", None: None}
        if k["control"]:
            side = {"LEFT": "LEFT", "RIGHT": "RIGHT", "TIE": "TIE", None: None}
        ob, owhy, opid = old_of(q)
        r = {"q": q, "k": k, "pid": ballot_pid.get(k["fixture"], "ctl"), "side": side,
             "human": coded.get(k["fixture"], {}).get("human"),
             "old": {n: side[judge_vote(ob, j, opid)] for j, n in JUDGES},
             "new": {n: side[judge_vote(new, j, q)] for j, n in JUDGES},
             "old_orders": {n: orders(ob, j, opid) for j, n in JUDGES},
             "new_orders": {n: orders(new, j, q) for j, n in JUDGES},
             "old_why": {n: owhy.get(j, {}).get(opid, []) for j, n in JUDGES},
             "new_why": {n: new_why.get(j, {}).get(q, []) for j, n in JUDGES}}
        raw_old = [judge_vote(ob, j, opid) for j, _ in JUDGES]
        raw_new = [judge_vote(new, j, q) for j, _ in JUDGES]
        r["old_panel"] = {side[v] for v in panel_set(raw_old)}
        r["new_panel"] = {side[v] for v in panel_set(raw_new)}
        rows.append(r)
    real = sorted((r for r in rows if not r["k"]["control"]), key=lambda r: r["pid"])
    ctrl = [r for r in rows if r["k"]["control"]]

    def cell(v):
        return "·" if v is None else v

    def pcell(s):
        return next(iter(s)) if len(s) == 1 else "{" + " / ".join(sorted(s)) + "}"

    out("## Spend (from each run's api_run.json)")
    out("| run | judges | prompt | max_tokens | ballots | worst-case bound | billed | failed | largest output |")
    out("|---|---|---|---|---|---|---|---|---|")
    ledger = usd(glob.glob(f"{HERE}/ballots/*/*/batch1/api_run.json"))
    for x in ledger:
        out(f"| {x['run']} | {x['judges']} | {x['sha']} | {x['max_tokens']} | {x['requests']} | ${x['bound']:.4f} | "
            f"${x['billed']:.4f} | {x['failed']} | {x['max_out']} |")
    out(f"| total | | | | {sum(x['requests'] for x in ledger)} | ${sum(x['bound'] for x in ledger):.4f} | "
        f"${sum(x['billed'] for x in ledger):.4f} | {sum(x['failed'] for x in ledger)} | |")

    out("\n## Identical controls (ballots as seen: original order, mirrored order; T = TIE, · = not bought)")
    out("| control | layers | current: opus | sonnet | fable | proposed: opus | sonnet | fable | proposed panel |")
    out("|---|---|---|---|---|---|---|---|---|")
    for r in ctrl:
        out(f"| {r['k']['fixture']} | {'4' if 'daq' in r['k']['fixture'] else '2'} | "
            + " | ".join(r["old_orders"][n] for _, n in JUDGES) + " | "
            + " | ".join(r["new_orders"][n] for _, n in JUDGES) + f" | {pcell(r['new_panel'])} |")
    for label, which in (("current", "old_orders"), ("proposed", "new_orders")):
        got = [c for r in ctrl for n in r[which].values() for c in n if c != "·"]
        out(f"{label}: {sum(c != 'T' for c in got)} of {len(got)} control ballots off TIE.")

    out("\n## Pairs (sides in the pair's own names; `{a / b}` = the unbought ballots decide between these)")
    out("| pair | class | engineer | current: panel | opus | sonnet | fable | proposed: panel | opus | sonnet | fable |")
    out("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in real:
        out(f"| {r['pid']} | {r['k']['class']} | **{r['human']}** | {pcell(r['old_panel'])} | "
            + " | ".join(cell(r["old"][n]) for _, n in JUDGES) + f" | {pcell(r['new_panel'])} | "
            + " | ".join(cell(r["new"][n]) for _, n in JUDGES) + " |")

    out("\n## Agreement with the engineer, per judge in both orders (agree / tie-move / flip)")
    out("| judge | pairs | current prompt | proposed prompt |")
    out("|---|---|---|---|")
    for _, n in JUDGES:
        both = [r for r in real if r["old"][n] is not None and r["new"][n] is not None]
        for label, rs in ((f"{len(both)} judged under both", both),
                          ("without p10", [r for r in both if r["pid"] != "p10"])):
            co = collections.Counter(classify(r["old"][n], r["human"]) for r in rs)
            cn = collections.Counter(classify(r["new"][n], r["human"]) for r in rs)
            out(f"| {n} | {label} ({len(rs)}) | {co['agree']} / {co['tie-move']} / {co['flip']} | "
                f"{cn['agree']} / {cn['tie-move']} / {cn['flip']} |")

    out("\n## Proposed against current, the same judge on the same image")
    out("| judge | pairs | same vote | to TIE | from TIE | opposite side | TIEs current → proposed | two orders agree current → proposed |")
    out("|---|---|---|---|---|---|---|---|")
    for _, n in JUDGES:
        rs = [r for r in rows if r["old"][n] is not None and r["new"][n] is not None]
        c = collections.Counter(
            "same" if r["old"][n] == r["new"][n] else "to" if r["new"][n] == "TIE" else "from" if r["old"][n] == "TIE" else "opp"
            for r in rs)
        cons = {w: sum(len(set(r[w][n])) == 1 for r in rs) for w in ("old_orders", "new_orders")}
        out(f"| {n} | {len(rs)} | {c['same']} | {c['to']} | {c['from']} | {c['opp']} | "
            f"{sum(r['old'][n] == 'TIE' for r in rs)} → {sum(r['new'][n] == 'TIE' for r in rs)} | "
            f"{cons['old_orders']} → {cons['new_orders']} |")
    moved = [(r, n) for r in rows for _, n in JUDGES
             if r["old"][n] is not None and r["new"][n] is not None and r["old"][n] != r["new"][n]]
    for r, n in moved:
        out(f"- {r['pid']} {r['k']['fixture']} — {n}: {r['old'][n]} ({r['old_orders'][n]}) → {r['new'][n]} ({r['new_orders'][n]})")

    out("\n## The panel under the proposed prompt, and the pre-registered rule")
    det = [r for r in real if len(r["new_panel"]) == 1]
    out(f"Panel verdict fixed by the ballots in hand on {len(det)} of {len(real)} pairs and "
        f"{sum(len(r['new_panel']) == 1 for r in ctrl)} of {len(ctrl)} controls.")
    r19 = [r for r in real if r["pid"] != "p10"]

    def bounds(rs, what):
        lo = sum(all(classify(v, r["human"]) == what for v in r["new_panel"]) for r in rs)
        hi = sum(any(classify(v, r["human"]) == what for v in r["new_panel"]) for r in rs)
        return lo, hi
    co = collections.Counter(classify(pcell(r["old_panel"]), r["human"]) for r in r19)
    (alo, ahi), (flo, fhi) = bounds(r19, "agree"), bounds(r19, "flip")
    out(f"- current panel vs the engineer, 19 pairs: {co['agree']} / {co['tie-move']} / {co['flip']}")
    out(f"- proposed panel vs the engineer, 19 pairs: agree between {alo} and {ahi}; flips between {flo} and {fhi}")
    c_off = [r["k"]["fixture"] for r in ctrl if r["new_panel"] != {"TIE"}]
    seen = [r for r in real if r["pid"] in SEEN]
    lost = [r["pid"] for r in seen if "clean" not in r["new_panel"]]
    open_seen = [r["pid"] for r in seen if r["new_panel"] != {"clean"} and "clean" in r["new_panel"]]
    planted_pref = [r["pid"] for r in real if r["k"]["class"].startswith("planted") and r["new_panel"] == {"defect"}]

    def verdict(fail, undecided):
        return "FAIL" if fail else "open" if undecided else "pass"
    clauses = [
        ("1. every identical control is a panel TIE",
         verdict(any(r["new_panel"].isdisjoint({"TIE"}) for r in ctrl), c_off), c_off),
        ("2. no planted pair lost (p05 p11 p14 p16 stay with the unchanged board; no panel prefers a planted board)",
         verdict(lost or planted_pref, open_seen or [r["pid"] for r in real if r["k"]["class"].startswith("planted")
                                                     and "defect" in r["new_panel"]]), lost + planted_pref + open_seen),
        (f"3. agree with the engineer on at least {co['agree']} of the 19", verdict(ahi < co["agree"], alo < co["agree"]), [f"{alo}–{ahi}"]),
        ("4. at most 2 flips against the engineer", verdict(flo > 2, fhi > 2), [f"{flo}–{fhi}"]),
    ]
    for name, v, note in clauses:
        out(f"- {name}: **{v}** {' '.join(note)}")
    vs = [v for _, v, _ in clauses]
    out("- rule: **" + ("FAIL — recorded as measured and rejected" if "FAIL" in vs else
                        "OPEN — the unbought ballots decide; not adopted" if "open" in vs else "PASS") + "**")
    missing = [(r["pid"], n) for r in rows for _, n in JUDGES if r["new"][n] is None]
    out(f"- ballots not bought under the proposed prompt: {2 * len(missing)} "
        f"({', '.join(sorted({n for _, n in missing}))}; pairs {' '.join(sorted({p for p, _ in missing}))})")

    out("\n## Does a reason use the proposed lines' words? (share of reasons, the same judge and pairs under both prompts)")
    out("| words | " + " | ".join(f"{n} current → proposed" for _, n in JUDGES) + " |")
    out("|---|" + "---|" * len(JUDGES))
    for label, rx in MENTIONS.items():
        cells = []
        for _, n in JUDGES:
            rs = [r for r in rows if r["old"][n] is not None and r["new"][n] is not None]
            o = [w for r in rs for _, w in r["old_why"][n]]
            w2 = [w for r in rs for _, w in r["new_why"][n]]
            cells.append(f"{hits(rx, o)}/{len(o)} → {hits(rx, w2)}/{len(w2)}")
        out(f"| {label} | " + " | ".join(cells) + " |")

    out("\n## Every TIE ballot under the proposed prompt, with its reason")
    for r in real + ctrl:
        for j, n in JUDGES:
            for o, v in new.get(j, {}).get(r["q"], []):
                if v == "TIE":
                    why = dict(new_why.get(j, {}).get(r["q"], [])).get(o, "")
                    out(f"- {r['pid']} {r['k']['fixture']} — {n}, {'mirrored' if o == 'm' else 'original'} order: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
