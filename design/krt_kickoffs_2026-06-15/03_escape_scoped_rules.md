# #5 — escape-scoped design rules (0.15 mm clearance under dense fields)

## Goal
Let the dense fine-pitch escape region use a tighter clearance (0.15 mm) than the
global 0.2 mm bar, **with the final DRC honouring it**, so the dogbones A1 still
can't fit (and tighter surface escapes) become legal. Net effect: recover more of
the residual kit failures beyond what A1 reaches.

> Research-grade. Do A1 first — it captures the cheap wins at 0.2 mm. Only run
> this loop on the skips A1 reports as geometry-bound. Hard budget below.

## Why this is more than "route at 0.15"
A via/track placed at 0.15 mm clearance is a **real DRC violation at the 0.2 mm
board bar** — `check_drc.py` has a single global clearance (confirmed: no
rule-area support). So escape-scoped rules require three coordinated pieces:
1. **Emit a rule region** around each fine-pitch field (a KiCad `rule_area` /
   custom-rule, or a sidecar the tools read) declaring 0.15 mm there.
2. **Region-aware `check_drc.py`** — clearance is `0.15` inside the region, `0.2`
   outside. (`obstacle_map.build_*` already takes a per-NET `net_clearances`
   dict at `obstacle_map.py:36` — extend that idea to per-REGION.)
3. **Region-aware router obstacle/cost** so it routes to the tighter rule
   (the SR-70 exact-clearance code: `obstacle_map.py` / `obstacle_cache.py` /
   `routing_utils.py`).

## Setup
Shared setup. Establish the A1 endpoint as the baseline (its final routed_single
+ skip count). KRT has rule-area parsing already (`tests/test_rule_area_keepout.py`,
`test_keepout.py`) — reuse that representation for the region.

## Iteration plan (smallest first)
1. **DRC first** (cheapest, unblocks everything): teach `check_drc.py` a
   per-region clearance from an emitted rule area; prove a hand-placed 0.15 mm
   escape in-region is DRC-clean while the same spacing out-of-region still
   fails. Add a unit test.
2. **Emit the region**: in `qfp_dogbone_fanout.py`, emit a `rule_area` box around
   each fine-pitch component's pad ring with clearance 0.15, and drop the
   in-region dogbone collision check to 0.15.
3. **Router**: feed the region clearance into `build_obstacle_map` so route.py
   honours it for escapes that stay in-region.
4. Re-run the full kit loop; measure routed_single vs the A1 endpoint.

## DONE when
- Full kit pipeline routed_single **> A1's endpoint**, AND `check_drc` reports 0
  violations **under the region-aware rules** (and the emitted board opens
  clean in KiCad's own DRC against the same rule), AND connectivity/orphans not
  worse, AND every other corpus board unchanged (no region → 0.2 everywhere).
- New tests: region-aware DRC discriminates in/out of region; dogbone in-region
  at 0.15 is clean.

## STOP / escalate when (hard budget)
- Cap at ~8 substantive iterations / one focused session. If region-aware DRC +
  emission doesn't net a routed_single gain over A1, **declare NO-GO**, revert,
  and write the result in this file (honest floor). Per-region DRC is the
  prerequisite; if step 1 alone is too invasive for the loop, ship step 1
  (region-aware DRC + tests) as a standalone enabler and stop.

## Starting points
- `check_drc.py` global clearance (search `clearance` / `clearance_margin`);
  `obstacle_map.py:36 build_*` (`net_clearances` hook to generalize to regions);
  rule-area parsing in `kicad_parser.py` (see `test_rule_area_keepout.py`);
  `qfp_dogbone_fanout.py` (`_Obstacles.via_ok` clearance, `emit`).

## Anti-goals / dead-ends
- Do NOT lower the global clearance — it would silently weaken DRC everywhere and
  produce boards that fail real fab DRC.
- Do NOT route at 0.15 without the DRC honouring it — that just hides violations.

## RESULT — 2026-06-16 (step-1 enabler SHIPPED; kit route-gain NO-GO)

**Route-gain NO-GO (per A1, not re-litigated).** The headline DONE — full-kit
`routed_single` > A1's 184 endpoint under a 0.15 mm escape region — is **not
reachable**, and A1 already proved why: of kit's 44 hard-skipped escape pads, the
power copper sits *on the radial escape path* (geometry-bound, not clearance-
bound) — placement reaches only **146** even at clearance 0.15 + via 0.3 — and
additive escape vias *displace* the global route into DRC violations with zero
routed benefit. So lowering the in-region clearance recovers nothing. Re-routing
kit (> 180 s) to re-confirm a proven NO-GO would just burn the hard budget; this
loop relies on A1's documented endpoint. **Steps 2 (emit the region in the dogbone
+ drop the in-region collision to 0.15) and 3 (region-aware router cost) are
therefore not done** — they only pay off if a routed gain exists, and they would
perturb kit's (V-)byte-identical dogbone set for nothing.

**Step 1 SHIPPED — region-aware DRC, the reusable enabler.** This is the genuine
value and it is independent of the kit premise (it unlocks any escape-scoped / HDI
/ impedance-region rule later):
- `check_drc.run_drc(..., clearance_regions=[...])` — each region is
  `{'box'|'polygon', 'clearance'}`. A pair is checked at the region's clearance
  **only when both elements lie fully inside that region**; a pair straddling the
  boundary keeps the global bar. Drill/hole-to-hole and board-edge checks are NOT
  region-relaxed (they are separate fab limits). Helpers `_make_region_clearance`
  / `_point_in_region`.
- `kicad_parser.extract_clearance_regions(content)` parses zones named
  `krt_clearance_<mm>` (e.g. `krt_clearance_0.15`). These are ordinary KiCad rule
  areas, so KiCad keeps them and its own DRC honours the tighter value via a
  matching `.kicad_dru` custom rule (`A.insideArea('krt_clearance_0.15')`) — the
  "opens clean in KiCad" path.
- `check_drc.py --region-rules` auto-extracts and applies them.

**Invariant held.** With no regions the DRC is **byte-identical** (corpus violation
counts unchanged vs stash: interf_u 17, kit 0, lvds 1, sonde 0). Unit gate
**33 → 39/39** (+6 in `tests/test_region_clearance.py`: global flags the tight
0.67 mm via pair; in-region 0.15 mm is clean; out-of-region and boundary-straddling
pairs still fail; a `krt_clearance_0.15` zone in the board file is parsed and
honoured end-to-end; no-regions is the identity). Anti-goals respected: the global
clearance is untouched and nothing is routed at 0.15 (no emission/router change).
