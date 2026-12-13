# Phase 4d — Net-label × part-body keepout investigation report

**Investigation slice. READ-ONLY. No production code changes.**

Worktree branch `worktree-agent-a8976e01afdb8ef4a`; production code
unchanged on main (`git diff main --stat -- kicad_mcp/` empty).
Instrumentation reverted.

---

## TL;DR

- **89 label-on-body bbox overlaps** on the solar_charger benchmark
  (`scripts/benchmark_solar_charger_tighten.py --label keepout-investigate-labels`):
  52 anchor-inside-body, 23 midpoint-inside-body, 14 edge-nick. 79
  distinct offending labels; some clip multiple bodies.
- **Headline failure mode is NOT "extension cap saturation" or
  "pin-label truncation".** It is `_label_clear_endpoint` being called
  with `body_bboxes=[]`. Instrumented trace: 162/162 calls on the
  benchmark passed `n_obstacles=0`. The body-clearance predicates
  fire zero times.
- **Why empty?** `sch_writer.py:677` sets
  `label_shift_obstacles = [] if honor_spec_positions else list(sheet_body_bbox_list)`.
  The solar_charger benchmark runs with `honor_spec_positions=True`
  (it's a round-trip), so the bodies list is hard-coded empty.
- **The SINGLE_LABEL path bypasses `_label_clear_endpoint` entirely**
  (`sch_writer.py:996` emits at `decision.anchor` with no clearance
  check). 3 of 79 offending labels were SINGLE_LABEL; 76 were the
  per-pin path. Both paths are equally broken in round-trip mode,
  but for different reasons.
- **Recommendation: K-E — pass `sheet_body_bbox_list` to
  `_label_clear_endpoint` regardless of `honor_spec_positions`,
  AND route the SINGLE_LABEL anchor through the same clearance
  check.** K-A / K-B / K-D treat downstream symptoms of a
  dormant predicate; K-E re-arms the predicate that already
  exists. Estimated closure: 64+ of 79 overlaps (anchor-inside
  + midpoint-inside; edge-nick cases stay by design, as
  tighten-3 comment explains).

---

## 1. Reproduction

```
cd ~/SilkRoute/.claude/worktrees/agent-a8976e01afdb8ef4a
source ~/SilkRoute/kicad_mcp/.venv/bin/activate
python ~/SilkRoute/.claude/worktrees/agent-a8976e01afdb8ef4a/scripts/benchmark_solar_charger_tighten.py --label keepout-investigate-labels
```

Outputs:
- `renders/phase_4d_trace_tighten/keepout-investigate-labels/subsystem_0.kicad_sch`
- `renders/phase_4d_trace_tighten/keepout-investigate-labels/subsystem_1.kicad_sch`
- `…/solar_charger_full.kicad_sch` (root, no labels)
- `…/solar_charger_full.erc.json` — **33 errors** (unchanged from
  tighten-14-f4 baseline; we're chasing visual label-on-body
  overlaps, not ERC)

Per-sheet stats:
- subsystem_0: 111 labels (84 plain, 27 global, 0 hier), 100 part
  symbols
- subsystem_1: 59 labels (47 plain, 12 global, 0 hier), 115 part
  symbols

## 2. Per-overlap enumeration (top-30 representatives)

Method: for every emitted `(label …)` / `(global_label …)` /
`(hierarchical_label …)` block in `subsystem_{0,1}.kicad_sch`,
compute its rendered text bbox via `annotation_text_bbox` from
`sch/text_layout.py`. Compute every placed symbol's world body
bbox via the same formula `body_world_bbox` uses (Y-flip of
library bbox corners, rotated by part rotation, translated by
`at_mm`). Flag every full bbox-bbox intersection (any overlap, not
just midpoint-inside).

Script: `scripts/_investigate_keepout_labels.py`. Run on the
benchmark output:

```
python ~/SilkRoute/.claude/worktrees/agent-a8976e01afdb8ef4a/scripts/_investigate_keepout_labels.py
```

| # | sheet | label_text | type | anchor | body_ref | body_lib | category | overlap (dx × dy mm) |
| - | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | subsystem_0 | `TPS25810_CHG_HI_EN` | label | (88.90, 118.11) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 13.72 × 1.27 |
| 2 | subsystem_0 | `DISPLAY_SPI_DATA` | label | (88.90, 153.67) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 12.19 × 1.27 |
| 3 | subsystem_0 | `DISPLAY_SPI_CLK` | label | (88.90, 148.59) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 11.43 × 1.27 |
| 4 | subsystem_1 | `TPS61235P_INACT` | global_label | (223.52, 50.80) | U2 | TPS61235PRWLR:TPS61235PRWLR | anchor-inside-body | 11.43 × 1.27 |
| 5 | subsystem_0 | `BQ25622_I2C_SCL` | label | (147.32, 110.49) | U5 | TPS25810RVCR:TPS25810RVCR | midpoint-inside-body | 11.43 × 1.27 |
| 6 | subsystem_0 | `TPS25810_CHG_EN` | label | (88.90, 115.57) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 11.43 × 1.27 |
| 7 | subsystem_0 | `TPS25810_CHG_HI_EN` | label | (138.43, 148.59) | U5 | TPS25810RVCR:TPS25810RVCR | midpoint-inside-body | 11.18 × 1.27 |
| 8 | subsystem_0 | `DISPLAY_SPI_CS` | label | (88.90, 146.05) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 10.67 × 1.27 |
| 9 | subsystem_0 | `Net-(R33-Pad2)` | label | (88.90, 105.41) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 10.67 × 1.27 |
| 10 | subsystem_0 | `DISPLAY_RESET` | label | (88.90, 128.27) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 9.91 × 1.27 |
| 11 | subsystem_1 | `Net-(U2-Pad7)` | label | (223.52, 35.56) | U2 | TPS61235PRWLR:TPS61235PRWLR | anchor-inside-body | 9.91 × 1.27 |
| 12 | subsystem_1 | `Net-(D5-Pad1)` | label | (170.18, 17.78) | U3 | BQ25622RYKR:BQ25622RYKR | midpoint-inside-body | 9.91 × 1.27 |
| 13 | subsystem_1 | `Net-(D5-Pad1)` | label | (170.18, 20.32) | U3 | BQ25622RYKR:BQ25622RYKR | anchor-inside-body | 9.91 × 1.27 |
| 14 | subsystem_0 | `+3V0_Display` | label | (152.40, 151.13) | U5 | TPS25810RVCR:TPS25810RVCR | anchor-inside-body | 9.14 × 1.27 |
| 15 | subsystem_0 | `DISPLAY_BUSY` | label | (88.90, 125.73) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 9.14 × 1.27 |
| 16 | subsystem_0 | `TPS25810_CHG_EN` | label | (138.43, 143.51) | U5 | TPS25810RVCR:TPS25810RVCR | midpoint-inside-body | 8.89 × 1.27 |
| 17 | subsystem_0 | `FT6336U_INT` | label | (88.90, 135.89) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 8.38 × 1.27 |
| 18 | subsystem_0 | `FT6336U_RST` | label | (88.90, 138.43) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 8.38 × 1.27 |
| 19 | subsystem_0 | `MCU_UART_RX` | label | (88.90, 133.35) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 8.38 × 1.27 |
| 20 | subsystem_0 | `MCU_UART_TX` | label | (88.90, 130.81) | U1 | MCU_ST_STM32L4:STM32L451CETx | anchor-inside-body | 8.38 × 1.27 |
| 21 | subsystem_1 | `BQ25622_QON` | global_label | (171.45, 38.10) | U3 | BQ25622RYKR:BQ25622RYKR | anchor-inside-body | 8.38 × 1.27 |
| 22 | subsystem_1 | `BQ25622_PG` | global_label | (170.18, 27.94) | U3 | BQ25622RYKR:BQ25622RYKR | anchor-inside-body | 7.62 × 1.27 |
| 23 | subsystem_1 | `BQ25622_PG` | global_label | (162.56, 27.94) | U3 | BQ25622RYKR:BQ25622RYKR | anchor-inside-body | 7.62 × 1.27 |
| 24 | subsystem_1 | `TPS25810_UFP_N` | global_label | (172.72, 74.93) | U8 | 74xGxx:SN74LVC1G00DBV | midpoint-inside-body | 7.62 × 1.27 |
| 25 | subsystem_1 | `TPS61235P_EN_N` | global_label | (172.72, 80.01) | U8 | 74xGxx:SN74LVC1G00DBV | midpoint-inside-body | 7.62 × 1.27 |
| 26 | subsystem_1 | `Net-(L3-Pad2)` | label | (38.10, 162.56) | U4 | MAX38641AELT-:MAX38641AELT+ | midpoint-inside-body | 7.37 × 1.27 |
| 27 | subsystem_1 | `Net-(J7-Pad1)` | label | (148.59, 35.56) | U3 | BQ25622RYKR:BQ25622RYKR | midpoint-inside-body | 7.37 × 1.27 |
| 28 | subsystem_1 | `Net-(R2-Pad1)` | label | (148.59, 33.02) | U3 | BQ25622RYKR:BQ25622RYKR | midpoint-inside-body | 7.37 × 1.27 |
| 29 | subsystem_1 | `BQ25622_QON` | global_label | (148.59, 38.10) | U3 | BQ25622RYKR:BQ25622RYKR | midpoint-inside-body | 5.84 × 1.27 |
| 30 | subsystem_1 | `BQ25622_PG` | global_label | (148.59, 27.94) | U3 | BQ25622RYKR:BQ25622RYKR | midpoint-inside-body | 5.08 × 1.27 |

Counts by sheet:

| sheet | overlaps | anchor-inside-body | midpoint-inside-body | edge-nick | distinct offending labels |
| - | - | - | - | - | - |
| subsystem_0 | 59 | 39 | 11 | 9 | 53 |
| subsystem_1 | 30 | 13 | 12 | 5 | 26 |
| **total** | **89** | **52** | **23** | **14** | **79** |

Of the 79 distinct offending labels, **3** were emitted via the
trace_solver `SINGLE_LABEL` path (UUID prefix `label/single/…`)
and **76** via the per-pin/cross-sheet paths.

## 3. Root-cause analysis (5 representative overlaps)

Method: instrumented `_label_clear_endpoint` with a global trace
list (`_INVESTIGATE_TRACE`) capturing every call's `body_bboxes`,
`text_obstacles`, `existing_wires`, and outcome. Re-ran the
benchmark; reverted instrumentation before exit (verified via
`git diff --stat -- kicad_mcp/`).

Captured trace at:
`renders/phase_4d_trace_tighten/keepout-investigate-instrumented/label_clear_trace.json`

**Aggregate trace summary (162 total calls):**

| outcome | count |
| - | - |
| `entered` | 162 |
| `default_clear` | 158 |
| `default_collides_starting_extension` | 4 |
| `exhausted` | 1 |

**Every `entered` event had `n_obstacles=0` and `n_text_obs=0`.**
That is the entire body-clearance subsystem being told there are
no bodies to dodge.

The 4 `default_collides` events were triggered by `stub_crosses` —
the wire-crossing predicate (`_stub_crosses_wire`, tighten-12)
fired because `existing_wires` had 64–172 segments. The body
predicates (`_label_anchor_inside_body`, `_label_midpoint_inside_body`,
`_label_text_collides`) returned False on all four cases — not
because the labels were clear of bodies, but because `obstacles`
was empty.

### Walk-throughs

**Overlap #1 — `TPS25810_CHG_HI_EN at (88.90, 118.11) → U1`**

Pin (83.82, 118.11) on the left side of U1 (an STM32L451CETx
SOIC-shaped body spanning x=86.36 .. 111.76). Outward direction
is `-X`. Default +X stub end lands at (88.90, 118.11), which is
INSIDE the body. This is the canonical tighten-5 scenario.

Trace event:
```
{outcome: entered, pin_world: [83.82, 118.11], label_text: "TPS25810_CHG_HI_EN",
 n_obstacles: 0, n_text_obs: 0, n_wires: 150,
 own_ref_bbox: [86.36, 85.09, 111.76, 158.75]}
{outcome: default_clear, chosen_end: [88.90, 118.11]}
```

Reading: `_label_anchor_inside_body([88.90, 118.11])` returned
False because the `obstacles` list (≡ `body_bboxes` param) was
empty. The own_ref_bbox WAS passed in — the comment at
`sch_writer.py:188` claims tighten-5 stopped excluding it — but
the function never adds it to `obstacles`. The fix described by
the tighten-5 comment relies entirely on the caller passing the
own body in `body_bboxes`. In round-trip mode that doesn't happen.

**Overlap #5 — `BQ25622_I2C_SCL at (147.32, 110.49) → U5`**

Pin (142.24, 110.49) on the left side of U5. Default +X end at
(147.32, 110.49). U5 body spans x=140.97..166.37 — the anchor IS
just outside the body proper (147.32 > U5.bx0=140.97 + 6mm
margin) but the label EXTENT extends rightward 11.43 mm,
overrunning U5 entirely. The midpoint at x≈153 lands well inside.

Trace event (in the 158-event `default_clear` cluster):
```
{outcome: entered, pin_world: [142.24, 110.49], ..., n_obstacles: 0}
{outcome: default_clear, chosen_end: [147.32, 110.49]}
```

Same root cause — `_label_midpoint_inside_body` short-circuited
on empty obstacles.

**Overlap #4 — `TPS61235P_INACT (global_label) at (223.52, 50.80) → U2`**

Pin (218.44, 50.80) right side of U2. Default +X end (223.52, 50.80)
— but global_label bodies are typically wider than plain labels
(this is 16 chars × 1.27 × 0.6 = 12.19 mm rendered). U2's body
spans x≈218..230. The label runs from 223.52 to 235.71, crossing
through U2's right edge to the body interior.

Same trace pattern: `n_obstacles=0`, no body check fires.

**Overlap #21 — `BQ25622_QON (global_label) at (171.45, 38.10) → U3`**

Pin location implies global_label was emitted at the END of a
hierarchical/global-label stub computed by `_label_clear_endpoint`.
The stub computation again ran with empty body list, so even
though U3's body spans the destination region, nothing diverted
the stub.

**Overlap #14 — `+3V0_Display at (152.40, 151.13) → U5`**

This is the most embarrassing case: a SHORT label (4-char
"+3V0_Display" rendered as 12 chars = 9.14 mm wide) that lands
fully inside U5. `+3V0_Display` is a power-style net but doesn't
match `POWER_NET_REGEXES` so it goes the plain-label route. Once
again, `body_bboxes=[]`, no clearance check.

### Common findings

For ALL 162 traced calls, `n_obstacles=0`. The keepout subsystem
is effectively disabled on this benchmark. The 11 cases where
tighten-3 was supposed to fire ("anchor inside its own body
because pin outward is -X") all silently pass through.

The own_ref_bbox parameter is dead in round-trip mode: it is
passed (the trace shows correct values) but never consulted —
the function relies on the caller including it in body_bboxes.

The SINGLE_LABEL path doesn't appear in this trace at all. Of
8 SINGLE_LABEL emissions, 3 happen to overlap a body. Anchor for
SINGLE_LABEL is `decision.anchor` from `decide_labels` — that
function's `_try_directions` checks obstacle_bboxes only to pick
a DIRECTION (which is ignored at emit time — `emit_label` always
renders left-justified at +X regardless). So the anchor itself
is the wire-chain leaf endpoint, unchecked for body clearance.

## 4. Category counts → failure modes

| failure mode | count | fix area |
| - | - | - |
| **dormant predicate (body_bboxes=[] in round-trip)** | 75 / 79 distinct labels | `sch_writer.py:677` — `label_shift_obstacles = []` branch |
| **SINGLE_LABEL anchor unchecked** | 3 / 79 distinct labels | `trace_solver/label_placement.py` SINGLE_LABEL branches; `sch_writer.py:996` |
| **extension cap saturation (fresh emission mode)** | 11 / 128 calls when `honor_spec_positions=False` (verified separately) | `_LABEL_DETOUR_MAX_MM` |
| **bbox truncation (pin-label inscriptions)** | 0 observed | (would be K-A territory; not the actual hot path) |
| **edge-nick by design** | 14 / 89 overlap rows | tighten-3 says don't shift these (cardinal-switch breaks nets) |

Notes:

- "Extension cap saturation" IS a real failure mode but **only
  fires in `honor_spec_positions=False` mode**. A separate run
  with that flag (`scripts/_investigate_keepout_fresh.py`) shows
  128 calls, 84 default-clear, 44 entered extension, 11
  exhausted, with `n_obstacles=171–174` and `n_text_obs=32–53`.
  In fresh mode the body-clearance works AT ALL, and 11 cases
  legitimately can't find clearance within 15 mm.
- "Bbox truncation (pin-label inscriptions)" — the brief listed
  this as a candidate failure mode. I see NO evidence of this on
  solar_charger. All 52 anchor-inside-body cases have the label
  anchor strictly inside the symbol's body rectangle (the
  rectangle from `(rectangle (start …) (end …))` declarations in
  the symbol block), not in the pin-label inscription zone
  outside the body. Pin-label inscriptions extend INWARD from
  the pin tip, but our `body_world_bbox` already covers the body
  proper; an anchor inside the body proper is well inside any
  pin-label inscription zone too. The current predicate would
  catch all 52 — IF body_bboxes weren't empty.

## 5. Fix-path candidates

**K-A — Enrich body bbox to include pin-label inscriptions.**
- Affects `keepout.py` body bbox at the SOURCE; downstream
  consumers (placer K22/K23, FR repulsion, label clearance,
  trace solver obstacle list) all see the enriched bbox.
- **Verdict: not the failure mode we observed.** All 52
  anchor-inside-body cases place the label anchor inside the
  symbol's body rectangle, NOT in an inscription zone outside the
  body but inside the IC outline. Enriching wouldn't matter when
  the predicate isn't running at all.
- Real risk: enrichment would INFLATE every body bbox by
  ~2.54 mm on each side that has pins (the pin-label
  inscription's typical extent). That would tighten the placer's
  keepout, possibly causing some currently-tight subsystems to
  trip the audit (`could not satisfy keepout for N parts`). Not
  worth doing speculatively without a fixture that demonstrates
  the pin-label-overlap failure.

**K-B — Raise `_LABEL_DETOUR_MAX_MM` from 15 to 20 or 25 mm.**
- Closes 0 / 75 dormant-predicate cases on this benchmark
  (predicate not running).
- Could close up to 11 exhausted cases in fresh mode.
- Cheap; non-destructive. But this is treating a downstream
  symptom for a small slice of failures.

**K-C — Add -Y / +Y candidates after +X exhausts.**
- Tighten-3 commit (`5bfcfad`-era) explicitly forbade this. The
  reasoning: switching the stub axis can route the wire into
  another net's wire endpoint and electrically merge them.
- Wire-aware predicates added in tighten-12 partially mitigate
  this (a perpendicular stub gets checked for crossings now), but
  the merge concern was about endpoint-coincidence with the SAME
  axis, not crossings — that hazard still exists.
- Also closes 0 / 75 dormant-predicate cases on this benchmark.

**K-D — Long-label-aware +X start anchor.**
- "If `len(label_text) > 8`, start the +X anchor 1 PLACEMENT_GRID
  further out." Cheap. Reduces overlap proportional to text
  length.
- But: closes 0 / 75 dormant-predicate cases on the benchmark.
  The predicate that should sift "is this anchor inside a body"
  isn't running.

**K-E (RECOMMENDED) — Re-arm the dormant predicate.**

Two changes:

1. **`sch_writer.py:676–678`:** drop the `[] if honor_spec_positions`
   branch. The original tighten-3 rationale was "we don't want to
   re-emit at shifted positions because that breaks round-trip
   connectivity-by-name." But the labels generated by the EMITTER
   are not round-trip-preserved — they're emitted fresh each
   build_sch call regardless. The extracted source's label
   positions aren't being preserved; `honor_spec_positions` only
   preserves PART positions (`at_mm`). The current branch was
   over-broad protection.

2. **`trace_solver/label_placement.py` SINGLE_LABEL branches:**
   pass the `anchor` through a `_label_anchor_clear()` helper
   that mirrors `_label_anchor_inside_body` + the +X extension
   loop. Today's code calls `_try_directions` for direction
   selection only; the anchor is left wherever the wire chain
   landed.

Estimated closure (data-justified):

- 52 anchor-inside-body cases → currently caught by
  `_label_anchor_inside_body` if obstacles populated.
- 23 midpoint-inside-body cases → currently caught by
  `_label_midpoint_inside_body` if obstacles populated.
- 14 edge-nick cases → tighten-3 explicitly accepts.
- **Estimated 75/89 (84%) closed** by change (1) alone.
- 3 SINGLE_LABEL overlaps → closed by change (2).
- **Estimated 78/89 (88%) closed combined.**

The change is in-spirit with tighten-3's design (predicate +
loop already exists) and requires no new geometry. It re-enables
the K22/K25 audit infrastructure that's been dormant for round-
trip emission since `honor_spec_positions` was added.

**Secondary path: K-B (raise extension cap) is a good follow-up
slice** for the 11 fresh-mode exhausted cases — those are
legitimately stuck at 15 mm. But K-E first; otherwise raising
the cap moves the wall but won't fix the dormant predicate.

## 6. Default-off impact analysis

**voltage_divider** (canary, 2-part SPICE-tested divider, fresh
emission `honor_spec_positions=False`):
- Body-clearance predicate already runs; 0 calls would change
  outcome. K-E change (1) is a no-op for fresh emission paths.
- Risk: ZERO. Renders today are clean.

**charger_and_usb_pd** (round-trip via solar_charger source, 27
parts):
- Currently round-trips with `honor_spec_positions=True` — body
  bboxes pass-through to clearance predicates would START
  shifting labels off bodies.
- Risk: round-trip extractor pinning. If the EMIT writes labels
  at shifted positions, the next EXTRACT will read those shifted
  positions and feed them back. After 1–2 round-trips this
  stabilizes (label is at a body-clear position, next emit
  doesn't need to shift further).
- The xfail status of charger_and_usb_pd is due to a USB-C stub-
  on-pin collision (per project memory), unrelated to label
  positioning. K-E shouldn't degrade that further.

**cm5_minima** (multi-sheet round-trip testbed):
- Same shape as charger_and_usb_pd round-trip; smaller. Expected
  to round-trip cleanly today; K-E should improve label
  positions, not regress connectivity.
- Risk: low — same stabilization argument.

**solar_charger** (the actual hot path here):
- Today: 89 label-on-body overlaps. K-E projected: ~11
  remaining (the edge-nick + the round-trip-stabilization
  residuals).
- ERC delta: TBD. K-E should be net-neutral on ERC; labels
  moving off bodies onto adjacent clear space doesn't change
  net binding by name. There may be small `isolated_pin_label`
  drift if a stretched stub ends up not reaching the row it
  came from — but that's caught by current `chain_complete`
  guard in `decide_labels`.

## 7. Investigation completeness

- [x] All net labels on solar_charger enumerated (170 total: 111
  + 59)
- [x] All on-body overlaps counted + categorized (89 overlaps,
  79 distinct labels, 3 categories)
- [x] 5 representative overlaps walked back to root cause via
  instrumented trace (`label_clear_trace.json`)
- [x] Counts per failure mode quoted with data references
- [x] One fix-path recommendation (K-E) with data
- [x] Default-off impact analyzed for voltage_divider /
  charger_and_usb_pd / cm5_minima / solar_charger

## Appendix — Files referenced

- `kicad_mcp/authoring/sch_writer.py:153-323` —
  `_label_clear_endpoint`
- `kicad_mcp/authoring/sch_writer.py:676-678` — the dead branch
- `kicad_mcp/authoring/sch_writer.py:1006-1010, 1335-1345,
  1369-1376, 1431-1440` — the 4 call sites
- `kicad_mcp/authoring/sch_writer.py:990-996` — SINGLE_LABEL emit
- `kicad_mcp/authoring/trace_solver/label_placement.py:589-602,
  631-644` — SINGLE_LABEL decision (anchor unchecked)
- `kicad_mcp/authoring/sch/text_layout.py:36-64` —
  `annotation_text_bbox`
- `kicad_mcp/authoring/sch/keepout.py:25-74` —
  `keepout_half_extents` (NOT the bbox shape — that lives in
  `body_world_bbox`)
- `kicad_mcp/authoring/sch/geometry.py:143-161` —
  `body_world_bbox`
- `scripts/benchmark_solar_charger_tighten.py` — benchmark
- `scripts/_investigate_keepout_labels.py` — overlap enumerator
  (kept; investigation scratch)
- `scripts/_investigate_keepout_instrumented.py` — instrumented
  builder, round-trip mode (kept; reads worktree sch_writer
  which has been reverted to canonical)
- `scripts/_investigate_keepout_fresh.py` — instrumented
  builder, fresh emission mode (kept)
- `renders/phase_4d_trace_tighten/keepout-investigate-labels/` —
  benchmark output
- `renders/phase_4d_trace_tighten/keepout-investigate-instrumented/label_clear_trace.json`
  — instrumented per-call trace (162 events, round-trip)
- `renders/phase_4d_trace_tighten/keepout-investigate-fresh/label_clear_trace.json`
  — instrumented per-call trace (267 events, fresh)
