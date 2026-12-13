# ldo_3v3_board — the hand-built A/B reference for part-level flow (SR-834)

A complete AMS1117-3.3 LDO passthrough board, hand-authored **outside
SilkRoute** on 2026-08-03 (generator source at
`~/kicad_handmade/ldo_3v3`; only `kicad-cli`, stock libraries,
and the Python stdlib). It exists here because the hand sheet was judged
plainly better-looking than sch_gd's output for the same circuit, while the
sch_gd output scored **lethal 0 / HARD 0** — the qualities that make the hand
sheet better were unmeasured. Issues SR-827–SR-832 + SR-834 came out of that A/B.

What the hand sheet does that the emitted one didn't:

- **Flow**: reads J1 (in) → C1 → U1 → C2 → R1/D1 → J2 (out), left to right,
  on ONE horizontal rail row (`y = 88.9`). sch_gd put the input header
  bottom-right and the output header top. → SR-834 (R13 part-level flow).
- **Regularity**: every part top on one row, every GND drop aligned below.
  → SR-830 (consensus snapping), SR-831 (AlignConstraint + regularity metrics).
- **Adjacency**: R1 sits directly above D1 with a drawn wire; sch_gd split the
  2-node LED_A net into a floating label pair. → SR-687 (motifs place).

Spec-only for now (like `signal_chain_3block`): NOT in
`test_sch_gd_scorecard._FIXTURES` — `hand_wired.kicad_sch` is the hand-built
sheet, kept as the enrollment-ready gold. The R13 mechanism tests in
`test_sch_gd_scaffold.py` assert the x-order directly. Enroll it in the
scorecard once the regularity metrics (SR-831) exist to measure the remaining
gap.

Every non-ground net carries `driver` (`VIN: J1/1`, `+3V3: U1/2`,
`LED_A: R1/2`) so R13 fires; GND is deliberately undriven per the R12/R13
convention (ground spans the sheet and carries no left-right intent).
