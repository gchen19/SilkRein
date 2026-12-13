"""SR-3260 — how many panel builds re-ran the schematic stage for a spec whose schematic
inputs had not changed?

Reads ``builds_index.json`` (``index_builds.py``). For every build that ran the
schematic stage (not ``schematic=False``, not ``reuse_schematic=True``), compares its
spec with the earlier builds of the SAME run (one MCP server process, one project):

  identical    the whole spec was sent before
  moved        only part ``at_mm`` and the top-level ``board`` block differ. NOT the same
               as "the sheet is unchanged": ``at_mm`` seeds the schematic placer.
               ``moved_check.py`` rebuilds each such pair and compares the sheets.
  re-posed     only board keys differ, ``rotation_deg`` (or ``pcb_at_mm`` / ``locked`` /
               ``side``) among them. The netlist is the same, but ``rotation_deg`` DOES
               change the sheet sch_gd draws, so today these are different drawings of
               the same circuit.

``same netlist_hash`` counts every build whose ``lockfile.netlist_hash_for`` fingerprint
(what ``reuse_schematic`` compares) was already seen in the run.

    python rebuilds.py builds_index.json
"""
from __future__ import annotations

import hashlib
import json
import sys

MOVED_KEYS = ("at_mm",)
BOARD_KEYS = ("at_mm", "rotation_deg", "pcb_at_mm", "locked", "side")


def _h(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:12]


def schematic_key(spec: dict, drop: tuple = BOARD_KEYS) -> str:
    parts = [{k: v for k, v in p.items() if k not in drop} for p in spec["parts"]]
    rest = {k: v for k, v in spec.items() if k not in ("parts", "board")}
    return _h({"parts": parts, "rest": rest})


def netlist_hash(spec: dict) -> str:
    """The same fields ``lockfile.netlist_hash_for`` fingerprints."""
    parts = sorted((str(p.get("ref")), str(p.get("value", "")), str(p.get("footprint", "")),
                    str(p.get("symbol", "")), str(p.get("sheet", "")))
                   for p in spec.get("parts", []))
    nets = sorted((str(n.get("name")), sorted((str(a), str(b)) for a, b in n.get("nodes", [])))
                  for n in spec.get("nets", []))
    return _h({"parts": parts, "nets": nets})


def main() -> None:
    rows = json.load(open(sys.argv[1]))
    seen: dict = {}
    tally = {"first": [0, 0.0], "identical": [0, 0.0], "moved": [0, 0.0],
             "re-posed": [0, 0.0], "changed": [0, 0.0], "same netlist_hash": [0, 0.0]}
    skipped = [0, 0.0]
    for r in rows:
        inp = r["input"]
        spec = inp["spec"] if isinstance(inp["spec"], dict) else json.loads(inp["spec"])
        if "parts" not in spec or inp.get("schematic") is False or inp.get("reuse_schematic"):
            skipped[0] += 1
            skipped[1] += r["duration_s"]
            continue
        run = seen.setdefault(r["run"], {"full": set(), "moved": set(), "sch": set(),
                                         "net": set()})
        full, sch, net = _h(spec), schematic_key(spec), netlist_hash(spec)
        moved = schematic_key(spec, MOVED_KEYS)
        kind = ("identical" if full in run["full"] else "moved" if moved in run["moved"]
                else "re-posed" if sch in run["sch"]
                else "changed" if run["full"] else "first")
        tally[kind][0] += 1
        tally[kind][1] += r["duration_s"]
        if net in run["net"]:
            tally["same netlist_hash"][0] += 1
            tally["same netlist_hash"][1] += r["duration_s"]
        run["full"].add(full)
        run["moved"].add(moved)
        run["sch"].add(sch)
        run["net"].add(net)
    total = sum(r["duration_s"] for r in rows)
    print(f"{len(rows)} build_project calls, {total:.0f} s")
    print(f"  not counted (schematic=False / reuse_schematic / probe): {skipped[0]}, "
          f"{skipped[1]:.0f} s")
    for kind, (n, s) in tally.items():
        print(f"  {kind:18s} {n:3d} builds  {s:7.0f} s  {100 * s / total:4.1f} % of build time")
    reuse = [(r["scenario"], r["n"], r["duration_s"], r["ok"]) for r in rows
             if r["input"].get("reuse_schematic")]
    print("  reuse_schematic=True was passed in:", reuse)


if __name__ == "__main__":
    main()
