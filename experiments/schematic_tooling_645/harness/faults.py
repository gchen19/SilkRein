"""How often each fault the owner named occurs, on all 24 sheets of stage 1: faults.py WORK [--json FILE]

"Wired" means joined by drawn wire, not by a label. Pieces and the rules O4 to O6 come from the owner-rule checker in the pinned
instrument tree WORK/trees/<sha>; put its packages/*/src and experiments/rule_layout on PYTHONPATH (as run_free.env_for does).
"""
import argparse
import json
from pathlib import Path

import owner_rules as O

SMALL = ["jetson_agx_thor_baseboard_usb_hub_blk4", "solar_charger_charge_and_usb_pd_blk2"]
FIXTURES = ["afe4ch", "rs485_node", "rp2040_min", "daq_node", *SMALL]
FILTERS = {"afe4ch": ("J1", ["R1", "R5", "R9", "R13"]), "rs485_node": ("J4", ["R12", "R13"])}
ESD = {"rp2040_min": ("J1", "U4"), "daq_node": ("J1", "U4")}


def wired(view, a, b):
    """{shared signal net: whether a wire joins the two parts on it}; VBUS and grounds are left out."""
    at = {}
    for (ref, pad), pin in view.pin.items():
        if ref in (a, b) and (net := view.n.net_of.get((ref, pad))) and net != "VBUS" and not O.is_ground_net(net):
            at.setdefault(net, {}).setdefault(ref, set()).add(pin.comp)
    return {net: bool(x[a] & x[b]) for net, x in at.items() if len(x) == 2}


def faults(sch, spec, fixture):
    """{fault: True (present) | False}, only for faults that can occur on this circuit."""
    view, rules = O.View(sch, spec), O.check(sch, spec)
    names = {"O4": "decoupling capacitor not tied to its chip", "O5": "feedback or regulator output not wired", "O6": "pull-up or pull-down not wired to its pin"}
    out = {text: not rules[k]["ok"] for k, text in names.items() if rules[k]["checked"] and rules[k]["applicable"]}
    if "Y1" in view.n.parts:
        out["crystal not wired to the chip"] = not all(wired(view, "Y1", "U1").values())
    if fixture in ESD:
        out["protection diode not wired to its connector"] = not all(wired(view, *ESD[fixture]).values())
    if fixture in FILTERS:
        con, parts = FILTERS[fixture]
        out["input filter not wired to its connector"] = not all(all(wired(view, con, r).values()) for r in parts)
    out["ground written as text"] = any(O.is_ground_net(o.name or "") for o, _ in view.sh.labels)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("work", type=Path)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    rows = {}
    for caller in ("opus", "sonnet"):
        for f in FIXTURES:
            for arm in "PA":
                d = a.work / "arms" / f"{arm}_{caller}" / f
                rows[f"{arm}_{caller}/{f}"] = faults(d / f"{f}.kicad_sch", json.loads((d / f"{f}.spec.json").read_text()), f)
    print("| fault | P | A |\n|---|---|---|")
    for text in dict.fromkeys(t for r in rows.values() for t in r):
        n = {arm: [r[text] for k, r in rows.items() if k[0] == arm and text in r] for arm in "PA"}
        print(f"| {text} | {sum(n['P'])} of {len(n['P'])} | {sum(n['A'])} of {len(n['A'])} |")
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1) + "\n")


if __name__ == "__main__":
    main()
