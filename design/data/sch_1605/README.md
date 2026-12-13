# SR-1605: wire runs that leave their subsystem frame, or detour far past the route around the bodies

Base: `origin/main` @ `63128741`. All 101 routine fixtures were re-emitted at their recorded
combo and at `{}` through `golden.emit_fixed` (`scripts/emit_corpus.py`), then re-scored.
The 43 hand references were scored as checked in. Nothing was re-emitted by this change.

## What max38641's `{}` actually is

The issue reads it as "wires looping outside the frame". Measured on today's emit:

* **R2 is placed outside `subsystem_0`'s frame.** Both runs that reach it (EN from U1's bottom
  pin; the C1/U1 run) draw outside the frame for that reason. Neither leaves and re-enters.
* **The SW run laps C1.** It is drawn 63.5 mm where the shortest route around the bodies is
  33.0 mm (1.92x). The EN run is 85.1 mm against 54.6 mm (1.56x).

## The rules: `kicad_mcp/authoring/sch/wire_detour.py`

Both kinds are SOFT, and each fires at most once per wire component (the union-find every
global scorer pass uses).

* `wire_leaves_subsystem_frame`: a run with a terminal inside a frame draws a vertex more than
  0.5 mm outside every frame. A rail glyph's anchor that straddles the frame line is not
  counted. That case is a glyph-placement nit: 8 corpus picks and 2 hand references carry one,
  0.5–1.4 mm out. A run whose terminals sit in two different frames is skipped, because it
  belongs to `CROSS_CLUSTER_WIRE`.
* `wire_detour`: a two-terminal run whose drawn length is at least 1.5x **and** at least +20 mm
  over the shortest route between its terminals that goes **around every part body**. That
  route is found by BFS on a 1.27 mm grid. Measured against the plain Manhattan distance, the
  rule fired on 7 of 43 hand references, mostly op-amp feedback runs that have to go round the
  triangle. Measured against the maze, it fires on 2. Thresholds:
  `scripts/detour_stats.py` (per-run ratio/excess for every run in both sets).

**Reporter-only:**

* `score_schematic(detect_wire_detours=False)` is the default.
* The flag is ON in `EYEBALL_SCORE_KWARGS` and in the default `corpus_render.diagnose` call.
* `diagnose(..., ink_overlaps=False)` turns it OFF. That is the frame every emission-deciding
  call pins: refine, labels, occupancy, divider, registry frames, rescue, and ship-guard via
  `selection_lens_kwargs`. `test_diagnose_pinned_frame_turns_it_off` asserts this.
* The kinds are not in `LEGIBILITY_KINDS` or `RESCUE_KINDS`.

(In `census.csv`, the "pinned_frame_identical" column calls `score_schematic` with the flag on
and ink off. It reads 172/202 because this flag is gated in `diagnose`, not on ink. The column
is meaningful for SR-1626's flag, not for this one.)

## Census (SR-1546 method): `census.csv`, `hits.json`, `scripts/census.py`

| set | carriers | findings | eyeball totals before → after |
|---|---|---|---|
| 101 shipped picks | 10 sheets | 9 leave-frame, 4 detour | (6,49,222,540) → (6,49,235,540) |
| 101 `{}` arms | 20 sheets | 16 leave-frame, 13 detour | |
| 43 hand references | **2 sheets** | **0 leave-frame, 3 detour** | (79,302,387,598) → (79,302,390,598) |

* The 3 hand-reference detours are tps546c25 (1.85x, +91 mm) and tps59124 × 2 (1.93x/1.89x,
  about +62 mm). The tps59124 VFB/TRIP runs lap the TPS59124 pin column, a real long
  run on a dense datasheet sheet. These are the rule's known cost.
* I eyeballed these corpus pick findings: opamp_sallen_key, the feedback run looping below the
  frame (real); flasher_astable, Q2's base run out the right edge (real); instrumentation_amp,
  feedback runs 1.6 mm outside the left edge (real but marginal); opamp_buffer, feedback lap
  3.6x (real); tps61088, R5/C6 lap (real); bias_string, `VCC` on the frame line (now excluded).
* The production lens is unchanged by construction (flag OFF).

## Effect on the SR-1548 audit rows (lex-only; not re-judged)

`verdicts.py` re-scored both arms of every pick-vs-`{}` row in the eyeball lens and compared
them with the recorded two-judge consensus. The eyeball verdict flips on 4 rows:

| fixture | eyeball verdict | judges |
|---|---|---|
| lt8640s | `{}` → pick | pick: **now agrees** |
| i2c_bidir_ports | `{}` → pick | `{}`: now disagrees |
| diff_pair_mirror | `{}` → pick | contested |
| compensation_network | tie → pick | contested |

max38641 does not flip. On today's emit the eyeball lens already ranks the pick better: `{}`
carries a HARD and now reads (0,1,5,4) against the pick's (0,0,2,9). The production-lens
blind spot the issue names, (0,0,1,5) vs (0,0,2,9), stays by design, because the production
lens is the frame SR-1817 keeps out of the defect reporter.

## Baselines re-recorded (eyeball only; production unchanged)

* `demo_regen/baseline.json`: ecc83 [0,0,6,5] → [0,0,7,5] and pic_programmer [3,4,21,40] →
  [3,4,22,40]. Each move is one `wire_detour` (1.57x/+30.5 mm and 1.62x/+35.6 mm). Each cell
  carries a `note_1605`.
* `hand_reference_scores.json`: eyeball SOFT on tps546c25 49 → 50 and tps59124 75 → 77, with
  `note_1605`. Production and `kinds` are byte-identical.
