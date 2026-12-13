# Phase 4d-trace-tighten-14 investigation report

Read-only investigation. Production code unchanged on `main` after revert
(`git diff main --stat -- kicad_mcp/` shows only `voltage_divider` example
churn from session start; no `kicad_mcp/kicad_mcp/` source modifications
landed).

## Top-line

- **Recommendation: F4 — make the power-symbol L-detour decision aware of
  `solver_segments`.** Pass the (already-computed) solver MST segments into
  the per-pin power-loop and choose `detour_x` / `target_y` to avoid
  perpendicular crossings, the same way `_label_clear_endpoint` already
  consults the list. Default-off-safe by construction (`solver_segments==[]`
  in legacy mode).
- **Headline metric — hypothesis REFUTED.** Of the 10 visible crossings, the
  hypothesized "(label-stub, power-sym-L-detour)" cluster is only **2 of 10
  (20%)**, not the ~9 of 10 the post-tighten-13 memory predicted. The actual
  dominant bucket is **(power-sym, solver-MST) = 5 of 10 (50%)** —
  power-symbol L-detour segments crossing trace-solver MST drawn lines that
  the power-loop has no visibility into. A further 2 of 10 are
  (solver-MST, solver-MST) — pure inter-net solver crossings that none of
  F1-F3 address.
- **Branch:** `worktree-agent-abbe4c24fe620eba9` (rebased onto main =
  `cb1f056`). Scratch instrumentation (sch_writer.py `TIGHTEN14_LOG` env
  hook, benchmark `WORKTREE` path override) lives only in the worktree —
  not on main. Scratch scripts under `scripts/_investigate_tighten14*.py`,
  also worktree-only.

## 1. Reproduction

Command: `scripts/benchmark_solar_charger_tighten.py --label tighten-14-investigate`
(via `~/SilkRoute/kicad_mcp/.venv/bin/python`).

- **ERC total: 33** — unchanged from post-tighten-13 baseline.
- Per-sheet: `{'/': 6, '/subsystem_0/': 10, '/subsystem_1/': 17}`
- By type: `{'lib_symbol_mismatch': 3, 'isolated_pin_label': 2,
  'label_multiple_wires': 1, 'pin_to_pin': 20, 'power_pin_not_driven': 3,
  'no_connect_connected': 1, 'multiple_net_names': 3}`
- Output: `~/SilkRoute/renders/phase_4d_trace_tighten/tighten-14-investigate/`
- **Crossings counted by perpendicular-only walker:** 10
  (subsystem_0 = 9, subsystem_1 = 1). Matches the post-tighten-13 reference.

Attribution method: instrumented `sch_writer.py` with a `TIGHTEN14_LOG`
env-gated shim that wraps `_emit_wire_segment` and `_deterministic_uuid`
to log `(line, p1, p2, uuid, seed)` for every wire emission. UUID-match
the crossing wires (loaded from the emitted `.kicad_sch`) against the
log to recover the seed string. **Instrumentation is reverted; live only
on the worktree branch.**

Emit-site line numbers in instrumented sch_writer.py (`+6` shift from
the brief's line refs because the instrumentation prelude added 6 lines):

| Line | Seed pattern | Source category |
|------|--------------|-----------------|
| 890 | `wire/label/<net>/<ref>/<pad>` | label-stub (power-strategy fallback) |
| 1095 | `wire/pwr/<net>/<ref>/<pad>/<si>` | power-sym (straight 1-seg OR L-detour 3-seg) |
| 1144 | `wire/flag/<net>` | PWR_FLAG anchor |
| 1160 | `wire/<net>/<seg_i>` | 2-node wire (`strat == "wire"`) |
| 1205 | `wire/hlabel/<net>/<ref>/<pad>` | hier-label-stub |
| 1239 | `wire/glabel/<net>/<ref>/<pad>` | global-label-stub |
| 1301 | `wire/label/<net>/<ref>/<pad>` | label-stub (legacy fallback) |
| 1317 | `wire/drawn/<net>/...` | solver MST bulk-emit (post-loop) |

Total wires emitted (per log): 411. Distribution:
146 line=1095 (power-sym), 101 line=1317 (solver-MST),
97 line=1301 (legacy label), 65 line=1239 (glabel),
2 line=1160 (2-node wire). No emissions from 884/1199/1144 in this run.

Power-sym `wire/pwr/...` segments break down (counted by `(net, ref, pad)`
key, then segment count per key):
- 75 straight (1 segment per pin) — `clear_k > 0` branch (lines 955-962).
- 22 L-detour (3 segments per pin) — `clear_k == 0` branch (lines 963-1003).
- 1 collision-shift (5 segments — L-detour + lateral shift at lines 1051-1075).

**Every power-sym side of the 7 power-sym crossings comes from the
L-detour branch** (suffixes `/0`, `/1`, `/2` — the three segments of a
4-point Z-polyline).

## 2. Per-crossing attribution

All 10 enumerated. Coordinates are mm. `H` = horizontal segment, `V` =
vertical segment, `cat` = collapsed source category.

```
#1 [subsystem_0]
  H (176.53, 154.94) → (181.61, 154.94)
    seed=wire/glabel/+3V0/R25/1                                       cat=label-stub
  V (177.80, 152.40) → (177.80, 162.56)
    seed=wire/drawn/MCU_LPUART_TX/177.8000/152.4000/177.8000/162.5600/26  cat=solver-MST
  intersection=(177.80, 154.94)

#2 [subsystem_0]
  H (135.89, 118.11) → (143.51, 118.11)
    seed=wire/pwr/+5V/U5/3/0                                          cat=power-sym (L-detour leg 0)
  V (139.70, 91.44) → (139.70, 151.13)
    seed=wire/drawn/DISPLAY_DATA_CMD/139.7000/91.4400/139.7000/151.1300/5  cat=solver-MST
  intersection=(139.70, 118.11)

#3 [subsystem_0]
  H (142.24, 110.49) → (147.32, 110.49)
    seed=wire/label/BQ25622_I2C_SCL/R10/2                             cat=label-stub
  V (143.51, 118.11) → (143.51, 106.68)
    seed=wire/pwr/+5V/U5/3/1                                          cat=power-sym (L-detour leg 1)
  intersection=(143.51, 110.49)

#4 [subsystem_0]
  H (114.30, 110.49) → (147.32, 110.49)
    seed=wire/drawn/DISPLAY_PWR_EN/114.3000/110.4900/147.3200/110.4900/7  cat=solver-MST
  V (143.51, 118.11) → (143.51, 106.68)
    seed=wire/pwr/+5V/U5/3/1                                          cat=power-sym (L-detour leg 1)
  intersection=(143.51, 110.49)

#5 [subsystem_0]
  H (143.51, 106.68) → (135.89, 106.68)
    seed=wire/pwr/+5V/U5/3/2                                          cat=power-sym (L-detour leg 2)
  V (139.70, 91.44) → (139.70, 151.13)
    seed=wire/drawn/DISPLAY_DATA_CMD/139.7000/91.4400/139.7000/151.1300/5  cat=solver-MST
  intersection=(139.70, 106.68)

#6 [subsystem_0]
  H (171.45, 166.37) → (179.07, 166.37)
    seed=wire/pwr/GND/U5/12/0                                         cat=power-sym (L-detour leg 0)
  V (173.99, 171.45) → (173.99, 162.56)
    seed=wire/drawn/MCU_LPUART_RX/173.9900/171.4500/173.9900/162.5600/21  cat=solver-MST
  intersection=(173.99, 166.37)

#7 [subsystem_0]
  H (193.04, 172.72) → (81.28, 172.72)
    seed=wire/drawn/MCU_LPUART_TX/193.0400/172.7200/81.2800/172.7200/29  cat=solver-MST
  V (179.07, 166.37) → (179.07, 173.99)
    seed=wire/pwr/GND/U5/12/1                                         cat=power-sym (L-detour leg 1)
  intersection=(179.07, 172.72)

#8 [subsystem_0]
  H (271.78, 91.44) → (139.70, 91.44)
    seed=wire/drawn/DISPLAY_DATA_CMD/271.7800/91.4400/139.7000/91.4400/4  cat=solver-MST
  V (147.32, 30.48) → (147.32, 110.49)
    seed=wire/drawn/DISPLAY_PWR_EN/147.3200/30.4800/147.3200/110.4900/8  cat=solver-MST
  intersection=(147.32, 91.44)

#9 [subsystem_0]
  H (114.30, 110.49) → (147.32, 110.49)
    seed=wire/drawn/DISPLAY_PWR_EN/114.3000/110.4900/147.3200/110.4900/7  cat=solver-MST
  V (139.70, 91.44) → (139.70, 151.13)
    seed=wire/drawn/DISPLAY_DATA_CMD/139.7000/91.4400/139.7000/151.1300/5  cat=solver-MST
  intersection=(139.70, 110.49)

SR-10 [subsystem_1]
  H (157.48, 20.32) → (162.56, 20.32)
    seed=wire/glabel/+3V0/R9/1                                        cat=label-stub
  V (160.02, 17.78) → (160.02, 27.94)
    seed=wire/pwr/GND/C5/2/1                                          cat=power-sym (L-detour leg 1)
  intersection=(160.02, 20.32)
```

### Single-offender clusters

Two power-symbol L-detours dominate:

- **`wire/pwr/+5V/U5/3` L-detour** (pin (135.89, 118.11), detour_x=143.51,
  target=(135.89, 106.68)) is one side of crossings **#2, #3, #4, #5**
  (4 crossings from a single 4-point polyline).
- **`wire/pwr/GND/U5/12` L-detour** (pin (171.45, 166.37), detour_x=179.07,
  target=(171.45, 173.99)) is one side of crossings **#6, #7** (2 crossings).
- **`wire/pwr/GND/C5/2` L-detour** (subsystem_1 pin (160.02, 17.78))
  contributes one side of crossing **SR-10**.

One trace-solver edge dominates the other side:
- **`DISPLAY_DATA_CMD/.../151.1300/5`** (the J6.11 ↔ U1.27 Z-polyline that
  caused 7 of the 13 pre-tighten-12 crossings) is one side of #2, #5, #9.
  Same offender as the tighten-12 investigation; the U5/3 L-detour now
  crosses it twice (#2, #5), and it still has the solver-MST cross with
  DISPLAY_PWR_EN (#9).

### Order of emission

Power-sym L-detour for U5/3 emits at log indices 34/35/36 (early in the
per-net loop). The crossing solver MST segments emit at indices 177-202
(post-loop bulk-emit). **At decision time for the L-detour, solver_segments
is already fully computed (it's been in `solver_segments` since line 701);
the power-loop just doesn't consult it.**

## 3. Category counts

By (H-source, V-source) line pair:

```
  (1095, 1317): 3   H=power-sym       V=solver-MST
  (1317, 1095): 2   H=solver-MST      V=power-sym
  (1317, 1317): 2   H=solver-MST      V=solver-MST
  (1239, 1317): 1   H=global-label    V=solver-MST
  (1301, 1095): 1   H=label-legacy    V=power-sym
  (1239, 1095): 1   H=global-label    V=power-sym
```

Collapsed to brief's three categories (`label-stub`, `power-sym`, `solver-MST`),
order-insensitive (sorted pair):

| Pair | Count | % |
|------|------:|--:|
| (power-sym, solver-MST) | **5** | 50 |
| (label-stub, power-sym) | **2** | 20 |
| (solver-MST, solver-MST) | **2** | 20 |
| (label-stub, solver-MST) | **1** | 10 |
| (label-stub, label-stub) | **0** | 0 |

### Comparison to hypothesis

The post-tighten-13 memory hypothesized:

> All 10 are horizontal × vertical, vertical legs from power-symbol
> L-detours at sch_writer.py:962-971. ~9 of 10 are (label-stub,
> power-sym-L-detour); ~1 is (solver-drawn, label-stub).

**Verdict: REFUTED.**

- Horizontal × vertical: confirmed (the walker only counts perpendicular
  crossings, so by construction every one is H × V). ✓
- Vertical legs are power-sym L-detour: **partly true** — 3 of the 10
  V-legs are power-sym L-detour (#3, #4, SR-10), but **5 V-legs are
  solver-MST** (#1, #2, #5, #6, #8, #9 — though #8 has both V and H as
  solver-MST), and 2 are power-sym in the H position with solver-MST V.
- 9 of 10 (label-stub, power-sym): **WRONG** — only 2 of 10 (#3, SR-10).
- 1 of 10 (solver-drawn, label-stub): **WRONG** — actually 1 (#1) but with
  glabel not legacy label.

The hypothesis correctly identified that L-detour-emitted segments are
involved (7 of 10 crossings have a power-sym L-detour leg as one side),
but **misidentified the OTHER side**. The other side is overwhelmingly
the trace-solver MST output (5 of the 7 power-sym crossings),
not label-stubs.

## 4. Fix-path recommendation

**F4 — Make the power-symbol L-detour decision aware of `solver_segments`.**

Rationale: F4 closes the **dominant 5-of-10 (power-sym, solver-MST)
cluster**. The other paths each close a smaller share:

| Path | Closes | Why |
|------|-------:|------|
| **F4** (power-sym sees solver_segments) | **5** | Dominant cluster |
| F1 (register power-sym segs into emitted_label_stub_segments) | 2 | Only the (label-stub, power-sym) cluster benefits — the subsequent label-stub call would see power-sym wires in `existing_wires` and shift |
| F2 (tune `detour_x` geometry blind) | uncertain, ≤ 7 | "Tune one offset" is a guess unless we know the obstacles — equivalent to F4 with less information |
| F3 (reorder emission so power before solver) | 0 | Power already emits in the per-net loop (early); the solver_segments LIST is computed at line 701 BEFORE the per-net loop runs. Power-loop today already has access — it just doesn't use it. There's no useful re-order. |

F4 specifically:

1. Pass `solver_segments` into the power-sym pin loop (line 901 in
   instrumented = original line ~895 area).
2. Inside the `clear_k == 0` (L-detour) branch (lines 963-1003 in
   instrumented):
   - When choosing `detour_x`, iterate candidate offsets (e.g.
     `pin_x + PIN_STUB_LENGTH + k * PLACEMENT_GRID` for `k in 1..N`),
     and pick the first that doesn't perpendicular-cross any
     `solver_segment`. Use the same `_perpendicular_crosses` helper
     that `_label_clear_endpoint` already uses.
   - When choosing `target_y`, similarly iterate (already does so for
     pin/label collisions at lines 981-984; extend to also reject Y
     values where the V-leg would cross a perpendicular solver wire).
3. The 4-point polyline becomes:
   `[pin, (detour_x, pin_y), (detour_x, target_y), sym_pos]` — same
   shape, just chosen with awareness.

### Geometric reality check

Crossing #2 (the U5/3 +5V example): pin is at x=135.89, current detour_x
is 143.51. The crossing happens because DISPLAY_DATA_CMD V leg sits at
x=139.7 (interior to the H-leg from 135.89 to 143.51).

- To avoid crossing x=139.7, we'd need detour_x < 139.7 — but the
  comment at line 989-990 says detour_x must be > `pin_x + PIN_STUB_LENGTH`
  (= 140.97) to avoid same-x label-stub merging.
- **140.97 < x_obstacle (139.7) is geometrically impossible here.**
  F4 must therefore consider going the OTHER way: an L-detour through
  the body's opposite Y direction (above the body when it's GND, below
  when it's a rail) or accept a longer detour_x past the obstacle.
- Realistically F4 + tunable detour_x can close some but probably not
  all 5. Estimated leverage: **~3 of 5** closable; the rest need
  alternate L-detour topology (a 5-point routing or different
  target_y).

The 2 (solver-MST, solver-MST) crossings (#8, #9) are not addressed by
F4 — they're the tighten-10/-11 inter-net solver bug (DISPLAY_DATA_CMD
× DISPLAY_PWR_EN). The 1 (label-stub, solver-MST) crossing (#1) is the
tighten-12 geometric limitation (interior crossing the +X-extension
loop can't escape).

### Why not F1

F1 is appropriate ONLY if the (label-stub, power-sym) bucket dominates.
The hypothesis claimed it did (~9 of 10); the data says it doesn't
(2 of 10). Adopting F1 alone closes 2 crossings — the same residual
the (label-stub, solver-MST) case already has, and a smaller win than
F4. F1 would still be a useful **complement** to F4 (close the residual
2 cases not covered), but F4 is the headline.

### Why not F2

F2 ("tune `detour_x` offset blindly") is functionally a subset of F4
without the data needed to decide. The current `detour_x = pin_x +
PIN_STUB_LENGTH + PLACEMENT_GRID` already pushed past the label-stub
column (per the comment at 985-990); pushing further blind doesn't
help on solar_charger because the obstacle position depends on
DISPLAY_DATA_CMD's chosen corridor (x=139.7) which is decided by
the solver. A blind offset bump could move the H-leg further but
not predictably to a clear zone.

### Why not F3

F3 ("emit power-symbol L-detours BEFORE label stubs so labels can
shift") was the brief's framing for the hypothesized (label-stub,
power-sym) case. The data refutes that case as dominant. And on
checking emit order: power-sym wires emit at indices ~34-40 (early in
the per-net loop), label-stubs at indices ~98+, solver-MST at
indices ~177+ (post-loop). So **today's order is already
power → labels → solver-MST**. Power-sym wires ARE already in the
existing-stubs list at label-stub decision time… wait, they aren't —
the power-loop appends to `wires` but not to `emitted_label_stub_segments`.
That's the F1 fix. There's no useful re-ordering to do beyond
list-registration (= F1).

## 5. Default-off impact analysis

**F4 is byte-identical for `use_trace_solver=False`** by construction:

- When `use_trace_solver=False`, the per-sheet code path at sch_writer.py
  ~line 690 skips `_emit_wire_segments` entirely and `solver_segments`
  stays `[]`.
- F4's modification consumes `solver_segments` in the power-loop as a
  list of obstacles. An empty obstacle list ⇒ the candidate-`detour_x`
  loop accepts the first candidate (the existing
  `pin_x + PIN_STUB_LENGTH + PLACEMENT_GRID`), so the chosen geometry
  is unchanged.
- No new state crosses the gate boundary. UUIDs for `wire/pwr/...`
  segments stay the same when the geometry stays the same.

The voltage_divider default-off canary remains byte-identical because:
1. voltage_divider has no L-detour cases (all power pads face the
   conventional direction).
2. Even if it did, with `solver_segments=[]` the obstacle check is a
   no-op.

F1 (the recommended complement) is also default-off-safe — it adds
to a list (`emitted_label_stub_segments` or a new
`emitted_power_symbol_segments`) consumed by `_label_clear_endpoint`,
and `_label_clear_endpoint` already runs in both modes. The new
predicate triggers only when the obstacle list is non-empty AND the
default endpoint actually crosses a registered segment — both are
False on voltage_divider's solver-off path.

## 6. Investigation completeness

- [x] All 10 crossings identified with H/V coords + net names + seeds
- [x] All 20 segments (2 per crossing) attributed to a code path via
      UUID-to-seed match against an instrumented emit log
- [x] Category counts quoted with the (label-stub, power-sym) bucket
      = 2 (refuting hypothesis of ~9)
- [x] Hypothesis (power-sym-L-detour-dominant on label-stub side)
      refuted — actual dominant pair is (power-sym, solver-MST) = 5
- [x] One fix-path recommendation (F4) with data justification
- [x] Default-off impact analyzed (byte-identical when
      `use_trace_solver=False`)

## Surprises

1. **Hypothesis was directionally right about power-sym L-detour being a
   problem but wrong about what they're hitting.** The post-tighten-13
   memory said label-stubs are colliding with power-sym L-detours. The
   data shows it's almost always the trace-solver MST OUTPUT that's
   being crossed. The clue was hiding in plain sight: tighten-12's
   investigation already found that DISPLAY_DATA_CMD edge#0 was the
   dominant offender for 7 of 13 crossings; tighten-12 fixed it by
   making LABEL-STUBS dodge solver wires. But it didn't fix the
   power-sym branch, which has its own L-detour wires that ALSO
   cross DISPLAY_DATA_CMD's vertical. **`U5/3` L-detour crosses
   DISPLAY_DATA_CMD at 2 different Y values (#2 and #5).**

2. **A single L-detour produces 4 crossings.** `wire/pwr/+5V/U5/3`
   (three-segment 4-point polyline) intersects DISPLAY_DATA_CMD,
   DISPLAY_PWR_EN, and the BQ25622_I2C_SCL label-stub — at four
   distinct grid points. Fixing this one L-detour closes #2, #3, #4,
   and #5 (= 40% of all 10 crossings).

3. **2 of 10 are pure solver-MST × solver-MST** (#8, #9). These are
   the tighten-10 / tighten-11 inter-net wire-crossing bug — the soft
   `WIRE_CROSSING_PENALTY_MM` exists but doesn't fire because both
   sides exist only at bulk-emit-time, not decision-time. They're
   independent of F4 and not closable by any of the brief's F1-F4.

4. **DISPLAY_DATA_CMD is still the elephant.** Same edge as
   tighten-12's investigation: J6.11 → U1.27, the 60mm Z-polyline at
   x=139.7. Tighten-12 closed 3 of its 7 crossings (the label-stub
   ones) by adding wire-awareness to `_label_clear_endpoint`. The
   POWER-symbol L-detour side wasn't addressed and now contributes
   #2, #5 (2 of the new 10). Plus #9 (DISPLAY_DATA_CMD × DISPLAY_PWR_EN).
   A future slice could change DISPLAY_DATA_CMD's tie-broken
   corridor choice (11 indifferent variants) and likely close
   several at once.

5. **Hypothesis "(label-stub, label-stub) = 0" is correct** — but for
   the trivial reason that perpendicular crossings need one H and one V
   segment, and label-stubs are all H by default. The hypothesis used
   this fact as a sanity gate; it still holds. **No information loss.**

## Pointers

- Crossing list (machine-readable): `/tmp/tighten14_crossings.json`
- Instrumented emit log: `/tmp/tighten14_emit.log` (411 lines)
- Full attribution dump: `/tmp/tighten14_attribution_full.txt`
- Render outputs:
  - `renders/phase_4d_trace_tighten/tighten-14-investigate/` (uninstrumented,
    matches main)
  - `renders/phase_4d_trace_tighten/tighten-14-instr/` (with seed-capturing
    instrumentation; bytes identical to investigate output since the shim
    is side-effect-only)
- Scratch scripts (worktree-only):
  - `scripts/_investigate_tighten14_crossings.py` — perpendicular-crossing
    enumerator with UUID capture
  - `scripts/_investigate_tighten14_attribute.py` — UUID → emit-log →
    category attribution
- Instrumentation patch (sch_writer.py): worktree branch only —
  `WORKTREE` path override in `scripts/benchmark_solar_charger_tighten.py`
  + `TIGHTEN14_LOG` env-gated `_emit_wire_segment` / `_deterministic_uuid`
  wrappers in `kicad_mcp/kicad_mcp/authoring/sch_writer.py` (~lines 32-39,
  129-150). Production code on main is unchanged.
