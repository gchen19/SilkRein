# Phase 18 kickoff — datasheet-style placement

**Session brief.** Written 2026-06-12 at the close of the sessions-14..17 arc.
Read this top-to-bottom before touching code; it contains the measured
baseline, the exact anchors, the slice plan, and the traps.

## Mission and calibration

User, at the PR SR-54 merge: *"This is an improvement — still not close to the
datasheet."* User, at the PR SR-57 merge: *"Placement of components isn't
lining up, and freerouter can't seem to do it."*

The bar is datasheet-equivalence ([[feedback_datasheet_equivalence_is_the_bar]]):
every connection closed AND the datasheet's copper strategy realized. The
sessions-14..17 measurements reduce the remaining distance to ONE root cause:
**component placement**. This phase makes the placer produce datasheet-style
geometry; everything downstream (slots, corridors, fill continuity) follows.

## The evidence chain (why placement, measured)

1. **Slot saturation** — 5 equilibria (rounds 8-12, ledger §below): the
   under-IC corridor holds ~5 barrel slots for 6 claimants. Ordering picks
   who starves; only ground-first made it non-zero-sum (floor 2→1).
2. **PMID pad 17** — the last open: no displacement-free In2 exit (1.2 mm
   barrel gap vs 1.4 needed), no F.Cu fill continuity. Cause: C1/C2 sit
   ~3 mm from the pin ring so PMID must transit the corridor at all.
3. **Corridor-depth patches all trade residues** (3 independent NO-GOs):
   Z-threads (rounds 3-4: probe-clean copper displaced FR into 2 strands),
   B.Cu via bridges (round 14: corridor volumetrically saturated),
   fill-channel keepout (round 15: pinch points outside any fixed rect +
   the DSN all-layer wall broke BTST).
4. **Freerouting cannot compensate** — the freerouting skill is a ledger of
   its refusals; it needs geometry pre-solved.

The comparison sheets make it visual:
`renders/archive/renders-legacy-2026-06-20.zip → phase17_s16_floor_one/datasheet-compare-2026-06-12/` — the DS top
layer is tight local pours (CPMID/CVBUS/CSYS/CBAT) with cap pads ON the pin
columns; ours is wider orbits + traces + flood.

## Current measured state (verify before changing anything)

- **Floor 1/0** on the BQ golden post-route-pour flow, locked by
  `tests/test_bq25622_genuine.py::test_post_route_pour_flow_reaches_floor_one`
  (freerouting mark; ~3:20). Residue = PMID pad 17 only.
- Old capstones (fidelity / ground-truth / hot-loop / 6-layer) green under
  ground-first probing.
- Experiment harness: `kicad_mcp/scratch/exp_sw_bond_20260612.py` (rounds
  9-15 state; round logs at /tmp/round{9..15}_full.log while they last).
- Full round ledger: `design/phase17_session14_inner_link_dogleg_2026-06-12.md`.

Reproduce the baseline first:
```bash
cd ~/SilkRoute/kicad_mcp
export FREEROUTING_JAVA=$HOME/.local/opt/jdk25/bin/java
export KICAD_BUNDLED_PYTHON=$HOME/.local/opt/AppDir/bin/python3.11
.venv/bin/python -m pytest \
  tests/test_bq25622_genuine.py::test_post_route_pour_flow_reaches_floor_one \
  -m freerouting -q     # expect: 1 passed, ~3-4 min
```

## What "datasheet-style" means, concretely (BQ DS p.75-76 as spec)

- **Pad-column alignment**: each companion's connecting pad centerline
  matches its IC pin's column within ~0.1 mm (DS Fig 11-2: CPMID1/2 pads
  sit ON the pin columns).
- **Ring-tight gaps**: cap body to IC courtyard ≈ 0.15-0.3 mm, not "within
  max_dist_mm budget".
- **Pour-first power**: aligned pad pairs are connected by LOCAL POURS
  (the post-route pour primitives from PR SR-57), tracks only for signals.
- The DS bottom line: when caps are aligned and tight, most "routing"
  ceases to exist — that is why FR's weakness stops mattering.

## Code anchors (verified this arc; line numbers drift, names don't)

- `kicad_mcp/authoring/pcb/board_placer.py`
  - `BoardPlacerConfig.rel_anchor_gap_mm` (0.5 default; 0.25 measured safe
    round 13, NEUTRAL on floor — gap is not the lever alone).
  - `_apply_relative_anchors` — places companions at pin-local targets;
    runs after the global pass. THIS is where alignment lands.
  - `_pin_local_target` — escape-normal + lateral positioning;
    `_hinted_escape_normal` for side_hint; the T1d per-edge symmetric
    pack at the "Pass 2" comment (corner clamps, `_pack_row_bounded`).
- `kicad_mcp/authoring/recipes/compiler.py` — `_anchor_for` (companion →
  relative anchor; carries side_hint, face_pad, between-pins).
- `kicad_mcp/authoring/recipes/schema.py` — `Companion` fields (`side`,
  `side_hint`, `max_dist_mm`, `order`, `role`); add new flags here.
- `kicad_mcp/authoring/recipes/hot_loop.py` — `planned_pour_outline`,
  `generate_inner_links` (ground-first, planned_pours, dogleg_z opt-in).
- `kicad_mcp/autorouter/fixed_wiring.py` — `stamp_zone_pours(_file)`.
- Recipe fixture: `kicad_mcp/authoring/recipes/library/bq25622_golden.json`
  (companions carry side_hint N/E/W/S; wide_nets order note).

## Slices (each = implement → full-loop measure → ledger → ship/NO-GO)

### P1 — pad-column alignment (start here)
A companion flag (`align_pad: true` in the recipe `companions[]` entry →
`Companion` schema → `_anchor_for` → `_RelAnchor` → `_pin_local_target`):
instead of centering the companion on the escape normal, LATERALLY SHIFT it
so the connecting pad's centerline == the IC pin's centerline (the placer
already knows `face_pad` world offsets — see `t_centre = t_pin - fo_p` in
the edge-group pass; alignment = force `lateral` such that the face pad's
tangential coord equals the pin's, instead of treating it as a packing
preference).
**Measure**: corridor via-diff vs round-12 baseline (the lattice dump
technique, ledger round 2), slot pressure (which rungs land), floor, DRC.
**Accept**: floor ≤1 with no new strands AND PMID's geometry visibly
improved (C1 pad on pin-17's column) in the render.

### P2 — ring-tight gap
Per-companion `gap_mm` override (schema + `_anchor_for` → use instead of
`cfg.rel_anchor_gap_mm`); golden recipe sets 0.2 for the order-0 decaps.
Watch the legalizer (`_legalize`) — it must not undo the tightness; if it
does, that is a finding, not a failure (record which invariant fired).
**Measure**: same protocol. P1+P2 together are the real test: does PMID's
corridor transit disappear (C1 tight + aligned ⇒ the hot-loop trace IS the
connection, or a 1 mm pour bridges it)?
**Accept**: floor 0 on the flow, OR a measured statement of exactly what
still blocks (with via-precision, per the arc's standard).

### P3 — pour-first power nets
Hot-loop power nets (PMID, VBUS, SYS, BAT) emitted as LOCAL post-route pour
pairs (pin-side patch + cap-side patch from `planned_pour_outline` with
per-net margins, priorities 5+ over the flood) instead of stamped traces.
Builds directly on round 14's measured success (the PMID island attached
both pads; only fill continuity failed — under P1+P2 the pads are adjacent
so continuity is trivial).
**Accept**: 0 errors, floor ≤ P2's, AND the F.Cu render visibly matches
DS Fig 11-2's local-pour pattern.

### P4 — placement-fidelity grader
`grade_placement_fidelity(pcb, bound)` → per-companion: pad-column
alignment error (mm), ring gap (mm), corridor-transit count (does its
connection cross the inter-row corridor?). Lock P1-P3's wins as floors in
the non-freerouting suite (geometry-only, fast). This is how "distance to
datasheet" becomes a number — report it in every summary per the standing
calibration.

## Measurement discipline (the arc's hard-won rules)

- **Judge ONLY by the full loop**: build → stamp → route → pour → refill →
  top-level `unconnected_items` + severity errors. Stamp-time probes
  CANNOT see router displacement (rounds 3-4). kicad-cli DRC is fill-blind
  on unfilled boards; copied boards need their `.kicad_pro`/`.kicad_dru`
  sidecars or clearance errors are phantoms.
- **Render-eyeball every shipped change** and regenerate the comparison
  sheet (compose script pattern in the renders README) — the user reads
  the sheets, and so should you.
- One variable per round; ledger every round including NO-GOs; honest
  floors ratchet, never zero by fiat.
- Post-route iteration trick: zone-outline edits + refill on a routed
  board = ~10 s/candidate (no re-route) — use it before any rebuild loop.

## Traps (cost real time this arc)

- Multi-line python heredocs can be FLATTENED by the shell harness →
  silent assert-fail → you re-run the previous round believing it's the
  new one. Use the Edit tool on scripts; grep the marker on disk before
  launching.
- `| tail -N` on the experiment command eats the probe trace.
- Background a run AND its file-edit in one command = the edit failure is
  invisible until you read the task output.
- pcbnew rewrites zone uuids on refill — locate zones by net+priority.
- The wide_nets `inner_layer: true` islands are emitted by the COMPILER
  (T2), independent of recipe `pours` — filtering pours does not empty In2.
- Freerouting 2.2.4 needs FREEROUTING_JAVA=jdk25 (box has it at
  ~/.local/opt/jdk25); jar 1.9.0 needs `xvfb-run -a` via a java_path
  wrapper script.

## STOP rules

- A slice that regresses the floor-one capstone and can't be fixed within
  2 measured rounds → NO-GO, revert, ledger, next slice.
- If P1+P2 measure floor 0: STOP adding mechanisms, productize (recipe
  schema + capstone ratchet to 0 + grader floor), ship, and re-run the
  datasheet comparison sheet — that is the phase's exit.
- Placer changes must keep the non-freerouting placer/board suites green
  (`test_board_placer*.py`, `test_board_constraints.py`,
  `test_side_fidelity.py`) — side_hint fidelity (s11) is shipped behavior.

## Links

- Ledger (rounds 1-15): `design/phase17_session14_inner_link_dogleg_2026-06-12.md`
- Comparison sheets: `renders/archive/renders-legacy-2026-06-20.zip → phase17_s16_floor_one/datasheet-compare-2026-06-12/`
- Memories: [[project_phase17_s16_floor_one_20260612]],
  [[project_phase17_session14_router_displacement_20260612]],
  [[feedback_datasheet_equivalence_is_the_bar]]
- Skill: `.claude/skills/freerouting/SKILL.md` (read §Router displacement
  before stamping ANY new copper)
