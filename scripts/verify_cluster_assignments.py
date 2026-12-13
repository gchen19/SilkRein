"""Seam A verification: confirm cluster assignments produce non-zero cross-cluster
nets per sheet (the measurable outcome named in the design plan).

Loads solar_charger/extracted_with_purposes.json + cluster_assignments.json,
then invokes hierarchy._cross_cluster_nets against the two assignment regimes:

  BEFORE: every part on a sheet has subsystem = sheet_name → 0 cross-cluster nets
  AFTER:  parts have finer cluster names → N cross-cluster nets

Prints the delta. This is the Seam A success criterion from
~/.claude/plans/investigation-design-a-spicy-moonbeam.md.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "kicad_mcp"))

from kicad_mcp.authoring.pcb_writer import CircuitSpec, NetSpec, PartSpec
from kicad_mcp.authoring.sch.hierarchy import _cross_cluster_nets

SOURCE = REPO / "solar_charger" / "extracted_with_purposes.json"
ASSIGN = REPO / "solar_charger" / "cluster_assignments.json"


def circuit_from_sheet(sheet_data: dict) -> CircuitSpec:
    parts = [
        PartSpec(
            ref=p["ref"],
            value=p.get("value", ""),
            footprint=p.get("footprint", ""),
            at_mm=tuple(p.get("at_mm") or (0.0, 0.0)),
            rotation_deg=p.get("rotation_deg", 0.0),
            symbol=p.get("lib_id", ""),
        )
        for p in sheet_data["parts"]
    ]
    nets = [
        NetSpec(
            name=n["name"],
            nodes=[(r, str(pad)) for r, pad in n["nodes"]],
        )
        for n in sheet_data["nets"]
    ]
    return CircuitSpec(parts=parts, nets=nets)


def main() -> int:
    corpus = json.loads(SOURCE.read_text())
    assigns = json.loads(ASSIGN.read_text())

    print("Cross-cluster nets — before vs after Seam A")
    print("=" * 60)
    total_before, total_after = 0, 0
    for sheet_name, sheet_data in corpus["sheets"].items():
        circuit = circuit_from_sheet(sheet_data)
        refs = [p.ref for p in circuit.parts]

        before_map = {r: sheet_name for r in refs}
        before = _cross_cluster_nets(circuit, before_map)

        after_map = assigns["sheets"].get(sheet_name, {})
        after = _cross_cluster_nets(circuit, after_map)

        print(f"\n{sheet_name}:")
        print(f"  before (single cluster=sheet): {len(before)} cross-cluster nets")
        print(f"  after  (net-affinity Seam A) : {len(after)} cross-cluster nets")
        print(f"  delta                        : +{len(after) - len(before)}")
        if after:
            print(f"  sample after-nets (up to 10) : "
                  f"{sorted(list(after))[:10]}")
        total_before += len(before)
        total_after += len(after)

    print("\n" + "=" * 60)
    print(f"TOTAL: {total_before} → {total_after} cross-cluster nets")
    return 0 if total_after > total_before else 1


if __name__ == "__main__":
    sys.exit(main())
