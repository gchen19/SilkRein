# max38641 — PCB placement reference (user hand layout)

MAX38641, a 1.8–5.5 V input, 330 nA Iq nanoPower **synchronous buck** in a 6-pin
**SOT-23-6** (no exposed pad, single GND pin). The u4 cluster part of
solar_charger. Added 2026-06-25 as a **user-authored** gold — the human improved
on what the pipeline's `cluster_output_caps` placer produced and the result
scores **1.000** rule-compliance (the auto board: 0.948–0.959).

## Why this gold is here (what it stresses)

A buck whose **OUT (sense) pin sits on the opposite IC side from the SW node** —
the case where "OUT close to COUT", "COUT close to the inductor", and "CIN close
to IN/GND" all pull in different directions. The auto placer keeps the inductor +
COUT in a west-side in-line chain and leaves the OUT pin ~9 mm from COUT; the
user **flipped the cluster to the OUT-pin (east) side**, placing the inductor
*north* of the IC so its VOUT pad faces COUT, and got:

| relationship | auto | this gold |
|---|---|---|
| OUT pin ↔ COUT | 9.27 mm | **1.74 mm** |
| COUT ↔ inductor | 2.14 mm | 2.47 mm |
| CIN GND leg (IN↔GND bridge) | 4.49 mm | **1.55 mm** |
| VOUT MST (rule 3) | 12.88 mm | **5.21 mm** |
| SW node | 1.86 mm | 2.70 mm (the one trade) |
| placement score | 0.948 | **1.000** |

The lesson it encodes: **compaction + rule-sense beat figure-faithfulness** — a
slightly longer SW node (still ≪ the floor) bought a much shorter Kelvin sense
and a tight input loop, and the cluster is more compact with the low-priority
pins (RSEL R1, EN R2) fanned outward. So max38641 is gated on RULE-COMPLIANCE
(`_CONSIDERATIONS_NAMES` / `test_layout_considerations.py`), not on reproducing
this exact figure (it ships no `intent_ref`; gold-resemblance is a wide drift
guard).

## Files
- `good_placement.kicad_pcb` — the user's hand layout (routed, 4-layer, planes;
  0 unrouted / 0 DRC after refill). Board outline is arbitrary — the placement is
  the reference, not the board size.
- `spec.json` — the max38641 circuit (CIN, 2×COUT, 2.2 µH inductor, RSEL, EN
  pull), the same spec `tests/max38641_build.py::spec()` builds from.
- `derived_reference.json` — the frozen gold (`placement_suite.derive_gold`):
  poses + columns/chains/interchangeable groups. Drift-guarded by
  `test_derived_reference_matches_frozen`.

The recipe (`kicad_mcp/authoring/recipes/library/max38641.json`) carries the p17
"PCB Layout and Routing" guidelines as `layout_considerations`; this board is the
hand reference those rules are validated against.
