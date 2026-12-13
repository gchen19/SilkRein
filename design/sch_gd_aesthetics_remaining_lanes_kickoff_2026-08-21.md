# sch_gd aesthetics — remaining lanes kickoff (2026-08-21)

Tracking issue **SR-1006**. This continues
`design/sch_gd_aesthetics_eval_kickoff_2026-08-17.md`, whose first three
lanes are MERGED. Remaining children, in recommended order: **SR-1032**
(legacy per-unit net bonding, priority:high) → **SR-1038** (sch_gd multi-unit
emission, new) → **SR-985 rung 1** (interior-pin at-creation labels) →
**SR-550** (shared power bus pose — independent, parallelizable).

⚠ **Anchored at `main@94ed862c`** (the SR-986 canary merge). Re-anchor before
quoting any number — and see the SR-1037 trap below before touching ANY floor
baseline.

## What landed (do not redo)

* **SR-984** (`460b6d20`, PR SR-1018) — the diagnose lens prices label↔label
  eclipses (`label_over_label`: HARD, LETHAL ≥60 % obscured), promotes
  full-glyph `label_over_pin_text` eclipses, and revokes the
  `structural_pin_label` demotion when the label also collides with text.
  All behind `detect_text_eclipse`; only `corpus_render.diagnose` opts in.
* **SR-985 rung 2** (`7538df54`, PR SR-1024) — the `label_eclipse_slides` combo
  lever: the EXP-4 slide guard's before/after ruler sees eclipses AND its own
  stub collateral (`detect_wire_body_lethal` / `detect_wire_over_pin_stub`),
  `avoid_bodies` keeps every candidate anchor off bodies, the SR-992 salvage
  cap lifts 12→40, and the trunk→label convert rescue opens under the lever
  (tps546c23's ADDR labels are convert-path, `owner=None`, created after
  EXP-4 — unreachable by the main slide pass by construction). Enrolled as a
  rescue-ladder rung keyed on `label_over_label`. Both carriers cleared;
  **`label_over_label` is floor-enrolled and ratchets at zero corpus-wide.**
* **SR-986** (`94ed862c`, PR SR-1033) — the demo-regen canaries:
  `tests/test_demo_regen_canary.py` + committed fixtures
  (`tests/fixtures/demo_regen/<demo>/{spec.json, spec_units.json, lib/}`) +
  `tests/goldens/demo_regen/baseline.json`. Default-marker, ~2.3 s — legacy
  builds are ~1 s; it is sch_gd SELECTION that is expensive. The recorded
  matrix at anchor: naive spec → `MultiUnitEmissionError` on BOTH engines
  for BOTH demos; per-unit SR-229 spec → legacy builds but bonds nets
  (ecc83 5/9 +2 merges, pic_programmer 30/34 +2), sch_gd refuses
  (multi-entry ref collapse).

## Lane 1 — SR-1032: legacy SR-229 per-unit emission bonds nets (priority:high)

The SUPPORTED multi-unit path emits `ok: True` with a wrong netlist on both
real demos — the exact silently-wrong class SR-968's gate was built to stop,
alive one door over. The canary ratchets it; this lane drives it to exact
(ecc83 9/9, pic 34/34, 0 extra).

* Repro in one command: `pytest tests/test_demo_regen_canary.py::test_per_unit_legacy_ratchet -q`
  — or re-run the canary's `_build` with a kept tmpdir and diff partitions.
* Diagnosis leads (unverified — measure, don't trust): the +2 "extra"
  partitions are FUSIONS, so model the emitted file with the measured
  kicad-cli fuse semantics (`net_fuse.predicted_fused_groups` — the SR-271
  terminal fuse gate's oracle) and ask WHICH pins fused and which producer
  drew the geometry. Legacy's per-unit machinery is
  `sch/multi_unit_instances.py` (`_expand_multi_unit_instances`,
  `_instance_pin_numbers`) + `legacy_emit.py:330`. Suspects: sibling-unit
  pins evaluated at phantom positions (the documented LIMITATIONS trap),
  or two units placed close enough that stubs/wires touch.
* The legacy emitter runs ZERO files in the canonical train (SR-709) — the
  train will not gate this fix; the SR-986 canary and the legacy group are
  the gates. `pytest -m ""` the canary + run the train `legacy` group.

## Lane 2 — SR-1038: sch_gd multi-unit emission (unlocks the rest)

sch_gd refuses every multi-unit-wiring spec form today. The ask (see the
issue for the acceptance contract): place each USED unit as its own placed
instance — distinct world position, shared ref, `(unit N)` at serialize.
Likely seam: expand ref-qualified per-unit pseudo-parts (`U1#u2` — the PCB
audit already prints this shape) at glue entry, place as independent bodies,
re-fuse the ref at serialize. Acceptance = the SR-986 canary's per-unit sch_gd
cells flip `refused_multi_unit` → `built` with partitions EXACT, and the
baseline re-records with a reviewed diff. This is selection-adjacent work:
budget for the full `test_selection_golden_slow` sweep under `-m ""` (~4 h;
the ONLY declared red is tps59124).

## Lane 3 — SR-985 rung 1: interior-pin at-creation label placement

When a pin's anchor sits inside the body bbox, place the label at the
OUTSIDE end of the stub / past the body bbox on the pin's axis (leader
segment if the stub itself is interior) — kill `structural_pin_label` at the
source instead of demoting or sliding after the fact.

* **Corpus surface at anchor** (flag-on diagnose sweep, 2026-08-18 — 106
  structural cosmetics across 25/33 floor fixtures; re-measure at tip):
  tps59124 ×15, tps65263 ×15, tps546c25 ×12, adp5052 ×10, tps546c23 ×6,
  lmr33630 ×5. The flagship (ecc83's valve) stays unreachable until SR-1038.
* Creation sites are BOTH needed: the per-pin site (`glue.py` ~2521,
  `owner=(r, pad)` stamped) and the trunk→label convert site (~3934,
  `owner=None`) — rung 2's measured lesson: the convert path is where
  tps546c23's stacks came from.
* Ship as a per-lever opt-in (registry/ladder), NOT default-on: the SR-217
  measurement stands, and rung 2's `avoid_bodies` slide is the fallback the
  lever composes with. Expect selection movers — goldens re-record from the
  gate (SR-930 pairing), full sweep before PR.

## Lane 4 — SR-550: shared power bus for many same-net pins (independent)

18 GND glyphs on the ANNA-B112 (52 pads, 18 GND) dominate its sheet:
`same_net_power_symbol_overlap` ×24 + a chained `dense_anchor_cluster` +
`wire_over_pin_text` ×108 from the feeding stubs (issue numbers are
LEGACY-engine and pre-date this arc — re-measure through sch_gd first; the
fixture may not even be in the floor corpus yet, so start by building one:
`toy_problems_for_schematic`). The pose: collapse same-net power pins on one
IC into a shared bus/rail stub. Pairs with SR-396 (multi-side IC posing) if
that lane wakes; distinct lever, distinct trigger (N same-net power pins on
one ref ≥ threshold).

## Traps (new ones this arc measured; the 08-17 list still applies)

* **SR-878 / PR SR-1037 (OPEN at anchor) is REFRAMING THE FLOOR** — the floor
  frame derives from `<fx>.combo.json` and the baseline goes counts-only,
  with a 33-fixture re-record. If it merges before your lane: the
  `legibility_floor_baseline.json` schema and the re-record flow in this
  arc's memory files are OBSOLETE — re-read the merged code before
  re-recording anything, and expect every floor entry to have moved.
* **A rebase conflict on a golden is never text-merged** — finish the rebase
  with a placeholder, then RE-RECORD from the gate on the rebased tree; the
  gate's byte-compare discharges the text-merge worry (rung 2 crossed four
  selector merges this way). Note during rebase `--theirs` = YOUR side.
* **The recorded combos now carry `label_eclipse_slides`** (tps546c23,
  tps546c25). Any OFF→ON probe of that lever must STRIP it from the
  recorded combo first (the SR-834 scaffold-test pattern) — the carrier tests
  in `test_label_eclipse_slides_985.py` show the shape.
* **An expired claim's "branch empty" verdict only covers the server** —
  `git worktree list` before re-implementing anything
  (`feedback_expired_claim_check_local_worktrees`; SR-984 was nearly redone).
* **The gh active account can be switched by another session** — a
  persistent "Could not resolve Repository" / 404 on the private repo means
  `gh api user` first, then `gh auth switch --user gchen19`. claim.py,
  watchers, and REST all fail confusingly until restored.
* **`_final_frame_legibility` filters to RESCUE_KINDS** — a new defect kind
  is invisible to the rescue ladder AND the floor until enrolled in the
  right set; `label_inside_body` is in NEITHER (deliberate). Check set
  membership before assuming a gate can see your kind.
* **A universal detector flip has collateral the local gates can't see** —
  rung 2's monkeypatch probe cleared the stack while minting 2 crossing
  LETHALs only diagnose caught. Probe with the real lever kwarg, diff the
  ship-frame diagnose, and give the accept gate the collateral detectors
  (SR-897's lesson, now twice-measured).

## Definition of done for the arc (updated)

The 08-17 DoD stands — ecc83 and pic_programmer regens ship netlist-exact,
lex (0,0,·,·), readable without a defect hunt — now with a concrete route:
SR-1032 + SR-1038 make both demos BUILD with exact partitions on both engines
(the SR-986 canary cells flip and re-record), rung 1 clears the interior-pin
label class the valve and the 40-pin socket exercise, and SR-550 clears the
glyph-forest class the ANNA-B112 exercises. The canary baseline at that
point reads `built` / partitions-exact / lex-ratcheted-at-readable in every
cell — and the nightly holds it there.
