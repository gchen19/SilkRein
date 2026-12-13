# Post-route silk ladder — shrink / reposition / omit under fab floors (SR-67, 2026-07-02)

**Branch:** `feat/silk-ladder` (off `pcb-pipeline-dev`). **Change:**
`kicad_mcp/authoring/silk_ladder.py` (`resolve_silk_overlaps`) + silk floors on
`board_spec.FabProfile` (`min_silk_text_height_mm` / `min_silk_stroke_mm` /
`min_silk_clearance_mm`) + opt-in `build_project(silk_ladder=True)` hook + gate
`scripts/validate_silk_ladder.py`. Builds directly on the place-time pass
`pcb_writer._resolve_ref_silk_offsets` (`88a2c297`,
`design/ref_silk_deoverlap_2026-06-28.md`).

## Why a second pass

The place-time nudge is a *model* of KiCad's stroke geometry applied at
emission. Two blind spots, both measured:

1. **Model under-estimate.** adp5052 / tps59124 kept one `silk_overlap` each —
   a designator pair the AABB model clears but KiCad's stroke polygons still
   graze. Chasing it with a bigger margin over-nudges every clean board
   (documented whack-a-mole).
2. **Final geometry.** The place-time pass sees only the spec's parts. It never
   sees what recipes stamp or what a routed board looks like (the archived
   post-route bq25622 carries an L1/C7 `silk_overlap` the place-time pass
   could not have known about).

## The ladder

`resolve_silk_overlaps(pcb_path, fab_profile=…)` runs **on the emitted
`.kicad_pcb`** and uses **`kicad-cli pcb drc` itself as the detection signal**
— the exact gate the board ships against, so there is no proxy to game and a
board KiCad already calls silk-clean is returned **byte-identical** (no-op
fast path; the `_resolve_pad_shorts` discipline).

Per flagged text (only silk `Reference` fields are movable), escalate:

1. **shrink** — font size steps down 0.1 mm/rung toward the profile's
   `min_silk_text_height_mm`, never below. Stroke thickness is never touched
   (the emitted 0.15 mm sits at the profile's `min_silk_stroke_mm` floor).
2. **reposition** — the place-time pass's radial-ring candidates
   (`_REF_CANDIDATE_OFFSETS`), but accepted against the FINAL obstacle set:
   every other visible silk text, all silk graphics (`fp_*`/`gr_*` on
   `*.SilkS`), **mask openings** (pad apertures — silk over an opening is
   clipped at fab; the place-time pass ignores pads entirely), and the
   Edge.Cuts bbox. First at full size, then at the floor size.
3. **omit** — `(hide yes)` on the field. Counted and reported
   (`report.omitted` + per-text `action == "omitted"`), never silent.

Loop: DRC → escalate each flagged text one rung (model-checked so obviously
hopeless rungs don't spend a DRC run) → rewrite (minimal span edits) → DRC.
`omit` is terminal and a hidden field can't be flagged, so the loop terminates
at `silk_overlap == 0` unless a violation involves no movable text at all
(graphic-vs-graphic — reported `unresolvable`). Escalation picks the
lexicographically-last movable party per violation (default-first greedy, the
place-time convention: the first party keeps its geometry). All iteration is
sorted — deterministic for a given input board.

The DRC-in-the-loop design is what closes blind spot #1: when the model says
"already clear" but KiCad disagrees, the ladder's re-check escalates anyway —
the model only *orders* candidates, KiCad *accepts* them.

## Fab-profile silk floors

`FabProfile` gains `min_silk_text_height_mm=0.8` / `min_silk_stroke_mm=0.15` /
`min_silk_clearance_mm=0.15` (surfaced in `list_fab_profiles`). 0.8 mm height /
0.15 mm stroke is the widely-accepted legible-silk floor (JLCPCB lists 0.15 mm
min character width; 1 mm height is their *recommendation*) — re-verify against
the capabilities page like the copper floors. The ladder's acceptance margin is
`max(0.4 calibrated model slack, min_silk_clearance_mm)`.

## Gate (scripts/validate_silk_ladder.py, 3 hash seeds)

tps59124 DRC counts are `PYTHONHASHSEED`-nondeterministic, so the gate re-execs
per seed {0,1,2}; plus two seed-independent cases: the archived **post-route**
bq25622 (`renders/router_comparison-2026-06-20/k1_boards/bq25622.fanout_FR.kicad_pcb`,
1 known overlap) and byte-identity on the clean golds.

```
board           seed   before  after  omitted  byte-id  actions
tps65263        0/1/2  0       0      0        yes      -
tps59124        0/1/2  0       0      0        yes      -
bq25622         0/1/2  0       0      0        yes      -
adp5052         0/1/2  1       0      0        n/a      R11:shrunk
ams1117         0/1/2  0       0      0        yes      -
lmr33630        0/1/2  0       0      0        yes      -
routed_bq25622  -      1       0      0        n/a      L1:moved

gate: PASS (after == 0 everywhere, clean boards byte-identical)
```

Notes on the table:

* The acceptance boards (tps65263 / tps59124 / bq25622) build silk-clean under
  seeds 0-2 — the place-time pass already handles them there — and the ladder's
  no-op fast path leaves them **byte-identical**. That is the golden-safety
  requirement observed on the real corpus, not just the synthetic fixtures.
* **adp5052 carries the known place-time "graze" residual on every seed** — and
  the ladder resolves it by **shrink** (R11 1.0 → 0.9 mm), exactly the
  placement-bound prediction: repositioning was already exhausted at place
  time; the graze needed a smaller box, not a new slot.
* The archived **post-route** bq25622 (Freerouting output) is the
  final-geometry case: its L1/C7 overlap repositions clear (L1 → a ring slot
  clear of the routed board's mask openings).
* Omission never triggered on the corpus — it is exercised (and its
  count-and-report contract asserted) by ``tests/test_silk_ladder.py``'s
  boxed-in stack.

## What this does NOT do

Silk legibility floor only. It moves/shrinks/hides silk TEXT — never parts,
never copper. The underlying edge over-stuffing that makes designators fight
for space is the placement frontier (kickoff item #1), unchanged. `Value`
fields live on `*.Fab` and are not silk; board-level `gr_text` is treated as an
immovable obstacle (we never emit any).
