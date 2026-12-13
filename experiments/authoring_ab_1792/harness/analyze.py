"""SR-1798 — pre-registered analysis. Fixed before any verdict is read.

usage: analyze.py <pairs_dir> <metrics.json>
Reads <pairs_dir>/key.json and judges/j1.json, j2_mirrored.json, j3.json
(each {pair_id: "LEFT"|"RIGHT"|"TIE"}); j2 saw side-swapped images, so its letters flip.
metrics.json: {"<circuit>": {"<arm>": <_eval/summary.json contents>}}.
"""
import collections, json, sys

pairs_dir, metrics = sys.argv[1], json.load(open(sys.argv[2]))
key = json.load(open(f"{pairs_dir}/key.json"))
FLIP = {"LEFT": "RIGHT", "RIGHT": "LEFT", "TIE": "TIE"}
ballots = {
    "j1": json.load(open(f"{pairs_dir}/judges/j1.json")),
    "j2": {k: FLIP[v] for k, v in json.load(open(f"{pairs_dir}/judges/j2_mirrored.json")).items()},
    "j3": json.load(open(f"{pairs_dir}/judges/j3.json")),
}


def arm_of(pid, side):
    return key[pid]["left"] if side == "LEFT" else key[pid]["right"] if side == "RIGHT" else "TIE"


def fab_legal(circuit, arm):
    m = metrics[circuit][arm]
    return bool(m.get("netlist_exact")) and m.get("drc_errors", 1) == 0 and m.get("unconnected", 1) == 0


rows, ctrl_false = [], collections.Counter()
for pid, k in sorted(key.items()):
    votes = [arm_of(pid, b[pid]) for b in ballots.values()]
    if k["control"]:
        for j, v in zip(ballots, votes):
            ctrl_false[j] += v != "TIE"
        continue
    c = collections.Counter(votes)
    top, n = c.most_common(1)[0]
    winner = top if n >= 2 else "TIE"
    veto = None
    if k["modality"] == "pcb":
        la, lb = fab_legal(k["circuit"], k["left"]), fab_legal(k["circuit"], k["right"])
        if la != lb:
            veto = k["left"] if la else k["right"]
    rows.append({**k, "pair": pid, "votes": votes, "judges": winner, "fab_veto_winner": veto,
                 "final": veto or winner})

print("## Controls (identical pairs): false preferences per judge", dict(ctrl_false))
for modality in ("schematic", "pcb"):
    print(f"\n## {modality}")
    print("| circuit | pair | votes | judges | fab-legal veto | final |")
    print("|---|---|---|---|---|---|")
    for r in rows:
        if r["modality"] == modality:
            print(f"| {r['circuit']} | {r['left']} vs {r['right']} | {' '.join(r['votes'])} | {r['judges']} | "
                  f"{r['fab_veto_winner'] or '—'} | **{r['final']}** |")
    wins = collections.Counter(r["final"] for r in rows if r["modality"] == modality and r["final"] != "TIE")
    print("wins by arm:", dict(wins))


def h2h(a, b, modality):
    out = []
    for r in rows:
        if r["modality"] == modality and {r["left"], r["right"]} == {a, b}:
            out.append(r["final"])
    return out


print("\n## Pre-registered questions (per circuit final verdicts)")
for q, (a, b, mod) in {"S1 hand vs MCP one-shot (schematic)": ("A", "B", "schematic"),
                        "S2 hand vs agent+MCP (schematic)": ("A", "C", "schematic"),
                        "P1 hand-routed vs autorouted, same hand placement": ("A", "D", "pcb"),
                        "P2a hand vs MCP one-shot (pcb)": ("A", "B", "pcb"),
                        "P2b hand vs agent+MCP (pcb)": ("A", "C", "pcb"),
                        "P2c hybrid vs agent+MCP (pcb)": ("D", "C", "pcb"),
                        # supplementary (deviation): B after one error-driven spec fix, afe4ch only
                        "S1r hand vs MCP one-shot-after-fix (schematic)": ("A", "Br", "schematic"),
                        "P2ar hand vs MCP one-shot-after-fix (pcb)": ("A", "Br", "pcb")}.items():
    print(f"- {q}: {h2h(a, b, mod)}")
json.dump(rows, open(f"{pairs_dir}/verdicts.json", "w"), indent=1)
