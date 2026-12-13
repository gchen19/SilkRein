# Phase 4d-trace-tighten-12 investigation report

Read-only investigation. Production code unchanged on `main` after revert
(`git diff main --stat -- kicad_mcp/` shows only pre-existing
`voltage_divider` example changes from session start, no
`kicad_mcp/kicad_mcp/` source modifications).

## Top-line

- **Recommendation: B3** (post-emission crossing eliminator), reframed:
  enhance the label-fallback path's `_label_clear_endpoint` to detect
  collisions with already-emitted drawn-trace wires, not just bodies +
  text annotations. The existing +X-extension mechanism then routes the
  stub past the crossing.
- **Headline metric: 0 of 13 crossings are between two drawn-traces.**
  All 13 involve at least one label-fallback stub from a FAILED net
  (emitted by `sch_writer`'s legacy path outside the trace solver).
  At drawn-trace decision time `n_cross = 0` for every chosen variant —
  the soft `WIRE_CROSSING_PENALTY_MM` could not have helped because the
  crossing segments did not yet exist.
- **Branch:** `main` — instrumentation reverted, scratch scripts left in
  `scripts/_investigate_tighten12*.py` (not merged).

## 1. Reproduction

`scripts/benchmark_solar_charger_tighten.py --label tighten-12-investigate`
(via `~/SilkRoute/kicad_mcp/.venv/bin/python`):

- **ERC total: 33** — unchanged from post-tighten-11 baseline.
- Per-sheet: `{'/': 6, '/subsystem_0/': 10, '/subsystem_1/': 17}`
- By type: `{'lib_symbol_mismatch': 3, 'isolated_pin_label': 2,
  'label_multiple_wires': 1, 'pin_to_pin': 20, 'power_pin_not_driven': 3,
  'no_connect_connected': 1, 'multiple_net_names': 3}`
- Output: `~/SilkRoute/renders/phase_4d_trace_tighten/tighten-12-investigate/`
- **Crossings counted by `_count_perpendicular_crossings`:** 13
  (subsystem_0=12, subsystem_1=1). Matches the post-tighten-11 reference.

Failed-net warnings observed (these nets fell back to per-pin labels):

```
subsystem_0 (22 nets): +3V0_Display, BQ25622_I2C_SCL, BQ25622_I2C_SDA,
  BQ25622_INT, BQ25622_STAT, DISPLAY_BUSY, DISPLAY_RESET,
  DISPLAY_SPI_CLK, DISPLAY_SPI_CS, DISPLAY_SPI_DATA, FT6336U_INT,
  FT6336U_RST, MCU_UART_RX, MCU_UART_TX, Net-(J8-Pad5..7),
  Net-(R33-Pad2), PREVGH, SWCLK, SWDIO, SWO,
  TPS25810_CC_POL, TPS25810_CHG_EN, TPS25810_CHG_HI_EN,
  TPS25810_FAULT_N, TPS25810_LD_DET_N, VBUS
subsystem_1 (6 nets): +VDC, Net-(D5-Pad1), Net-(J7-Pad1),
  Net-(L3-Pad2), Net-(R2-Pad1), Net-(U2-Pad7)
```

These nets emit their pin-side wires through `sch_writer`'s
**label-fallback path** (`PIN_STUB_LENGTH = 5.08 mm`, see
`kicad_mcp/authoring/sch/constants.py:16`), NOT through
`emit_wire_segments`. The stubs cross drawn-trace segments at
right angles.

## 2. Crossing identification + attribution

Full enumeration in `/tmp/tighten12_crossings_v2.log`. Below is the
attribution to code path (from `/tmp/tighten12_attr.log`).

The single dominant pattern: **`DISPLAY_DATA_CMD edge#0` (J6.11 → U1.27)
claims a Z-polyline through `(271.78, 91.44) → (139.7, 91.44) →
(139.7, 151.13) → (83.82, 151.13)`** (Decision shape: Z; chosen
`score=249.65, n_cross=0, collides=False` from `_score_variant` —
**11 clean variants existed; this was the first by score-tie-break**).
That single polyline contributes one side of 7 of the 13 crossings
(#2, #3, #6, #9, SR-10, SR-11, SR-12).

The other side of those 7 is always a `PIN_STUB_LENGTH = 5.08 mm`
label-fallback stub from a failed net.

Per-crossing attribution (`H` / `V` = horizontal / vertical):

| # | Sheet | One side (drawn-trace) | Other side (label-stub) |
|---|-------|------------------------|--------------------------|
| 1 | sub_0 | label-stub (+3V0)      | label-stub (+3V0)        |
| 2 | sub_0 | V: DISPLAY_DATA_CMD edge#0 (Z, n_cross=0, score 249.65) | H: 5.08 mm stub from TPS25810_CHG_EN-fallback |
| 3 | sub_0 | V: DISPLAY_DATA_CMD edge#0 | H: 7.62 mm stub from BQ25622_I2C_SCL-fallback |
| 4 | sub_0 | H: BQ25622_I2C_SCL edge#1 J5.5–R10.2 (chosen=Z, **collides=True**, fell to label-fallback) | V: label-stub |
| 5 | sub_0 | label-stub (BQ25622_I2C_SCL) | label-stub (BQ25622_I2C_SCL) |
| 6 | sub_0 | V: DISPLAY_DATA_CMD edge#0 | H: label-stub |
| 7 | sub_0 | label-stub (TPS25810_CC_POL) | label-stub (+3V0) |
| 8 | sub_0 | H: MCU_LPUART_TX edge#0 (**A***-route, 8-vert polyline, score=225.7, clean drawn) | V: label-stub |
| 9 | sub_0 | V: DISPLAY_DATA_CMD edge#0 | H: label-stub |
| 10 | sub_0 | V: DISPLAY_DATA_CMD edge#0 | H: label-stub |
| 11 | sub_0 | H: DISPLAY_DATA_CMD edge#0 | V: label-stub |
| 12 | sub_0 | V: DISPLAY_DATA_CMD edge#0 | H: label-stub |
| 13 | sub_1 | label-stub (+3V0) | label-stub (+3V0) Z-shape from R2-Pad1 region |

Counts by category:

- **Drawn-trace × label-stub: 8** (#2, #3, #6, #8, #9, SR-10, SR-11, SR-12).
  All 7 of the DISPLAY_DATA_CMD-side, plus #8 (MCU_LPUART_TX A* line).
  The drawn-trace side had `n_cross=0` at decision time AND multiple
  clean variants — **indifferent**, but with respect to a hypothetical
  obstacle that did not yet exist.
- **Label-stub × label-stub: 5** (#1, #5, #7, SR-13, plus #4 close
  cousin). Both segments emitted by `sch_writer`'s legacy fallback
  path. Trace solver never saw them.
- **Drawn-trace (collides) × label-stub: 0 actual emissions.** Crossing
  #4's H-side matched a polyline that was `collides=True` and got
  dropped to label-fallback; the wire we see in the .kicad_sch is a
  stub, not the drawn polyline. So this is really another
  label-stub × label-stub case.

### Score breakdowns (5 representative)

**A. DISPLAY_DATA_CMD edge#0** (J6.11 → U1.27, the dominant offender):

- 384 variants scored (5 baseline + many U-detour + Z-detour + A*).
- 11 clean variants (`collides=False`), all tied at `score=249.65,
  n_cross=0`. Different x-corridors for the vertical leg: 116.84,
  128.27, 139.7 (chosen), and others. **Indifferent within the tier.**
- Chosen polyline crosses x=139.7 from y=91.44 to y=151.13. Other
  candidate corridors (116.84, 128.27) might also have crossed
  later-emitted label-stubs — investigation did not exhaustively check.

**B. DISPLAY_PWR_EN edge#0** (U1 → U7, no observed crossing):

- 9 clean variants tied at the lowest score; chooser picked the first.
- This edge happens NOT to be involved in the 13 crossings, but
  illustrates the same indifference. Pure tie-break luck.

**C. TPS25810_CHG_HI_EN edge#0** (U1.19 → U5.8, the failed net whose
label-stubs participate in SR-10):

- 28 variants scored, **0 clean** (all `collides=True`). Highest score
  among all variants. Fell back to label-stubs; chooser had no
  alternative.
- The label-stubs at U5.8 and U1.19 then sit at (135.89, 148.59)→
  (140.97, 148.59) etc., which crosses DISPLAY_DATA_CMD's vertical
  at x=139.7.

**D. BQ25622_I2C_SCL edge#1** (J5.5 → R10.2, failed):

- Chosen Z had `score=1000170.91, collides=True`. Fell to labels.
  Both endpoints' 5.08 mm stubs visible in the .kicad_sch.

**E. MCU_LPUART_TX edge#0** (R36 → U1):

- A*-fallback (`shape=8-vert`, `score=225.7, n_cross=0`). Clean.
  Crossing #8's horizontal segment is one segment of this A* polyline
  at y=172.72. The crossing V-segment at x=179.07 is a 7.62 mm stub
  from a TPS25810_CC_POL-fallback near U5.

### Code-path counts

- 100 edge records ran through `emit_wire_segments` (`_score_variant`).
  66 emitted clean (`collides=False`); 34 failed and fell to labels.
- Of the 66 clean: 64 from the elbow / U-detour / Z-detour set; **2 from
  A***  (MCU_LPUART_RX edge#0, MCU_LPUART_TX edge#0). A* contributed
  one side of 1 of the 13 crossings.
- **Crossings where BOTH sides came from `_score_variant`-chosen
  polylines: 0.** (The matcher subsegment-matches some failed
  polylines, but `collides=True` means those are not in the .kicad_sch.)

## 3. cleanup_segments analysis

Disabled cleanup via `TIGHTEN12_NO_CLEANUP=1` (scratch env-var guard
in `cleanup_segments`, reverted before exit):

- **With cleanup (default):** 13 crossings (sub_0=12, sub_1=1).
- **Without cleanup:** **20 crossings** (sub_0=18, sub_1=2), ERC=39.

**cleanup REMOVES crossings**, it does not introduce them. The
collinear-merge step coalesces same-net segments that would otherwise
appear as separate co-linear runs each producing their own crossing
events. B3 reframed as "kill cleanup and add a smarter pass" is
**counter-indicated** — keep cleanup on.

## 4. Iteration order analysis

Code: `trace_lines_emitter.py:611` — `for net_name in sorted(mst.edges_per_net):`

Order is **alphabetic by net name**. Within a net, MST output order.
For solar_charger sub_0: `+3V0_Display, +BATT, +VDC, BOOT0,
BQ25622_*, DISPLAY_*, FT6336U_*, MCU_*, Net-*, RESE, SWCLK, SWDIO,
SWO, TPS25810_*, VBUS`.

DISPLAY_DATA_CMD is emitted before TPS25810_CHG_HI_EN. If
TPS25810_CHG_HI_EN had been emitted FIRST and successfully drawn, it
would have claimed pin-vicinity space; DISPLAY_DATA_CMD's chooser
would then have seen those as hard obstacles and likely picked a
different corridor. **But TPS25810_CHG_HI_EN can't be drawn — all
28 variants collide.** No reorder of drawn-trace nets makes the
TPS25810_* family successful. So **B4 (longest-first) does NOT help**:
the crossing-causing label-stubs come from FAILED nets which always
emit last in the legacy path regardless of solver-internal order.

## 5. Recommendation

**B3 (post-emission crossing eliminator), reframed.**

The brief's B3 described "after `emit_wire_segments` runs, scan for
crossings; re-route the shorter MST edge." That framing assumed
crossings are between two drawn traces. The data shows they're
**between drawn-trace polylines and label-fallback stubs from failed
nets** — which the trace solver never even sees.

The cleanest fit in current architecture:

1. **Extend `_label_clear_endpoint`** in `sch_writer.py:156-270` to
   take an `existing_wires` list and call a `_wire_crosses` predicate
   alongside the existing `_label_anchor_inside_body` /
   `_label_midpoint_inside_body` / `_label_text_collides` checks.
   The function already extends +X up to `_LABEL_DETOUR_MAX_MM` to
   clear bodies and text; the same loop trivially extends to clear
   wires.
2. Pipe the trace solver's emitted `solver_segments` into
   `_label_clear_endpoint` (the legacy label-fallback path already
   runs AFTER `solver_segments` is finalized, so the list is
   available at the call site).

Why not B1/B2/B4:

- **B1 (A* obstacle-map extension)**: A* already includes other-net
  segments as obstacles via `_segment_to_obstacle_bbox` (passed via
  `obs` from the caller). Only 2/66 clean emissions used A*, and only
  1 of the 13 crossings has an A* side. **Low leverage.**
- **B2 (relax hard-obstacle for body bbox)**: would let drawn traces
  cut through bodies — exactly what tighten-6 forbade. AND the soft
  `WIRE_CROSSING_PENALTY_MM` still wouldn't fire because the colliding
  label-stubs aren't visible at decision time. **Doesn't address the
  root cause.**
- **B4 (longest-first global order)**: the crossing-causing segments
  are label-stubs from FAILED nets, which always emit after the solver
  regardless of internal iteration order. No reorder closes any of
  the 13.

### Secondary path (if B3 alone isn't enough)

A second improvement after B3 lands: precompute the failed-net
label-stub positions BEFORE the drawn-trace decision and feed them as
soft obstacles into `_score_variant`'s `other_net_segments`. This
would let tighten-10's existing `WIRE_CROSSING_PENALTY_MM` finally
fire on the DISPLAY_DATA_CMD case (11 indifferent variants → pick the
one that doesn't claim a corridor where failed-net stubs will land).
Architecturally this is invasive — `_label_clear_endpoint` and the
trace solver are currently independent — so do B3 first and measure.

## 6. Investigation completeness checklist

- [x] All 13 crossings identified with coords + net-label assignments
      (label proximity is fuzzy in dense regions; coord-level analysis
      via emit-log subsegment matching is the canonical attribution).
- [x] All 13 attributed to a code path:
  - 7 crossings have one side = DISPLAY_DATA_CMD edge#0 drawn-trace
    (elbow Z-detour; 11 indifferent clean variants).
  - 1 crossing has one side = MCU_LPUART_TX edge#0 (A* fallback).
  - 13 of 13 crossings have at least one side = label-fallback stub.
  - 0 of 13 crossings are between two clean drawn-traces.
- [x] Score breakdowns quoted for 5 representative edges (above).
- [x] `cleanup_segments` contribution measured: −7 crossings
      (20 without cleanup → 13 with cleanup). cleanup helps.
- [x] Iteration order documented: alphabetic by net name; label-stubs
      from failed nets emit after the solver completes regardless of
      order.
- [x] One clear recommendation with data justification.

## Surprises

1. The original brief's mental model ("13 crossings are
   drawn-trace × drawn-trace decisions the soft penalty couldn't tip")
   is wrong. **All 13 crossings involve at least one
   label-fallback stub.** The post-tighten-10 metric noting "0 calls
   with n_cross > 0 AND n_hard == 0" is consistent with the new
   understanding — most chosen variants had `n_cross = 0` at decision
   time precisely because the crossing-causing segments did not yet
   exist.

2. **`cleanup_segments` REDUCES crossings** (20 → 13). The
   collinear-merge step folds redundant same-net segments. Don't
   touch it.

3. **DISPLAY_DATA_CMD edge#0 alone causes 7 of 13 crossings.** A
   single MCU↔display data-line decision picked a backbone corridor
   that 7 other label-stubs later cross. Tie-broken-by-first-clean-
   variant for an 11-way tie — pure luck.

4. **34 of 100 drawn-trace edges fail** and fall back to labels.
   `keepout` was supposed to give us body-collision-free placement;
   the warning `could not satisfy keepout for 58 parts on sheet`
   shows we still have 58 body-overlap pairs after FR + K13 +
   intra-subsystem passes. Many TPS25810_* and BQ25622_* failures
   trace to dense pin-vicinity collisions that A* can't navigate.
   This is upstream of B3 but worth flagging.

## Pointers

- Scratch instrumentation log: `/tmp/tighten12_emit.jsonl`
  (100 per-edge records with variant breakdowns, regenerate with
  `TIGHTEN12_LOG=/tmp/tighten12_emit.jsonl python scripts/benchmark_solar_charger_tighten.py --label tighten-12-instrumented`
  after re-adding the patch — note instrumentation reverted on main).
- Scratch scripts (not merged):
  - `scripts/_investigate_tighten12.py` — first-pass crossing enum.
  - `scripts/_investigate_tighten12_v2.py` — tighter net inference.
  - `scripts/_investigate_tighten12_attribute.py` — attribution via
    subsegment matching against emit log.
- Render outputs:
  - `renders/phase_4d_trace_tighten/tighten-12-investigate/`
  - `renders/phase_4d_trace_tighten/tighten-12-instrumented/`
  - `renders/phase_4d_trace_tighten/tighten-12-nocleanup/`
