# SR-188 quality-at-scale — held-out corpus first full quality pass (2026-07-13/14)

Branch `feat/sch-gd-heldout-corpus`, worktree `agent-a55fa591f7e7e80a1`.
Follows `design/sch_gd_197_next_session_kickoff_2026-07-13.md` §2 (the perf
lane closed with SR-197; this opens the quality lane it was the means to).

Everything below is MEASUREMENT on the held-out test set — per
`tests/datasets/held_out/README.md` no lever/threshold/golden may be tuned on
these numbers; they steer which *generic* work to do next.

## 1. Fresh full-validation sweep (build + ERC + netlist + diagnose + render)

`scripts/pcb_to_spec.py validate` per board, quiet-ish box, S6-era tree
(post S6-a/b1/c/e). Renders + artifacts in `tests/datasets/held_out/<fx>/render/`.

| board | parts | nets | lethal | HARD | SOFT | cosm | ERC | netlist_ok | secs |
|---|---|---|---|---|---|---|---|---|---|
| bq25622_planes | 12 | 11 | 0 | 0 | 11 | 12 | 0 | True | 6.4 |
| esp_prog | 18 | 24 | 0 | 7 | 38 | 48 | 0 | True | 11.5 |
| sonde_u | 25 | 42 | **16** | 10 | 32 | 63 | 0 | True (was False 07-08) | 17.9 |
| interf_u | 25 | 173 | 3 | 16 | 218 | 161 | 0 | **False** → SR-249 | 336.3 |
| tigard | 92 | 85 | 1 | 31 | 199 | 218 | 0 (was 55!) | True (was False) | 1978.0 |
| kit | 160 | 278 | **34** | 76 | 536 | 472 | 0 | **False** → SR-249 | 4754.6 |

Deltas vs the 2026-07-08 scorecard: interf_u and kit now BUILD (were
OverflowError / ValueError crashes); tigard went ERC 55→0 + netlist
False→True; sonde_u netlist False→True. The SR-197 perf arc plus the
intervening fixes turned "does it run" into "what does it ship".

### 1a. kit (160 parts / 278 nets, fidelity=full, 79 min)

- **netlist_ok=False — second SR-249 instance**: `{C102.1,C103.1,L101.2,U102.74}`
  + `{C107.1,R125.2,U102.73,Y101.1}` merged into one net (U102 adjacent pins
  73/74; one side is the Y101 crystal net). 4× `inter_net_wire_overlap` on
  the sheet.
- 34 lethal, incl. a class unseen below 160 parts:
  **10× `inter_net_power_symbol_overlap`** (different-net power glyphs
  stacked), + 7 wire_through_body, 5 wire_through_foreign_pin,
  4 wire_over_pin_stub, 3 crossings, 1 wire_over_power_glyph.
- Defect bulk unchanged: `label_over_pin_text` 392 = 73 % of kit's SOFT.
- **Sheet overflow at its worst**: the A4 frame + title block sit mid-content;
  most of the 160 parts render outside the page (render/spec.png).

## 2. Defect-mass quantification (kickoff §2.2)

Aggregate over all 6 boards:

- tiers: lethal 54 / HARD 140 / SOFT 1034 / cosmetic 974
- **`soft:label_over_pin_text` = 826 = 80 % of all SOFT** — the ≤30-part
  corpus's "big-IC crowding" bulk (69 %, SR-181–SR-183/SR-192) is not just present
  at scale, it *concentrates* (interf_u 199/218, tigard 180/199, kit 392/536).
  SR-192's diagnosis (placement-bound, outside refine's action space) transfers
  intact.
- `cosmetic:structural_pin_label` 573 (59 % of cosmetic) — same family.
- `hard:wire_through_own_power_body` 75 = 54 % of HARD (the SR-200/SR-247 class).
- Lethals cluster, not spread: 16 of sonde_u's are ONE hotspot (§2 mode 1);
  kit's 34 include 10× `inter_net_power_symbol_overlap` (stacked different-net
  power glyphs — a class that first appears at 160 parts) and the SR-249 family.

### New, scale-only failure modes (don't exist ≤30 parts)

1. **Routing-congestion hotspot** — sonde_u ships 16 lethals, ALL in the
   ~8×10 mm region at U1(74LS125)'s pin field: 8× inter_net_wire_crossing,
   4× wire_through_foreign_pin, 2× wire_through_body, 1× inter_net_wire_overlap.
   Many nets converging on one part's pin band; the ≤30-part corpus never has
   this fan-in density. Render: `held_out/sonde_u/render/spec.png` + annotated
   `renders/schematic/2026-07-13/197-vlm-sonde_u/`.
2. **Collinear different-net overlap ⇒ net MERGE** — interf_u nets
   {P1.9–U9.75}, {P1.7–U9.69}, {P1.10–U9.67} (DB25 ↔ 120-pin IC parallel
   runs) share a y-track; KiCad's netlister merges touching collinear wires:
   spec 173 nets → emit 171, netlist_ok=False. Filed **SR-249**. The
   `inter_net_wire_overlap` lethal detector flags the mechanism; tigard and
   sonde_u each carry 1 non-merging instance of the same defect.
3. **Sheet overflow** — tigard (92 parts) exceeds the hard-coded A4 frame;
   the right part-column renders past the border. kit (160 parts) is the
   extreme: the frame + title block sit mid-content with most of the board
   outside the page. `_center_translation` (serialize.py) knowingly
   pins-to-margin on overflow; `_PAGE_DIMS` already has A3. Candidate slice:
   `paper="auto"` = smallest page fitting the content bbox (byte-identical
   for all-fits-A4 boards by construction).
4. **Stacked different-net power glyphs** — kit ships 10×
   `inter_net_power_symbol_overlap` lethals (first appearance ≥160 parts);
   power-symbol placement collides across nets once glyph density is high
   enough.

## 3. SR-217 inverted-verdict + PR SR-228 guard at scale (kickoff §2.3)

Refine OFF/ON A/B (`scratchpad/vlm_refine_ab.py`, honest ship-frame scoring)
and guard-ON runs (`scratchpad/refine_guard_eval.py`):

| board | descent claims | shipped honest Δ | guard verdict | correct? |
|---|---|---|---|---|
| sonde_u | −116 | **+25.9 WORSE** (1755.7→1781.6) | **reverted** | ✓ |
| esp_prog | −103 | +0.6 flat | **reverted** | ✓ |
| interf_u | −322 | **−259 BETTER** (3638.2→3379.1), HARD 6→2 | **kept** | ✓ |

- SR-217's inversion **reproduces** (sonde_u, same +25.9) but is **not
  universal**: interf_u's descent win survives the pipeline. A blanket
  refine-OFF at scale would be wrong; the per-board final-frame guard is the
  right shape.
- The guard's contract (lethal/HARD held AND honest cost strictly drops)
  makes the right call 3/3. Note sonde_u's ON arm is lex-better (−1 lethal
  −1 HARD) yet cost-worse — the guard's deliberate not-lex-first choice is
  what catches it; the render confirms the sheet is not visibly better ON.
- Guard overhead = the refine-OFF arm re-run ≈ +10 % of the ON wall on
  interf_u (34 s on 348 s), trivial on small boards.

**Default-ON path (follow-up, NOT done):** on the tuning corpus refine wins
(mcu −46.7, tps61235 −24.5) so the guard should keep it everywhere there ⇒
guard default-ON is *expected* byte-identical on the full 33-fixture floor
set — but that must be PROVEN (the SR-245 lesson: full floor set incl. vendor
ICs) before any flip, plus a decision on selection-path cost (guard inside
`_run_once` would double every auto-select candidate emit; probably gate the
FINAL emit only). Gate train full + byte-compare is the shape.

## 4. Refine-descent convergence probe (kickoff §3, load-independent)

Env-gated instrument (`KICAD_MCP_REFINE_STATS_FILE`) added to
`legibility_refine.py` (reversible; byte-identical when unset — stats go to a
side JSONL). PHASE-1 greedy descent, `max_iters=40`:

| board | p1_iters | converged | p1_accepts | p2_accepts | n_caps | n_labels |
|---|---|---|---|---|---|---|
| bq25622_planes | 5 | yes | 4 | 0 | 7 | 10 |
| esp_prog | 4 | yes | 3 | 2 | 4 | 33 |
| sonde_u | 3 | yes | 2 | 3 | 3 | 27 |
| interf_u | 16 | yes | 15 | 4 | 6 | 190 |
| tigard | 40 | yes (at cap) | 39 | 11 | 26 | 222 |
| kit | 40 | **NO — capped** | 40 | 79 | 36 | 401 |

Verdict on the kickoff-§3 hypothesis: the descent is **not churning** —
every board ≤92 parts converges (tigard exactly at the 40-iter boundary).
kit is the opposite of churn: it accepts an improvement on EVERY iteration to
the cap (descent cost 14439.9→9773.1, −32 %, truncated mid-descent). So a
"convergence fix" has nothing to cut; kit's 14 147 `_score` calls are all
productive. Raising `max_iters` would spend MORE wall to deepen a
descent-internal win whose survival through the pipeline is exactly what the
SR-228 guard has to adjudicate (§3) — not a perf lever, a quality experiment.

## 5. Where the lever actually is

Refine's action space (nudge 3–26 caps + slide labels) cannot touch the 87 %
SOFT bulk — that is *placement* of tall-pin-column parts and their label
banks (SR-192 territory) — nor the lethal hotspots, which are *routing*
(congestion fan-in, collinear overlap SR-249). Post-SR-197 priority order:

1. **SR-249 net-merge** — correctness, small router/emit-time fix (occupancy
   index already indexes segments); also gate `netlist_ok` RED in the
   validation card.
2. **Routing congestion at many-net pin fields** (sonde_u hotspot class) —
   needs a router-side crossing-avoidance or escape-pattern treatment.
3. **SR-192 at scale** — the 87 % bulk; placement-bound, the existing epic.
4. **paper="auto"** — cheap serializer slice for the overflow class.
5. Guard default-ON byte-identity proof over the full floor set (§3).

## 6. Session artifacts

- `scratchpad/heldout_sweep.sh` + `heldout_sweep_{quick,kit}.log` — sweep driver.
- `scratchpad/refine_guard_eval.py` + `.log` — guard verdict extractor.
- `scratchpad/vlm_refine_ab_20260713.log` / `vlm_refine_ab.json` (07-11 table
  preserved as `vlm_refine_ab_20260711.json`).
- `scratchpad/refine_stats_<board>.jsonl` — convergence probe output.
- Fresh renders: `tests/datasets/held_out/<fx>/render/spec.png` (+ annotated
  A/B pairs under `renders/schematic/2026-07-13/197-vlm-{sonde_u,interf_u}/`).
- Issues: **SR-249 filed**; SR-197 CLOSED (perf goal met — see closing comment).
