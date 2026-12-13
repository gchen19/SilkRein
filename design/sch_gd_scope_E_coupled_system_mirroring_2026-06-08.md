# Scope E — mirror + adjacent-place two ICs that are one coupled system (taste 🎨)

**Class:** taste / placement-architecture (VLM-assisted). **Evidence:**
`signal_bus_crossing_gold.png` vs `_current.png`. Current (post-P1): MCU (left cluster) and
DAC (right cluster) sit ~107 mm apart, joined by the aligned 4-bit bus (the P1 win). Gold:
the two are placed **adjacent**, the **MCU is MIRRORED** so its D0–D3 output pins face the
DAC's D0–D3 input pins, and R1–R4 sit in the gap **directly wired** — no long bus, no exposed
net labels. Review verdict: *"[current] is functional and safe... but the gold considers the
two as 1 working system, so MCU is mirrored to directly wire connections instead of exposing
out netlabels."*

## Problem
sch_gd band-seeds subsystems into SEPARATE clusters and connects them with a labeled/long bus.
When two ICs are actually **one tightly-coupled system** — their only inter-cluster nets are a
point-to-point bus (each Di: MCU.out → Ri → DAC.in, no third consumer) — the gold treats them
as a unit: face them, mirror the source so pins align, wire directly. This is also the
"cluster-compaction" gap noted in the P1 findings (gold 58 mm vs current 107 mm): mirror +
adjacency is what makes the bus short AND removes the exposed labels.

## Approach (deterministic trigger + VLM arbiter)
**E1 — detect a coupled pair.** Two ≥3-pin ICs whose inter-cluster nets are a **point-to-point
bus**: ≥2 nets, each connecting exactly one pin of IC-A (optionally via one series 2-pin part)
to one pin of IC-B, with consecutive/parallel pins on both (the signal_bus shape; reuse the
adjacent-pin bus detection from P1's `_signal_bus_scatter`). No third consumer on those nets.
**E2 — face + mirror.** Place the pair adjacent (bus pins facing), MIRROR the upstream IC
(flip its body so its bus pins point toward the downstream IC). ⚠ mirroring flips pin sides —
recompute the per-side pin geometry (`half[]`) AFTER the flip (the same gotcha the orientation
work hit: "recompute half[] after rotate"). Put the series parts (R1–R4) in the gap, in pin
order (P1's column, now SHORT because the clusters are adjacent — P1 + E compose).
**E3 — drop the now-internal bus labels.** With direct wiring, the Di/Di_T nets are internal
point-to-point → no net label needed (gold has none). Keep labels only for true external ports
(Scope D).

## VLM role (primary arbiter here)
"Are these one coupled system (merge + mirror + direct-wire) or two blocks (keep apart, use a
labeled bus)?" is the metric-blind call. Deterministic E1 gives the *candidate* (point-to-point
bus topology); use the **VLM as opt-in arbiter** to confirm the merged+mirrored layout reads
better than the separated bus before committing — exactly the discovery/arbiter role from the
closed PR SR-44. Encode the accepted trigger; never ship VLM in the pipeline.

## Relationship to P1 + the bus-label scope
- **P1 (aligned bus) still applies** when the pair CANNOT be merged (other parts force them
  apart). E is the *better* outcome when mergeable: P1 aligns the bus; E removes the long bus
  entirely. They compose — E gives P1's column short wires.
- **Supersedes** `sch_gd_bus_label_decrowd_scope_2026-06-08.md` for signal_bus (no bus to
  crowd once mirrored); that scope still covers comb-lane label crowding (Scope C's domain).

## Anti-Goodhart + gate
- Trigger ONLY on a genuine point-to-point coupled pair (not any two adjacent ICs) — the
  topology test must be strict (no third consumer; parallel/adjacent pins both ends).
- Lex-monotone: mirroring must not create a wire crossing / wire-on-body / pin-rake (recompute
  `half[]` post-mirror or the router will rake the flipped column). The signal_bus "deliberate
  bus crossing" (Scope A's residual) should **vanish** under E (gold has 0) — a cross-check
  that E is correct. Re-baseline signal_bus `_GD_FLOOR` (cosmetic should drop toward gold's 1).
- Success: signal_bus renders as the gold facing-pair (mirrored MCU, direct short bus, no
  labels); cosmetic → ~gold; A's signal_bus crossing residual → 0; other fixtures byte-identical
  (only signal_bus has a mergeable coupled pair on the corpus).

## Effort / risk
High (placement-architecture: cluster merge + mirror + half[] recompute + label suppression).
The most ambitious + highest-taste-payoff item. VLM arbiter de-risks the "is it one system?"
call. Do AFTER A (so the crossing is lethal-gated) and ideally with P1 in place (composes).
