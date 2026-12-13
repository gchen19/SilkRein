# sch_gd multi-group lane arbiter — dedicated-session handoff (2026-06-09)

The single blocked dependency that gates **#6** (composition de-crowd) and **#7** (gate-drive
fanout) from the `sch_gd_authoring_improvements_kickoff_2026-06-08.md` loop. Five core items shipped;
these two need this subsystem. This note distills four failed in-loop attempts so the dedicated
session starts from the design, not the obstacles.

## The problem (one sentence)

A small IC with **all signal pins on one edge** (a `Conn_01x0N` / fine-pitch package) accrues
multiple part *groups* — input caps, output caps, an FB/output divider, a status/gate-drive branch —
that all attach to the **same pin column**, so the cluster placer (which only separates whole
subsystem boxes) leaves them crowding the shared edge: net labels over pin text, and rail nets that
must span both sides of the IC routing **through its body** (`wtb`/`wob` the router can't fix).

Two live fixtures (both electrically clean today; the gap is legibility + body-cuts):
- `regulator_with_fb_and_indicator` (after the shipped FB-divider slice): residual `wtb=1`/`wob=1`
  (VOUT spans left caps → right divider through U1) + soft 11 (VIN/VOUT/PGIND labels over pin text).
- `mosfet_gate_drive`: gate-drive chain (GPIO→Rg→Q1.gate + Rpd) and the load chain
  (Q1.drain→D1→Rs→+12V) share `Q1`; fanning the gate-drive strands the load → HARD 3.

## What the 4 in-loop attempts proved (don't repeat these)

1. **Compose existing levers** (`pin_anchor + stat_fanout`) → regulator HARD 0→3. The groups fight
   at the shared edge (the orient×mirror bug class). The arbiter must be ONE coordinated pass, not a
   lever stack.
2. **Naive gate-drive fanout** (relocate Rg+Q1 beside GPIO) → mosfet HARD 0→3 (subsystem boxes
   overlap; load stranded). A motif's transistor can't move without its load chain + box bounds.
3. **Early cap co-placement** (in the `if pin_anchor:` block) → silently overwritten by the later
   block-pack + decap-de-collision passes. Placement ORDER is load-bearing.
4. **Late cap co-placement** (after the fanout, excluded from decap de-collision) → survives to the
   router but does NOT clear the body-cut (the residual cut isn't the cap wire; VOUT genuinely needs
   both IC sides) and pushes soft 11→13. A last-actor nudge can't solve a global lane assignment.

Conclusion: the fix is **global lane assignment computed up front**, then placed as a coherent unit
that downstream passes respect (excluded from de-collision, like `coupled_decaps` / `bypass_owned`).

## Design sketch (the arbiter)

1. **Detect the multi-group IC.** An IC (≥3-pin, non-transistor) whose pins host ≥2 distinct
   *groups*, where a group is: {input caps}, {output caps}, {a divider — see `_has_fb_divider`},
   {a status/gate-drive branch — see the reverted `_detect_gate_drive_motif` (clean, fires only on
   mosfet)}. Reuse the existing motif detectors.
2. **Assign lanes along the pin column.** Since "distinct sides" is impossible on a 1-row connector,
   partition the pin column into contiguous *bands* and assign each group the band nearest its pins,
   so each group's net stays on one side of the IC body (no through-body span). The divider keeps
   the FB pin band; output caps share the VOUT band ADJACENT to it (this is the unsolved VOUT-lane);
   input caps the VIN band; the indicator/gate-drive the status band.
3. **Place each group as a coherent sub-layout** (stack/fan) within its lane, AND co-relocate any
   shared downstream chain (the mosfet load D1/Rs with Q1) so nothing is stranded; grow/clamp the
   subsystem box to contain the result without overlapping neighbours.
4. **Run as a single late actor**, BEFORE routing, and EXCLUDE every part it placed from the decap
   de-collision + block-pack re-placement (add a `lane_owned` set alongside `coupled_decaps`).
5. **Gate via the shared `_override_holds`** + a STRICT trigger (fires only on the multi-group IC),
   so the rest of the corpus stays byte-identical (the discipline every shipped lever followed).

## Acceptance / golds

- `regulator`: lethal/HARD/`wtb`/`wob` all 0 (soft cosmetic may remain); hand-author the gold.
- `mosfet_gate_drive`: gate-drive fanned beside GPIO AND the load chain intact, no box overlap.
- Corpus: scorecard + scaffold byte-identical on the other fixtures (STRICT trigger).
- ⚠ Both golds are flagged *aspirational* in the kickoff Tier 4 — author as xfail first, ratchet
  only once the arbiter genuinely produces them. Watch C1/SR-41 routing nondeterminism (place
  deterministically; don't rely on post-route nudges).

## Reusable pieces already in the tree

- `glue._has_fb_divider` (shipped, regulator-only) — the divider group detector.
- `glue._override_holds` (shipped) — the acceptance guard.
- The reverted-but-clean `_detect_gate_drive_motif` design (zero over-firing) — see kickoff §7.
- The fanout column math in `_fanout_indicator_motif` — lane placement primitive.
- The `coupled_decaps` / `bypass_owned` exclusion pattern in the cap-de-collision (`_run_once`).
