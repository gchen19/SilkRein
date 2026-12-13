"""SR-1963 — round-4 analysis (PREREGISTRATION_R4.md). Committed before any verdict was read.
Ballots, majority, fab-legal veto and forfeits are analyze_r3.py's, unchanged; only the tables differ.

usage: analyze_r4.py <pairs_dir> <sealed_dir> <arms_r3.json>
pairs_dir/batch{1,2}/judges/{j1,j2_mirrored,j3}.json (+ *.model.txt); sealed_dir/key.json, forfeits.json.
Verdict per pair: arm with >= 2 of 3 votes, else TIE. PCB fab-legal veto: if exactly one side is
netlist-exact AND 0 DRC errors AND 0 unconnected, it wins regardless. Forfeits (no output) lose.
"""
import collections, glob, json, os, sys

pairs_dir, sealed, arms_path = sys.argv[1:4]
key = json.load(open(f"{sealed}/key.json"))
forfeits = json.load(open(f"{sealed}/forfeits.json"))
arms = json.load(open(arms_path))
FLIP = {"LEFT": "RIGHT", "RIGHT": "LEFT", "TIE": "TIE"}


def metrics(circuit, arm):
    return json.load(open(f"{arms[circuit][arm]}/_eval/summary.json"))


def fab_legal(circuit, arm):
    m = metrics(circuit, arm)
    return bool(m.get("netlist_exact")) and m.get("drc_errors", 1) == 0 and m.get("unconnected", 1) == 0


ballots, models = collections.defaultdict(dict), {}
for b in sorted(glob.glob(f"{pairs_dir}/batch*")):
    for j, fname in (("j1", "j1.json"), ("j2", "j2_mirrored.json"), ("j3", "j3.json")):
        d = json.load(open(f"{b}/judges/{fname}"))
        ballots[j].update({k: (FLIP[v] if j == "j2" else v) for k, v in d.items()})
        mf = f"{b}/judges/{j}.model.txt"
        if os.path.exists(mf):
            models.setdefault(j, set()).add(open(mf).read().strip())

rows, ctrl = [], collections.Counter()
for pid, k in sorted(key.items()):
    side = {"LEFT": k["left"], "RIGHT": k["right"], "TIE": "TIE"}
    votes = {j: side[ballots[j][pid]] for j in ballots}
    if k["control"]:
        for j, v in votes.items():
            ctrl[j] += v != "TIE"
        continue
    c = collections.Counter(votes.values()); top, n = c.most_common(1)[0]
    judges = top if n >= 2 else "TIE"
    veto = None
    if k["modality"] == "pcb":
        la, lb = fab_legal(k["circuit"], k["left"]), fab_legal(k["circuit"], k["right"])
        if la != lb:
            veto = k["left"] if la else k["right"]
    rows.append({**k, "pair": pid, "votes": votes, "judges": judges, "veto": veto, "final": veto or judges})

print("judge models:", {j: sorted(v) for j, v in models.items()})
print("controls — false preferences per judge:", dict(ctrl), f"(of {sum(1 for k in key.values() if k['control'])} each)")
agree = collections.Counter()
for r in rows:
    for j, v in r["votes"].items():
        agree[j] += v == r["judges"]
print("agreement with the panel majority:", {j: f"{n}/{len(rows)}" for j, n in agree.items()})


def verdict(circuit, modality, a, b):
    for r in rows:
        if r["circuit"] == circuit and r["modality"] == modality and {r["left"], r["right"]} == {a, b}:
            vs = "".join({a: "a", b: "b"}.get(v, "t") for v in r["votes"].values())
            return f"{r['final']}" + (f" (veto; judges {r['judges']})" if r["veto"] and r["veto"] != r["judges"] else "") + f" [{vs}]"
    for c, m, pair, why in forfeits:
        if c == circuit and m == modality and pair == f"{a} vs {b}":
            # the winner is the side that HAS output (fix: this used to credit the first-named arm)
            winner = a if a in arms.get(circuit, {}) else b
            return f"{winner} by forfeit ({why})"
    return "—"


CALLERS = (("fable", "E4", "A", "E"), ("opus", "E4_opus", "A_opus", "E_opus"),
           ("sonnet", "E4_sonnet", "A_sonnet", "E_sonnet"), ("haiku", "E4_haiku", "A_haiku", "E_haiku"))


def final(circuit, modality, a, b):
    """'a' | 'b' | 'TIE' | None (pair not judged)."""
    for r in rows:
        if r["circuit"] == circuit and r["modality"] == modality and {r["left"], r["right"]} == {a, b}:
            return {a: "a", b: "b"}.get(r["final"], "TIE")
    return None


print("\n## Q1 — primary: E4_m vs the same caller's committed A. Cell = winner [votes a/b/t: a = E4]")
print("| caller | circuit | schematic | PCB |")
print("|---|---|---|---|")
q1 = collections.Counter()
for m, e4, a, _e3 in CALLERS:
    for c in ("rp2040_min", "afe4ch") + (("daq_node",) if m == "fable" else ()):
        print(f"| {m} | {c} | {verdict(c, 'schematic', e4, a)} | {verdict(c, 'pcb', e4, a)} |")
        if m != "haiku":
            for mod in ("schematic", "pcb"):
                q1[final(c, mod, e4, a)] += 1
n = sum(q1.values())
print(f"\nQ1 gate (capable callers, {n} cells): E wins {q1['a']}, ties {q1['TIE']}, A wins {q1['b']}"
      f" -> E ties or beats A on {q1['a'] + q1['TIE']} of {n} (gate: >= 7 of 14; round 3: 0 of 14)")
print("\n## daq_node cross-caller rows (the only committed A is Fable's) — not in the gate")
for e4 in ("E4_opus", "E4_sonnet"):
    print(f"- {e4} vs A (Fable): schematic {verdict('daq_node', 'schematic', e4, 'A')}; pcb {verdict('daq_node', 'pcb', e4, 'A')}")
print("\n## Q2 — secondary: E4_m vs the same caller's round-3 E. Cell = winner [votes a/b/t: a = E4]")
print("| caller | circuit | schematic | PCB |")
print("|---|---|---|---|")
q2 = collections.Counter()
for m, e4, _a, e3 in CALLERS:
    for c in ("rp2040_min", "afe4ch") + (("daq_node",) if m == "fable" else ()):
        fs = [final(c, mod, e4, e3) for mod in ("schematic", "pcb")]
        if fs == [None, None]:
            continue
        print(f"| {m} | {c} | {verdict(c, 'schematic', e4, e3)} | {verdict(c, 'pcb', e4, e3)} |")
        q2.update(f for f in fs if f)
print(f"\nQ2: E4 wins {q2['a']}, ties {q2['TIE']}, round-3 E wins {q2['b']} (of {sum(q2.values())} pairs)")
print("\n## Q3 — fab-clean new E boards (exact netlist, 0 DRC errors, 0 unconnected)")
for c in ("rp2040_min", "afe4ch", "daq_node"):
    for m, e4, _a, _e3 in CALLERS:
        if e4 in arms.get(c, {}):
            s = metrics(c, e4)
            print(f"- {c} {m}: {'FAB-CLEAN' if fab_legal(c, e4) else 'not clean'} (netlist_exact {s.get('netlist_exact')},"
                  f" ERC {s.get('erc_errors')}, DRC {s.get('drc_errors')}, unconnected {s.get('unconnected')}, parity {s.get('parity_items')})")
json.dump(rows, open(f"{pairs_dir}/verdicts.json", "w"), indent=1)
