# Scope A — wire-on-body + inter-net wire-on-wire must be LETHAL (correctness)

**Class:** correctness ⛔ (highest priority — a defect that escapes the lethal gate).
**Evidence:** `corpus_review_2026-06-08/crystal_rotated_current.png` — a wire rides a component
body (wire-on-body overlay) and wires cross wires in the cramped rotated-oscillator motif.
Review verdict: *"still has leth wire-on-body overlay problem, and wire-on-wire problems
which should have been lethal too."*

## Problem
A wire drawn ON a component body, or two **different-net** wires crossing, reads as a
connection that isn't there — electrically misleading and (for a body-cut) a near-short.
Today these are **not LETHAL in the production scorer**:
- `wire_through_body` / `wire_on_body` — detector-only (`detect_wire_hygiene`), scaffold-
  ratcheted (`_WIRE_ON_BODY_CEIL={"crystal_load_caps":1}`), NOT a scorer lethal kind.
- inter-net wire-on-wire crossing — scored **SOFT** (`INTER_NET_WIRE_CROSSING`), and the
  scaffold ratchets it net-blind (`_WIRE_WIRE_CROSSING_CEIL`: crystal_rotated 1, mcu 3,
  dual_ldo 2, crystal_load 1) — so it ships.
- The selector consults them only as a *monotone guard* (visual-short hardening H0–H4,
  2026-06-06), not as a true lethal — so a residual that already exists is never blocked.

The gold reaches **0** on every fixture for both (verified: `test_gold_no_wire_over_pin_stub`,
gold wire_cross 0, wire_on_body 0). So 0 is achievable — these are real, fixable defects.

## Approach (deterministic, no VLM)
**A1 — faithful detection + LETHAL classification.** Score `wire_through_body`, `wire_on_body`,
and **different-net** wire-on-wire crossing as production **LETHAL** kinds, measured over the
**emitted segment set** (`emitted_segments` — wires + power-symbol stubs, the faithful artifact;
the geometry.wires-only measure is exactly why these escaped). Wire the build-time emit-block
(`authoring._scan_lethal_*`) to refuse emission when nonzero, mirroring `strict_wire_on_pin`.

**A2 — drive the crystal_rotated residual to 0.** Root-cause the rotated-oscillator wire-on-
body + crossing (the `oscillator_template` `_CANONICAL` routing in the rotated frame). Target
= `crystal_rotated_gold.png` (clean). Likely a leg-routing / load-cap placement fix so no leg
rides Y1's body and the two load-cap returns don't cross.

**A3 — monotone ratchet → flip to 0.** Promoting the tier turns several fixtures RED at once
(crystal_rotated, mcu 3, dual_ldo 2, crystal_load 1). So: land A1 behind a **monotone
ratchet** (block GROWTH at each fixture's current floor immediately — a genuine guard), then
drive each residual to 0 via its owning fix, then flip the floor to 0 (absolute lethal). 

## Dependencies (coordinate)
- **signal_bus** inter-net crossing (the "deliberate bus crossing", `_WIRE_WIRE_CROSSING_CEIL
  ["signal_bus"]=1`) → gold reaches 0 by **re-placement = Scope E** (mirror MCU adjacent). So
  A's signal_bus residual clears via E, not a reroute.
- **mcu** wire_cross 3 → the comb/relocate path (existing) drives it down.
- **dual_ldo** 2 → the orthogonalize/label-placement residual (tracked); + Scope C de-crowd.
So A's "flip to 0" is gated on B/C/E landing their residual fixes. A1 (classify + ratchet) is
independent and ships first.

## Anti-Goodhart + gate
- Measure on the SERIALIZED artifact, net-exact (a same-net doubled wire is cosmetic, NOT a
  short — don't over-flag). Exempt a wire through its OWN connected body (own-body), as the
  detector already does.
- Lex-monotone: A1's ratchet can only HOLD/LOWER the new lethal floors; the corpus stays
  green at its current residual counts; any NEW wire-on-body/cross fails the gate.
- Success: scorer + emit-block classify all three as lethal; crystal_rotated residual → 0;
  ratchet floors descend to 0 across the corpus as B/C/E land; gold stays 0.

## Effort / risk
Medium-high. A1 (classify + ratchet + emit-block) is bounded + independent. A2 (crystal_rotated
fix) is a focused routing fix. A3 (corpus-wide flip to 0) is the long pole — coordinated with
B/C/E. No VLM.
