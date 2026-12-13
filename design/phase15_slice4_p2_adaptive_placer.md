# Phase 15 Slice 4 P2 — self-tuning adaptive clearance for the global placer

**Status: P2 DONE (opt-in).** Branch `phase-15-placement-routability`. Makes the
slice-3 force-directed global placer *scale*: it now routes the 47-part mcu subset
instead of collapsing on it.

## The slice-3 failure

The global placer's repulsion band `fd_clearance_mm` is a fixed constant. It
spreads small boards fine, but on the 47-part mcu subset the accumulated spring
pull overwhelms it: `gap_min` collapses to 0.36, 4 courtyard overlaps the
legalizer can't separate, **routed dirty 118**. A *flat larger* band is not the
answer — it over-spreads small boards (in-process: crossbar hpwl +160 %, buck
+12 %, dense +23 %), throwing away slice-3's small-board wins.

## The fix: escalate clearance to the board, judged by the legalizer

Rather than a fitted scale law (gain ∝ part-count / connectivity — fragile, one
large data point), the band is **self-tuning**: re-relax at a growing clearance
and accept the first band whose *post-legalize* layout has **0 courtyard
overlaps** — the authoritative legality signal `score_board` reports. Small
boards already clear at the default band ⇒ returned **unescalated** (byte-
identical to slice-3); a crowded large board, whose springs defeat the default
band and the legalizer, escalates until its courtyards have room. Two subtleties
that matter:

- **The criterion is post-legalize *and* post-grid-snap.** The 0.5 mm snap can
  nudge a tight pair back into overlap, so the trial mirrors the caller's finish
  (legalize → snap) before counting — else escalation stops a band too early.
- **The criterion is bare-courtyard overlaps, not the inflated-courtyard band.**
  The inflated (routing-channel) courtyard over-counts and over-escalates small
  boards; the bare AABB overlap is what the scorer (and the fab) call a
  violation.

## In-process bar (no routing) — PASSED

| board | fixed band (slice-3) | adaptive | escalated? |
|---|---|---|:--|
| buck (8) | hpwl 43.3, gap 1.92, 0 ovl | **identical** | no (clear 1.0) |
| dense (13) | hpwl 77.0, gap 1.77, 0 ovl | **identical** | no (clear 1.0) |
| crossbar (13) | hpwl 39.3, gap 1.44, 0 ovl | **identical** | no (clear 1.0) |
| bus (10) | hpwl 81.6, gap 1.76, 0 ovl | **identical** | no (clear 1.0) |
| **mcu (47)** | hpwl 505.7, **gap 0.36, 4 ovl** | hpwl 676.3, **gap 1.41, 0 ovl** | yes (clear 1→2.5) |

Every small board is returned byte-identical to slice-3 (wins preserved); only
the over-compacted mcu escalates, and it reaches a legal layout.

## Oracle acceptance (route ×3 median) — mcu subset

| mcu config | dirty | via | len | hpwl | gap_min | clear |
|---|---:|---:|---:|---:|---:|---:|
| cascade | 0 | 100 | 2112 | 1396.7 | 2.98 | — |
| **global adaptive** | **1** | 85 | **1283** (−39 %) | 676.3 | 1.41 | 2.5 |
| global adaptive + routability-refine | **108** | 30 | 710 | 517.5 | 1.41 | 2.5 |

**The adaptive global placer takes the 47-part board from slice-3's dirty 118 →
dirty 1, at −39 % wirelength** (1283 vs the cascade's 2112) — and the small boards
are byte-identical to slice-3, so their validated clean+shorter routes are
untouched. (slice-3 fixed-band global+routref on this board routed **dirty 118**.)

⚠ **Do NOT pair the routability refine with the global placer on a large board.**
`global_adaptive + routability-refine` compacts the spread seed (hpwl 676→517, len
1283→710) and **routes dirty 108** — the *same* structural channel-erosion as P1,
but here the comfort gate can't help: the adaptive seed is *crowded*
(`escape_deficit(2)>0` at gap 1.41), so the gate doesn't fire and the demoted
wirelength term compacts freely. `gap_min` stays 1.41 (the floor holds) yet
routing collapses — confirming again that the erosion is invisible to pad
proxies. **The win is the adaptive *placement* alone (`global_place=True,
fd_adaptive=True`, no refine).** (The slice-3 P2 *diagnostic* on a slightly looser
seed (clear 3 / repel 1, gap 1.66) saw only 1→2; the tighter adaptive seed makes
the refine's compaction lethal — more evidence the refine is unsafe on large
boards regardless of seed comfort.)

## What shipped

- `board_placer.py`: `BoardPlacerConfig.fd_adaptive` (default **False** ⇒
  byte-identical slice-3 global place), `fd_clearance_step_mm = 0.5`,
  `fd_adaptive_tries = 8`. `_global_place_adaptive` runs the escalation;
  `_count_courtyard_overlaps` is the scorer-matching legality count. The
  `force_directed_layout` relaxation is unchanged (only its docstring notes the
  escalation moved to `place_board`).
- `tests/test_board_force_directed.py`: +3 — default-off byte-identical, adaptive
  is legal+deterministic+reports its schedule, and is unescalated (==fixed band)
  on a board that already clears.
- Scratch: `_p2_diag.py` (the fixed-band diagnostic), `_p2_adaptive_oracle.py`.

## Next

- Thread `global_place` / `fd_adaptive` through `build_pcb` / `build_project` /
  the MCP `place_board` tool so the global placer is reachable from the public
  API (currently `place_board`-config only).
- **Revisit slice-3's "intended pairing"** `global_place + refine_objective=
  "routability"`: on the large adaptive board it routes **dirty 108** (the refine
  compacts the crowded spread seed and erodes channels; the P1 comfort gate is
  inactive because the seed isn't comfortable). The refine's structural erosion
  (P1) bites whenever it makes large compaction moves, comfortable seed or not —
  so the gap-floor + comfort gate don't make it safe at scale. Either gate the
  refine off on large global seeds too, cap its compaction (a hpwl-no-improve or
  move-count budget), or drop the global+refine pairing and ship the adaptive
  *placement* alone. Until then, the recommended large-board config is
  `global_place=True, fd_adaptive=True` with **no** refine.
