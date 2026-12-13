# Scope D — express connection-point INTENT via port labels (taste 🎨)

**Class:** taste / semantics (VLM-assisted). **Evidence:** `opamp_inverter_gold.png` has
`OUT` (top-right, exiting), `V_IN` + `PINV` (left, entering) — the reviewer reads what each
external wire is *for*. `opamp_inverter_current.png` shows `V_IN`/`PINV` **crowded onto the
U1 pins** and **no `OUT` label at all** (pin 1 just loops to Rf). Review verdict: *"[gold]
conceptually has an 'OUT' net label to express that it is a connection point to another
system, wherein V_IN and PINV were inputs. The person reviewing then has good intent on what
each wire is for."*

## Problem
External-interface nets (a net that leaves this sheet to another system — `OUT`, `V_IN`,
`PINV`; the ones that raise the expected `isolated_pin_label` ERC) are the schematic's
**ports**. They should read as labeled connection points at the cluster **boundary**, with
**direction intent** (output vs input). Today sch_gd:
- crowds these labels onto the IC pins (cosmetic 4 on opamp), and
- can DROP a port label entirely (`OUT` missing) — a correctness-of-intent gap, not just cosmetic.

## Approach (deterministic core + VLM confirm)
**D1 — never drop a port label.** Every external-interface net (single non-power pin on the
sheet, i.e. the `isolated_pin_label` set) MUST emit a visible net label. Root-cause why `OUT`
isn't emitted on the current opamp (likely the label placer suppressed/over-crowded it).
**D2 — place ports at the boundary, oriented outward.** Move a port label off the pin to the
cluster edge along the pin's outward axis (a port reads as leaving the block), de-crowded
from the pin numbers. Reuse the net-label de-crowd phase; add a "boundary port" placement tier.
**D3 — directional intent.** Derive in/out from the pin's electrical type (an OUTPUT pin →
output port; INPUT/passive → input port). Optionally render the gold's port convention
(label justification / a directional marker) so `OUT` reads as exiting and `V_IN`/`PINV` as
entering. (KiCad global labels carry a shape — input/output/bidir — usable here.)

## VLM role (this is where it earns its place)
"Does this label convey the right intent / read as a port to another system?" is a
metric-blind judgment. Use VLM as an **opt-in arbiter**: A/B the deterministic D2/D3 layout
vs the crowded default and confirm it reads as intended; then lock the deterministic heuristic.
Never ship VLM in the pipeline (it found P1 as a discovery tool — same role here).

## Anti-Goodhart + gate
- Deterministic trigger = the `isolated_pin_label` / external-interface net set (real ports),
  NOT "any label." Direction from pin electrical type, not guessed.
- Lex-monotone: emitting + relocating a port label must not create a label_over_pin_text /
  label_over_annotation HARD or a wire crossing. Drive opamp cosmetic 4→ toward gold's 0.
- Success: opamp emits `OUT` + `V_IN` + `PINV` as readable boundary ports with correct
  direction; VLM confirms intent reads; corpus ports likewise; no HARD regression.

## Effort / risk
Medium. D1 (don't-drop) is a focused bug fix. D2 (boundary placement) reuses label-de-crowd.
D3 (direction) needs pin-electrical-type plumbing + KiCad global-label shape emission — the
"taste" depth. VLM opt-in for the intent A/B.
