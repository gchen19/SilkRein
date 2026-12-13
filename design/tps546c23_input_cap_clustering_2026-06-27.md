# tps546c23 VIN input-cap clustering — placement-correct, KRT-routed (scoping)

**Date:** 2026-06-27 · **Branch:** pcb-pipeline-dev · The "▶ START HERE" item from
`design/placer_next_session_kickoff_2026-06-28.md`. Input-side analogue of the
output-cap re-snap (`a2cfc3d`).

## The gap

With the output caps fixed (`a2cfc3d`), tps546c23's residual proximity/compactness
drag was the **VIN input caps**: C1 8.2 mm, C2 6.7 mm from the VIN pin (pin 21),
target 2.5 mm. Instrumenting bind→legalize→refine (`scratch/diag_vin_caps.py`)
confirmed **drift**, exactly like the output caps: C2 seated 2.8 mm at bind, ended
6.4 mm after legalize; C1 5.7 → 8.2 mm. They columned off the crowded 40-pin edge
ring; the hot-loop term was already satisfied (this is placement proximity, not a
commutation-loop problem).

## What shipped — `_place_input_cap_cluster` (post-settle re-snap)

A new `board_placer._place_input_cap_cluster`, called right after the output-cap
re-snap (same `cluster_output_caps and not bridges` gate ⇒ gold corpus
byte-identical, external-FET bucks skip because `_place_half_bridges` seats their
input cap at the FET):

- Identifies the input caps from the **`IntentPlan.loops`** (each loop's
  `comp_power_pad` is a hot-loop cap's VIN pad, `ic_power_pin` the IC VIN pad) — the
  same binding-derived hot-loop signal the refine objective reads.
- Re-seats them as a **perpendicular row centred on the (now-settled) IC VIN pin**,
  one `cluster_gap` outboard, leaning toward each cap's recipe **`side_hint`
  octant** (`_OCTANT_VECTORS`); distance to the pin is the gap regardless of
  direction, so proximity is preserved while a side-graded multi-rail board keeps
  its input caps on the datasheet edge. Then freezes.

### Why side-hint-aware (the tps65263 fix)
A first cut used the geometric IC-centre→VIN-pin outboard direction. That **regressed
tps65263's `side` term 0.56→0.50** (its three input caps are hinted E/W/S, one per
rail, and the geometric outboard ignored them). Anchoring the offset to the hinted
octant instead — same distance to the pin — restored tps65263 to neutral while
keeping the proximity/compactness gains.

### Scores (best-of-6, `scratch/diag_tps546c23.py`)
| part | before | after | note |
|---|---|---|---|
| tps546c23 | 0.684 | **0.728** | both VIN caps off the proximity offender list; hot loop → 1.00 |
| max38641  | 0.957 | **0.971** | integrated, re-snap fires |
| adp5052   | 0.821 | **0.834** | multi-rail integrated, per-rail input caps |
| tps65263  | 0.735 | 0.735 | neutral (side-hint-aware) |
| tps59124  | 0.839 | 0.839 | external-FET (`bridges`) ⇒ skipped, byte-identical |

Golds byte-identical (`test_corpus_pipeline` + `test_placement_suite` +
`test_layout_considerations` + `test_output_cap_anchor` + `test_gate_escape` +
`test_backside`, all green). New `tests/test_input_cap_cluster.py`.

## The routability trade-off (measured, deliberately accepted)

⚠ **The tighter placement REGRESSES Freerouting routability on tps546c23: 13 → 16
unrouted** (deterministic, same seed). Every standoff regressed (gap 1.5 → 16, 3.0 →
17, 4.5 → 16): the legalizer's 6-8 mm "drift" is genuinely FR's **most-routable**
position — the tight cluster crowds the dense 40-pin pin-ring escapes (GND/SW/BP6).
max38641 (single rail, room) doesn't regress (0↔0); **adp5052 (quad buck) regresses
HARD — see the single-rail gate below.**

This is the metric-vs-routability conflict the standing lessons flag. **User call:
ship the placement (electrically correct — datasheet rule = minimise the input loop,
hot loop went perfect) and treat the FR shortfall as a separate routing-strategy
gap**, the same posture as tps59124 (placement right, routing needs an escape lever).

## KRT can route it (the evaluation)

The cooperative router (`autorouter.cooperative.cooperative_route`: FR routes the
bulk, **KRT 0.16.2 finishes the congestion-class residuals**) closes most of the FR
shortfall on the *tight* placement (`scratch/eval_krt_incap.py`):

| router | tps546c23 (tight placement) residual |
|---|---|
| FR alone | 16 items / **10 nets** |
| FR + KRT cooperative | **5 nets** (GND, VIN, BOOT, SMB_ALERT, VOUT) |

KRT finished **SW, AVIN, BP3, BP6, RT** — exactly the pin-ring escapes the tight
input caps blocked for FR — and classified only **VIN + SMB_ALERT** as genuinely
`needs_placement`. So the routing-strategy gap is largely a *router* gap (FR's
weakness), not a placement defect: the cooperative flow routes the
electrically-correct tight board far better than FR alone.

### The gap nearly vanishes under the cooperative router
Routing the **loose baseline** placement the same cooperative way is the
apples-to-apples comparison:

| placement | FR alone | FR + KRT cooperative |
|---|---|---|
| loose baseline | 13 items | **4 nets** (GND, VIN, SMB_ALERT, VOUT) |
| tight (shipped) | 16 items | **5 nets** (+ BOOT) |

So FR-alone makes the tight placement look **+3 worse**; under the cooperative
router the project is already moving toward (`autorouter/base.py`: full-board → FR,
finish → KRT) the cost of the electrically-correct tight placement is **one net
(BOOT)**. Both placements bottom out at the same GND / VIN / SMB_ALERT / VOUT
residual — i.e. the real remaining work is router/placement strategy on those
nets, *independent* of the input-cap tightening. Verdict: ship the tight placement;
route it cooperatively.

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `diag_vin_caps.py` — input-cap distance to VIN pin at each placement stage.
- `diag_tps546c23.py <part>` — intent breakdown by score-drag.
- `diag_multirail.py <part>` — build + real-FR route + KRT classify.
- `eval_krt_incap.py <part>` — build tight + cooperative FR+KRT route + classify.

## Cooperative route wired into the gallery — DONE (`947a8013`)

`render_nogold_wiring._route_best` now tries the cooperative route (FR bulk + KRT
finish) as a best-of candidate alongside the FR baseline and via-in-pad fanout
variants (keep whichever routes strictly more; degrades to FR-only if the KRT
submodule isn't built). On tps546c23 the gallery **selects `cooperative` and routes
52→3 unrouted** (FR-alone would leave ~16) — the shipped tight placement now routes
to its cooperative residual, not FR's. New `_count_unrouted` refills pours then
counts `unconnected_items` (the autoroute-verify metric) so candidates compare
apples-to-apples. GND poured ⇒ `route_nets=["*","!GND"]`.

## Full-gallery regression check → single-rail gate

Running the full 10-part gallery BEFORE (HEAD~2) vs AFTER (HEAD = re-snap +
cooperative) surfaced one regression: **adp5052 8 → 10**. Non-bucks identical,
tps59124 11→2, tps65263 15→12, tps546c23 12→4 — all held or improved; only adp5052
went the wrong way.

A per-seed deconfound (FR baseline, `scratch/deconfound_adp5052.py`) showed it is
**re-snap geometry, not seed-selection**: at EVERY fixed seed the re-snap regresses
adp5052 FR routability **+7** (11→18) while lifting the proximity score 0.75→0.83 —
the textbook misaligned-proxy trap. The cooperative finish only claws it back to +2
net (8→10), unlike tps546c23 where it fully recovers. adp5052 is a **quad** buck: it
clusters four rails' input caps tight, crowding the shared inter-rail routing
channels; tps546c23/max38641 are single-rail and route cleanly.

**Fix — gate the input re-snap to a single output rail (one inductor)**
(`board_placer.place_board`, `_n_rails = len({inductor anchors})`; fire only when
`<= 1`). Single-rail (tps546c23, max38641) keeps the gain; multi-rail (adp5052 quad,
tps65263 triple) reverts to the legalizer's routable spread — **byte-identical to the
pre-re-snap placement** (adp5052 score back to 0.821, tps65263 0.735). The score gain
on multi-rail was the misaligned proxy; single-rail is the safe envelope.

**Final full-gallery state (single-rail gate + cooperative wiring) — no regressions,
all improvements:** tps546c23 12→**4** (re-snap + cooperative), adp5052 8→**7**,
tps65263 15→**8**, tps59124 11→**2**, max38641 0, lt7826 0, non-bucks identical.
adp5052/tps65263 improve *past* baseline because the cooperative wiring helps their
(now un-re-snapped) placements.

## Next
- VIN + SMB_ALERT remain `needs_placement` per KRT — the genuine placement residual
  to chase next (VIN = the input-cap node itself; a via-in-pad / inner-layer input
  escape, the gate-escape analogue, is the likely lever).
- Multi-rail input-cap clustering (adp5052/tps65263) is a real open gap, but it needs
  to be coupled with inter-rail routing room — not a blind per-rail tighten.
