"""SR-2005 — round-5 analysis (PREREGISTRATION_R5.md + amendment 1). Committed before any ballot was read.

usage: analyze_r5.py <arms_r5.json> <forfeits.json> PAIRS=<pairs_root>:<run_dir>[+<run_dir>] ...

arms_r5.json: {"<circuit>": {"<ARM>_<caller>": "<project dir with _eval/>"}} where ARM is A, E4 or E5 and
caller is fable | opus | sonnet; on daq_node A_opus and A_sonnet point at Fable's A (the cross-caller row).
Each PAIRS argument is one compose_pairs.py root (its key.json names fixtures "<circuit>__<caller>" and
arms "A" | "E4" | "E5") with the judge_api.py run dirs holding its STD and MIR ballots. Both orders are
pooled per judge (analyze_designs.judge_vote: strict plurality, else TIE); the panel is >= 2 judges
agreeing, else TIE (analyze_designs.panel_vote). PCB fab-legal veto as in rounds 3 and 4: if exactly one
side is netlist-exact AND 0 DRC errors AND 0 unconnected, it wins regardless. Forfeits (no project) lose.
forfeits.json: [[circuit, modality, "<ARM>_<caller>", reason], ...].
"""
import collections
import glob
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze_designs import load_design, judge_vote, panel_vote  # noqa: E402

CALLERS = ("fable", "opus", "sonnet")
CIRCUITS = ("rp2040_min", "afe4ch", "daq_node")


def metrics(arms, circuit, arm_caller):
    p = Path(arms[circuit][arm_caller], "_eval", "summary.json")
    return json.loads(p.read_text()) if p.exists() else {}


def fab_legal(arms, circuit, arm_caller):
    m = metrics(arms, circuit, arm_caller)
    return bool(m.get("netlist_exact")) and m.get("drc_errors", 1) == 0 and m.get("unconnected", 1) == 0


def main(argv):
    arms = json.loads(Path(argv[0]).read_text())
    forfeits = json.loads(Path(argv[1]).read_text()) if os.path.exists(argv[1]) else []
    rows, controls, usd = [], [], 0.0
    for spec in argv[2:]:
        root, _, runs = spec.partition(":")
        key = json.loads(Path(root, "key.json").read_text())
        ballots, reasons, _ = load_design(runs)
        for run in runs.split("+"):
            for f in glob.glob(f"{run}/**/api_run.json", recursive=True):
                usd += json.loads(Path(f).read_text()).get("usd_total", 0.0)
        judges = sorted(ballots)
        for pid, k in sorted(key.items()):
            circuit, caller = k["fixture"].split("__", 1)
            missing = [j for j in judges if pid not in ballots[j]]
            side = {"LEFT": k["left"], "RIGHT": k["right"], "TIE": "TIE"}
            votes = {j: side[judge_vote(ballots, j, pid)] for j in judges if pid in ballots[j]}
            pv = side[panel_vote(ballots, pid)] if not missing else "MISSING"
            split = " ".join(f"{j}=" + "".join(v[0] for _, v in ballots[j][pid]) for j in judges if pid in ballots[j])
            if k["control"]:
                controls.append({"root": root, "pair": pid, "panel": pv, "votes": votes, "split": split})
                continue
            la, lb = f"{k['left']}_{caller}", f"{k['right']}_{caller}"
            veto = None
            if k["modality"] == "pcb":
                fa, fb = fab_legal(arms, circuit, la), fab_legal(arms, circuit, lb)
                if fa != fb:
                    veto = k["left"] if fa else k["right"]
            why = next((r for _, r in reasons[judges[0]].get(pid, [])), "") if judges else ""
            rows.append({"root": os.path.basename(root.rstrip("/")), "pair": pid, "circuit": circuit, "caller": caller,
                         "modality": k["modality"], "left": k["left"], "right": k["right"], "votes": votes,
                         "split": split, "judges": pv, "veto": veto, "final": veto or pv, "why": why[:160]})
    for c, m, arm, why in forfeits:
        a, caller = arm.split("_", 1)
        other = "A" if a == "E5" else "E5"
        rows.append({"root": "forfeit", "pair": f"forfeit_{c}_{m}_{arm}", "circuit": c, "caller": caller, "modality": m,
                     "left": a, "right": other, "votes": {}, "split": "", "judges": "forfeit", "veto": None,
                     "final": other, "why": why})

    def cell(r):
        return f"{r['caller']} {r['circuit']} {r['modality']}"

    def fmt(r):
        vs = collections.Counter(r["votes"].values())
        s = f"E5 {vs.get('E5', 0)} / {r['left'] if r['left'] != 'E5' else r['right']} " \
            f"{vs.get(r['left'] if r['left'] != 'E5' else r['right'], 0)} / tie {vs.get('TIE', 0)}"
        v = f"{r['final']}" + (f" (veto; judges {r['judges']})" if r["veto"] and r["veto"] != r["judges"] else "")
        return f"{v} [{s}; {r['split']}]"

    print("## Controls (pixel-identical)")
    fp = collections.Counter()
    panel_fp = collections.defaultdict(int)
    for c in controls:
        for j, v in c["votes"].items():
            fp[j] += v != "TIE"
        panel_fp[c["root"]] += c["panel"] != "TIE"
    print(f"- {len(controls)} controls; per-judge false preferences {dict(fp)}; panel false preferences per pairs root "
          f"{ {os.path.basename(k.rstrip('/')): v for k, v in panel_fp.items()} }")
    for c in controls:
        if c["panel"] != "TIE":
            print(f"  - PANEL PREFERENCE on control {c['pair']} in {c['root']}: {c['panel']} [{c['split']}] — batch not trusted")

    print("\n## Q1 — the SR-1852 gate: E5 vs the same caller's A")
    gate = [r for r in rows if {r["left"], r["right"]} == {"E5", "A"}
            and not (r["circuit"] == "daq_node" and r["caller"] != "fable")]
    beats = sum(r["final"] == "E5" for r in gate)
    ties = sum(r["final"] == "TIE" for r in gate)
    print(f"- cells: {len(gate)} (pre-registered: 14); E5 beats A: {beats}; E5 ties or beats A: {beats + ties}; "
          f"gate (>= 7 ties-or-beats): {'MET' if beats + ties >= 7 else 'NOT MET'}")
    print("| caller | circuit | schematic | PCB |\n|---|---|---|---|")
    for caller in CALLERS:
        for circuit in CIRCUITS:
            rs = {r["modality"]: r for r in gate if r["caller"] == caller and r["circuit"] == circuit}
            if rs:
                print(f"| {caller} | {circuit} | {fmt(rs['schematic']) if 'schematic' in rs else '–'} | "
                      f"{fmt(rs['pcb']) if 'pcb' in rs else '–'} |")
    for r in gate:
        if r["final"] == "TIE":
            print(f"- TIE cell: {cell(r)} [{r['split']}]")
    cross = [r for r in rows if {r["left"], r["right"]} == {"E5", "A"} and r["circuit"] == "daq_node" and r["caller"] != "fable"]
    if cross:
        print("\n### daq_node cross-caller (E5_opus / E5_sonnet vs Fable's A; not in the gate)")
        for r in cross:
            print(f"- {cell(r)}: {fmt(r)}")

    print("\n## Q2 — direction: E5 vs the same caller's E4")
    sec = [r for r in rows if {r["left"], r["right"]} == {"E5", "E4"}]
    for mod in ("schematic", "pcb", "all"):
        rs = [r for r in sec if mod == "all" or r["modality"] == mod]
        w = sum(r["final"] == "E5" for r in rs); t = sum(r["final"] == "TIE" for r in rs); l = len(rs) - w - t
        dec = w + l
        print(f"- {mod}: E5 wins {w}, ties {t}, E4 wins {l} of {len(rs)}; majority of decided pairs: "
              f"{'E5' if dec and w > dec / 2 else 'E4' if dec and l > dec / 2 else 'none'}")
    print("| caller | circuit | schematic | PCB |\n|---|---|---|---|")
    for caller in CALLERS:
        for circuit in CIRCUITS:
            rs = {r["modality"]: r for r in sec if r["caller"] == caller and r["circuit"] == circuit}
            if rs:
                print(f"| {caller} | {circuit} | {fmt(rs['schematic']) if 'schematic' in rs else '–'} | "
                      f"{fmt(rs['pcb']) if 'pcb' in rs else '–'} |")

    print("\n## Q3 — objective metrics (harness/evaluate.py)")
    print("| circuit | caller | arm | netlist exact | ERC err | DRC err | unconnected | parity | fab-clean | lex nospec |\n|---|---|---|---|---|---|---|---|---|---|")
    for circuit in CIRCUITS:
        for caller in CALLERS:
            for arm in ("E5", "E4", "A"):
                k = f"{arm}_{caller}"
                if k not in arms.get(circuit, {}):
                    continue
                m = metrics(arms, circuit, k)
                if not m:
                    print(f"| {circuit} | {caller} | {arm} | no project | | | | | forfeit | |")
                    continue
                print(f"| {circuit} | {caller} | {arm} | {m.get('netlist_exact')} | {m.get('erc_errors')} | {m.get('drc_errors')} | "
                      f"{m.get('unconnected')} | {m.get('parity_items')} | {'yes' if fab_legal(arms, circuit, k) else 'no'} | {m.get('score_lex_nospec')} |")
    e5 = [(c, k) for c in CIRCUITS for k in arms.get(c, {}) if k.startswith("E5_")]
    print(f"- fab-clean E5 boards: {sum(fab_legal(arms, c, k) for c, k in e5)} of {len(e5)} (round 4: 3 of 9)")

    print(f"\n## Judging cost: ${usd:.2f} (api_run.json totals over every run given)")
    print("\n## Every scored pair")
    for r in rows:
        print(f"- {r['root']} {r['pair']} {cell(r)} {r['left']} vs {r['right']}: {fmt(r)} — {r['why']}")


if __name__ == "__main__":
    main(sys.argv[1:])
