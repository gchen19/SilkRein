"""SR-1810 — round-3 analysis (PREREGISTRATION_R3.md + amendment 1). Written before any verdict was read.

usage: analyze_r3.py <pairs_dir> <sealed_dir> <arms_r3.json>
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


print("\n## Per-model E vs A (the SR-1817 input). Cell = winner [votes a/b/t: a = first-named arm]")
print("| caller model | circuit | schematic A vs E | PCB A vs E |")
print("|---|---|---|---|")
for m, (A, E) in (("fable", ("A", "E")), ("opus", ("A_opus", "E_opus")), ("sonnet", ("A_sonnet", "E_sonnet")), ("haiku", ("A_haiku", "E_haiku"))):
    for c in ("rp2040_min", "afe4ch") + (("daq_node",) if m == "fable" else ()):
        print(f"| {m} | {c} | {verdict(c, 'schematic', A, E)} | {verdict(c, 'pcb', A, E)} |")
print("\n## Caller dependence (swept arm vs its Fable counterpart)")
print("| circuit | pair | schematic | PCB |")
print("|---|---|---|---|")
for c in ("rp2040_min", "afe4ch"):
    for m in ("opus", "sonnet", "haiku"):
        for x in ("A", "E"):
            print(f"| {c} | {x}_{m} vs {x} | {verdict(c, 'schematic', f'{x}_{m}', x)} | {verdict(c, 'pcb', f'{x}_{m}', x)} |")
print("\n## Fable E vs round-2 arms")
for c in ("rp2040_min", "afe4ch"):
    print(f"- {c}: sch E vs C {verdict(c, 'schematic', 'E', 'C')}; pcb E vs C {verdict(c, 'pcb', 'E', 'C')}; pcb E vs D2 {verdict(c, 'pcb', 'E', 'D2')}")
print("\n## daq_node (scale)")
for mod, prs in (("schematic", (("A", "Br"), ("A", "E"), ("Br", "E"))), ("pcb", (("A", "Br"), ("A", "E"), ("A", "D2"), ("Br", "E"), ("Br", "D2"), ("E", "D2")))):
    for a, b in prs:
        print(f"- {mod} {a} vs {b}: {verdict('daq_node', mod, a, b)}")
json.dump(rows, open(f"{pairs_dir}/verdicts.json", "w"), indent=1)
