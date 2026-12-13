"""SR-2547 — the pre-registered pair list of the second engineer ballot, as a function of the tree.

usage: select_pairs.py [--check]        writes pairs.json beside this file (--check: compare only)

Reads committed things only: the stimulus_2541 pair keys and ballots, each arm's
eval_summary.json, the planted-defect manifest and its stack_v1 ballots. The rule (also in
PREREGISTRATION.md, which is the text to cite):

  fabclean_2L   both boards 0 DRC errors, 0 unconnected, exact netlist; 2-layer; judged under the
                panel stack. Per circuit, a seeded draw of 3: one the panel decided, one it tied,
                one from the rest.
  fabclean_4L   the same bar on the 4-layer circuit: every judged pair that clears it, plus every
                pair of two fab-clean 4-layer boards other than the A build that was never judged.
  nearclean_4L  judged 4-layer pairs with 0 DRC errors and an exact netlist on both sides and at
                most 4 unconnected items on either, without the A build (its inner layers are
                empty; the one fab-clean pair that has it is enough).
  planted_seen / planted_missed
                eight single-defect variants from the 13 judged on the panel stack, fixed by hand
                (PLANTED below): four the panel preferred the clean board on, four it tied.
  control       the two planted bases against themselves, one 2-layer and one 4-layer.
"""
from __future__ import annotations

import itertools
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import anchor_lib as L  # noqa: E402

SEED = 2547
BALLOT_ID = "pcb_anchor2_2547"
FOUR_LAYER = {"daq_node"}
NEAR_CLEAN_MAX_UNCONNECTED = 4
SETS = ("r7_primary_pcb", "r7_secondary_pcb", "r6_daq_fable", "xcaller_pcb")
# (board, variant, expected stack_v1 panel verdict). Seen = the panel preferred the clean board.
PLANTED = [
    ("rp2040_min", "gnd_pour_removed__all", "clean"),
    ("daq_node", "gnd_cut_usb__slot", "clean"),
    ("daq_node", "signal_on_plane__4_tracks", "clean"),
    ("rp2040_min", "decap_far__10mm", "clean"),
    ("rp2040_min", "open_net__long", "TIE"),
    ("daq_node", "open_net__short", "TIE"),
    ("daq_node", "decap_far__20mm", "TIE"),
    ("daq_node", "extra_vias__12", "TIE"),
]
CONTROLS = ("rp2040_min", "daq_node")


def natural_pool() -> list:
    """Every non-control pair judged under the panel stack, with both sides' fab verdicts."""
    pool = []
    for s in SETS:
        key = json.loads((L.NATURAL_BALLOTS / "pairs" / s / "key.json").read_text())
        for fixture in sorted({k["fixture"] for k in key.values() if not k["control"]}):
            circuit = fixture.split("__")[0]
            sides = {}
            for name, (arm, caller) in L.natural_sides(s, fixture).items():
                rel = L.arm_dir(circuit, arm, caller)
                sides[name] = {"arm": rel, "label": "A" if (arm, circuit) == ("A", "daq_node") else f"{arm}_{caller}", **L.eval_summary(rel)}
            pair = {"id": f"{circuit}__" + "~".join(sides[n]["label"] for n in sorted(sides)),
                    "circuit": circuit, "layers": 4 if circuit in FOUR_LAYER else 2,
                    "sides": sides, "judge": {"set": f"natural/{s}", "fixture": fixture}}
            pair["panel_at_registration"] = L.judge_votes(pair)["panel"]
            pool.append(pair)
    return pool


def select() -> dict:
    pool = natural_pool()
    out = []
    clean2 = [p for p in pool if p["layers"] == 2 and all(L.fab_clean(s) for s in p["sides"].values())]
    for circuit in sorted({p["circuit"] for p in clean2}):
        rng = random.Random(f"{SEED}:{circuit}")
        mine = sorted((p for p in clean2 if p["circuit"] == circuit), key=lambda p: p["id"])
        decided = [p for p in mine if p["panel_at_registration"] != "TIE"]
        tied = [p for p in mine if p["panel_at_registration"] == "TIE"]
        pick = [rng.choice(decided), rng.choice(tied)]
        pick.append(rng.choice([p for p in mine if p not in pick]))
        out += [{**p, "class": "fabclean_2L"} for p in pick]

    four = [p for p in pool if p["layers"] == 4]
    boards = {}
    for p in four:
        for s in p["sides"].values():
            boards[s["arm"]] = s
    for p in sorted(four, key=lambda p: p["id"]):
        sides = list(p["sides"].values())
        has_a = any(s["label"] == "A" for s in sides)
        if all(L.fab_clean(s) for s in sides):
            out.append({**p, "class": "fabclean_4L"})
        elif (not has_a and all(s["drc_errors"] == 0 and s["netlist_exact"] and s["unconnected"] <= NEAR_CLEAN_MAX_UNCONNECTED
                                for s in sides)):
            out.append({**p, "class": "nearclean_4L"})
    judged = {frozenset(s["arm"] for s in p["sides"].values()) for p in four}
    clean_boards = sorted(a for a, s in boards.items() if L.fab_clean(s) and s["label"] != "A")
    for a, b in itertools.combinations(clean_boards, 2):
        if frozenset((a, b)) not in judged:
            sides = {boards[x]["label"]: boards[x] for x in (a, b)}
            out.append({"id": "daq_node__" + "~".join(sorted(sides)), "circuit": "daq_node", "layers": 4,
                        "sides": sides, "judge": None, "panel_at_registration": None, "class": "fabclean_4L"})

    man = json.loads((L.PLANTED / "manifest.json").read_text())
    for board, vid, want in PLANTED:
        v = next(v for v in man["boards"][board]["variants"] if v["id"] == vid)
        pair = {"id": f"{board}__planted__{vid}", "circuit": board, "layers": len(man["boards"][board]["copper_layers"]),
                "sides": {"clean": {"planted": [board, "clean"], **_drc(man["boards"][board]["drc"])},
                          "defect": {"planted": [board, vid], **_drc(v["drc"])}},
                "judge": {"set": f"planted/{board}", "fixture": vid},
                "defect": v["defect"], "magnitude": v["magnitude"], "priority": v["priority"]}
        votes = L.judge_votes(pair)
        pair["panel_at_registration"] = votes["panel"]
        pair["clean_ballots_at_registration"] = sum(x == "clean" for b in votes["ballots"].values() for x in b)
        if votes["panel"] != want:
            raise SystemExit(f"{pair['id']}: stack_v1 panel is {votes['panel']}, the list expects {want}")
        pair["class"] = "planted_seen" if want == "clean" else "planted_missed"
        out.append(pair)
    for board in CONTROLS:
        out.append({"id": f"{board}__identical", "circuit": board, "layers": len(man["boards"][board]["copper_layers"]),
                    "sides": {"clean": {"planted": [board, "clean"], **_drc(man["boards"][board]["drc"])}},
                    "judge": None, "panel_at_registration": None, "class": "control"})
    for p in out:
        for s in p["sides"].values():
            s.pop("label", None)
    return {"ballot_id": BALLOT_ID, "seed": SEED, "pairs": out}


def _drc(d: dict) -> dict:
    return {"drc_errors": d["drc_errors"], "unconnected": d["unconnected"]}


def main(argv=None):
    text = json.dumps(select(), indent=1) + "\n"
    f = HERE / "pairs.json"
    if "--check" in (argv or sys.argv[1:]):
        if f.read_text() != text:
            raise SystemExit("pairs.json differs from what the rule selects on this tree")
        print("pairs.json matches the rule")
        return 0
    f.write_text(text)
    d = json.loads(text)
    for p in d["pairs"]:
        print(f"{p['class']:15} {p['layers']}L {p['id']:55} panel={p['panel_at_registration']}")
    print(len(d["pairs"]), "pairs ->", f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
