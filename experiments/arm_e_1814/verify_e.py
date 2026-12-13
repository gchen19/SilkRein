"""SR-1814 — independent verification of E outputs (the agent's own check does not count).

    python verify_e.py --split test          -> data/arm_E_test.jsonl

For each fixture: the agent's final build must exist, the agent's spec must keep
the original parts (ref, symbol, value, unit) and nets (name-free pin-set
partitions) unchanged, and the built sheet's kicad-cli netlist partitions must
equal the ORIGINAL fixture spec's. Anything else => parity False (a loss for E).
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SL = HERE.parent / "sealed_large_1777"
sys.path.insert(0, str(SL))
from parity import erc, partitions  # noqa: E402


def parts_sig(spec):
    return sorted((p["ref"], p["symbol"], p.get("value", ""), p.get("unit", 1)) for p in spec["parts"])


def nets_sig(spec):
    return sorted(sorted((r, str(p)) for r, p in n["nodes"]) for n in spec["nets"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="test")
    a = ap.parse_args()
    sealed = json.loads((SL / "sealed.json").read_text())
    out = HERE / "data" / f"arm_E_{a.split}.jsonl"
    out.parent.mkdir(exist_ok=True)
    rows = []
    for u in sealed["usable"]:
        if u["split"] != a.split:
            continue
        n = u["name"]
        orig = json.loads((SL / "fixtures" / n / "spec.json").read_text())
        d = HERE / "runs" / a.split / n
        sch, spec_p = d / "build" / f"{n}.kicad_sch", d / f"{n}.spec.json"
        row = {"name": n, "split": a.split}
        if not sch.exists() or not spec_p.exists():
            row.update(parity=False, error="no deliverable")
        else:
            spec = json.loads(spec_p.read_text())
            same = parts_sig(spec) == parts_sig(orig) and nets_sig(spec) == nets_sig(orig)
            par = partitions(orig, sch)
            row.update(**par, erc=erc(sch), spec_unchanged=same,
                       parity=same and par["matched"] == par["total"] and par["extra"] == 0)
        rows.append(row)
        print(f"{n:62s} parity={row['parity']} {row.get('matched')}/{row.get('total')} "
              f"extra={row.get('extra')} same_spec={row.get('spec_unchanged')} {row.get('error', '')}")
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))


if __name__ == "__main__":
    main()
