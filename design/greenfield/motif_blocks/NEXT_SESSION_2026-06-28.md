> **SUPERSEDED by `NEXT_SESSION_2026-06-29.md`** (session 14 closed every item below + the decap
> review). Kept for the per-item history; start from the 06-29 doc.

# Next-session kickoff — greenfield motif-blocks (forward from session 11)

**Branch:** `greenfield-sch-motifs` · **HEAD:** `028598f` (PUSHED) · sandbox
`experiments/greenfield_sch/`, worktree `~/SilkRoute-greenfield`.
**Eval:** `cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/_eval_corpus.py [oracle]`
**Review renders (annotated):** `python experiments/greenfield_sch/_render_annotated.py`
(see the `annotate-defects` skill — always overlay defect locations for eyeball review).

## Corpus state (oracle-selected, score_schematic + detect_overlay_short)

| cluster | lethal | residual |
|---|---|---|
| U2 | 0 | — |
| U3 | **0** | ✅ body pierce CLOSED (graze) + R1 RAKES CLOSED (block-relocator) → oracle (0,0,5,7) |
| U4 | **0** | ✅ output-node bond CLOSED — default now netlist-whole `(0,0,2,9)`, oracle keeps it |
| U5 | 0 | — |

Corpus oracle total: **lethal 0, hard 0** — every cluster netlist-whole. The W6
`cluster_bbox_overlap` seam (×4) referenced below is **already CLOSED** (see item C); the
session-9 defect renders that showed it predate the session-10 cluster-title merge (`a14b8fb`).
A fresh `annotate_schematic` over all four clusters now reports `cluster_bbox_overlap = 0`.

## ✅ DONE — U3 R1/R2 body pierce CLOSED (`_route_leg_2d` graze approach)

See **`U3_R1R2_BODY_PIERCE_RESULT_2026-06-28.md`**. The lethal was the fb_divider's OWN top-tap
leg threading R2's body (R2.1 sits above its R body; `_route_leg_2d`'s lift template dropped into
the pad at its own column). Fix = a **graze** mode (gated on a perpendicular-offset port pad,
`_port_blocking_own_boxes`): keep the offset own-body as a cleanliness obstacle but out of
span-bracketing, then climb the clear R1↔R2 gap lane and run along the pad's row INTO the pad.
U3 oracle `1→0` lethal (deterministic), default path byte-identical, only U3's route_legs build
changes. The prior "placement-bound, relocator block-slot search needed" scope is SUPERSEDED — that
applied to the blunt own-bodies-global version; the gap-preserving graze closes it via routing.

## NEXT ITEMS (pick up here)

### A. ✅ DONE — U4 output node bonded (the REAL root cause, not an oracle guard)

The "oracle picks a 1-lethal strategy" symptom was downstream of a **netlist coverage gap**: U4's
DEFAULT build was netlist-BROKEN (`netlist_ok=False`) — the `+3V0` output rail fragmented into
`{L3.2, U4.5}` (wired, unnamed) and `{C21, C22, TP6}` (named by-name). The broken default forced
the oracle toward the only whole strategy (`route_vconf=relocate`, 1 lethal), which the kicad-cli
backstop then also rejected. Fixed at the source in `buck_output_stage` (full-bridge crowded-buck):
when the rail leg WIRES, anchor the `+3V0` name on the inductor rail end so the bridge node unifies
with the by-name caps. U4 default now netlist-whole `(0,0,2,9)`, oracle keeps it; U2/U3/U5/toy
byte-identical; all three floors green. See **`U4_OUTPUT_NODE_BOND_2026-06-28.md`**. The proposed
"never ship worse than default" oracle guard is now MOOT (it would have shipped the broken default)
— optional future backstop only.

### B. ✅ DONE — U3 R1 RAKES cleared by the block-RELOCATOR

The user re-flagged (feedback, screenshot) that the TS_BIAS wire still RAKED R1 and the detector now
calls it 2× HARD. Closed by **placement**: a block-RELOCATOR (`block_offsets` actuator in
`fanout_place` + `_relocate_raked_build` search in `_eval_corpus`, strategy `relocate_raked=True`)
lifts R1 clear of the divider corridor → U3 oracle **(0,2,5,7) → (0,0,5,7)**, netlist-whole,
byte-identical elsewhere. See **`U3_RELOCATOR_RAKES_2026-06-28.md`**. This was genuinely
placement-bound (R1's body + its own ILIM leg sandwich the pin5→R2 passage); the relocator is the
fix the original scope called for.

### C. Smaller items

- ✅ **C2/C3 → PMID decap BANK** (DONE, `752c7f18` + bank-default commit): co-pin autonet comb +
  user-endorsed `critical_attach_far` exemption → C2/C3 ship as a parallel bank. U3 oracle
  (0,0,6,7). See **`U3_PMID_DECAP_BANK_2026-06-28.md`**. Optional follow-on: pin-adjacent/vertical
  bank origin to drop the one proximity soft.
- ✅ **W6 `cluster_bbox_overlap` seam** — ALREADY CLOSED by the session-10 cluster-title merge
  (`a14b8fb`, `obstacle_pool_parser._reconcile_cluster_titles`): each cluster's `~5 mm` title-strip
  text-box is merged into its boundary rectangle (title region dropped, name moved onto the real
  box), so overlap detection compares only DISTINCT subsystems. The "×4 remaining" in the table
  above was stale — verified `cluster_bbox_overlap = 0` for U2/U3/U4/U5 via `annotate_schematic`
  this session. No structural HARD class remains corpus-wide.

### D. Decap-motif review (user: "review other decap motifs")

Full corpus decap review done this session. Findings + status:

- ✅ **U5 +5V input comb** (`d6785cd6`) — the staircase (C12/C16/C17/C18 on IN1/IN2, C17 stranded
  45.8 mm, overlapping +5V glyphs) is now a clean named-rail comb. Four fixes: tie-leg autonet-only,
  `_bond_edge_pins` (one edge-bus vs N glyphs → no `dense_anchor_cluster`), `array_origin="band"`
  (band-local origin, stranding 4→2), segmented bus (fix the in-process netlist pre-filter
  false-positive on mid-bus T-junctions). U5 oracle `(0,0,8,19)` staircase → `(0,0,10,17)` comb
  (ranking `(0,0,8,17)`, 2 banked `critical_attach_far` exempt — U3-precedented trade). Others
  byte-identical. See **`U5_INPUT_CAP_BANK_2026-06-28.md`**. ⚠ trade flagged: extends the bank
  exemption to named rails; revert `_bank_refs`+band strategy if proximity > clean comb for U5.
- ✅ **U2** +VSYS C9/C10 input stack + +5V output comb — clean, no action.
- ✅ **U4** C20/C23 — clean (the 2 softs are a pre-existing `+3V0`-label-over-pin issue, not decaps).
- ⚠ **Single-decap stranding — INVESTIGATED, CONGESTION-BOUND (not a clean fix), reverted.** U5 C11
  (VBUS, 42 mm) + U3 C5 (`Net-(C5-Pad1)`, 71.5 mm) are stranded because the L/R-edge half-fan packs
  blocks by cumulative body REACH, so the outermost cap on a crowded edge-half lands far past its own
  pin. ROOT FINDING: the fan strands them **deliberately** — the pin-adjacent space is congested
  (pin 15's VBUS routing sits right below C11's pin; the divider/C2-C3 bank crowd C5's pin 2). A
  post-pass that re-snaps the cap to the nearest body-clear spot (`_resnap_lone_decaps`, tried this
  session) un-strands them (`critical_attach_far` clears) but EVERY close spot reintroduces ≥2 HARDs
  (GND-glyph-over-text, leg-through-own-power-body, wire-over-value) that a heuristic clearance check
  can't predict — net-negative, so the oracle rejects it. Reverted (no code left). A real fix needs
  EITHER source-level fan-packing that caps the overshoot (high byte-identity risk across all builds)
  OR a full re-place that replicates the fan's glyph/text/leg care. NOT worth forcing — C11 is only
  2 mm over the 40 mm threshold; C5 is the only egregious one. Left as a residual soft.
- **U3 C2/C3 bank proximity** — pin-adjacent/vertical bank origin to drop U3's endorsed softs
  (the optional item under C above) — the remaining tractable-ish decap item.

## Context for the session-10 scoring work (already shipped, `a14b8fb`)

DCDC loop-crossing exemption + cluster-title merge + L3→OUT motif are in. The production gate
train (`kicad_mcp/scripts/sch_gd_gate_train.sh`) is permanently RED in this worktree from
**pre-existing environment gaps** (uncommitted spec-fixture goldens absent on `main` + missing
vendor symbol libraries + stale `_HAND_GOLD`) — NOT regressions. Separate environment failures
from real ones before re-baselining; verify base-fixture scoring is byte-identical to prove
innocence (done last session). See [[greenfield_vconf_relocation_20260627]] in memory.
