# Greenfield constructive schematic — next-session kickoff (2026-06-19, rev. PM)

Read this first, then `CONCLUSIONS.md` tail (chronological log — the 2026-06-19 PM
entries on the pin_text decouple), `RECOMMENDATION.md` (architecture), and
`sch_constructive_kickoff_2026-06-17.md` (original kickoff). This is the
consolidated state + next items.

Sandbox: `experiments/greenfield_sch/` (disposable; never edits sch_gd product
code). Renders: `experiments/greenfield_sch/renders/<stamp>-<label>/` (gitignored).

## What this work is (unchanged thesis)
A constructive, composition-first schematic generator: emit each functional
sub-circuit from a parameterized MOTIF that is clean-by-construction, force-wired
to its pins, and gated on BOTH geometry AND electrical correctness — not
hill-climb a scorer. Full bq charger is electrically WHOLE + 0-lethal.

## ⭐ What changed this session — the measurement substrate is now FAITHFUL

The prior kickoff said "drive bq's `wire_over_pin_text x9` + `label_over_pin_text x3`
→ 0 by construction." **That was the wrong framing.** Root cause: all 12 of those
were ONE scorer artifact, not routable defects. `obstacle_pool_parser` padded the
pin_text bbox ~half a glyph PAST the electrical pin tip; a wire that MUST connect at
the tip + a net-label's connection pad always clip that overhang. No routing clears
it (the wire sits on the bbox centreline). The kickoff's premise — "PR SR-69 made the
keepout faithful, so scorer-clear == render-clear" — was FALSE: PR SR-69 fixed the
debug OVERLAY (viz-only); the SCORER's pin_text bbox was still unfaithful.

**FIXED + MERGED — PR SR-70 (`235424d` → main).** The bbox can't simply be trimmed:
it doubles as the PLACEMENT keepout (the overhang reserves the pin's wire-exit zone;
trimming it makes the refine rake wires into pin stubs + push parts off-page —
verified bq prod lethal/HARD `0,0→3,0`, regulator off-page). So the fix decouples at
the SCORING layer:
- `boundary_score.score_schematic(faithful_pin_text=True)` clamps each pin_text
  bbox's tip-side edge to the pin tip (−0.12 mm) BEFORE scoring, via
  `_trim_pin_text_overhang`/`_clamp_pin_text_to_tip`. Handles the wire graze AND the
  label connection-pad graze.
- MEASUREMENT-only: the placer/refine key off `score_pool` + DEFAULT-OFF
  `score_schematic`, so emission is BYTE-IDENTICAL (gate scaffold 222 + port_labels
  green prove placement untouched). ON in `corpus_render.diagnose` (this sandbox's
  harness) + the scorecard floors. `_HAND_GOLD` refreshed: lethal/HARD unchanged on
  all 15, SOFT → ~0 (the human refs were essentially clean all along; the soft floor
  was almost entirely this phantom).

NET: the harness (`harness.measure` → `diagnose`) now reports the TRUE defect set.
**"scorer-clear == render-clear" finally holds** — the precondition this whole phase
was waiting on. Don't re-attempt the rail-label `justify` lever; it was a red herring
(the residual was the connection-pad-vs-overhang, now gone).

## Current bq state (the bar to beat) — faithful scoring
`build_bq.py spread`: **lex (0, 0, 4, 7), ELEC ok=True, netlist==spec.** ⭐ The lone
HARD pierce (item #1) is KILLED — bq is now **(0,0) on lethal+hard** (2026-06-19 PM,
`placer._allocate_1d_away`; see CONCLUSIONS tail). The 9 phantom `wire_over_pin_text`
were already gone (PR SR-70). The remaining are REAL (eyeball-verified), all soft/cosmetic:
- ~~`hard:wire_through_own_power_body x1`~~ — DONE (decap fan now grows away from the
  edge centre toward the open package corner, so C3's GND glyph clears the SCL row).
- `soft:label_over_pin_text x2` — the LEFT-side REGN/SYS decap RAIL labels graze their
  own IC pin-name text (1.56 + 0.54 mm²; the kickoff's "STAT_DRV" framing was stale).
- `soft:annotation_over_annotation x1` — C1's `1uF` value vs the `charger` title (6.0 mm²).
- `soft:pin_text_over_pin_text x1` — the LED D1 K/A pin-name pile (symbol-intrinsic;
  the hand ref shares it — likely DEFER).
- 7 cosmetic.

## Firm principles (do not violate — see RECOMMENDATION + feedback memories)
1. Force-wire components to pins in conventional orientation; labels/relocation are a
   LAST RESORT.
2. A rail is only for ONE power net with MULTIPLE decaps; GND via per-cap glyphs.
3. ERC + netlist gate CO-EQUALLY with geometry.
4. Measure PER-KIND vs gold + ALWAYS open the PNG. The scorer is now faithful, but
   still eyeball — don't trust the lex tuple alone.

## NEXT ITEMS (priority)
1. ✅ **DONE — the dense-edge GND-glyph pierce** (`hard:wire_through_own_power_body`,
   the lone hard → the bq (0,0) capstone). NOT the prototyped glyph-flip-up (which only
   traded the pierce for a ref-text overlap). The structural cause was the decap fan
   RE-CENTRING on its group, which spilled the far cap C3's GND glyph DOWN out of the
   power-pin corner into the SCL signal row. Fixed in `placer._allocate_1d_away`: the
   fan now grows AWAY from the IC pin-block centre (toward the open corner), anchoring
   the decap nearest the centre. bq spread (0,1,4,6) → **(0,0,4,7)**, ELEC ok, zero soft
   regression. See CONCLUSIONS tail.
2. **The REGN/SYS rail labels on pin names** (`label_over_pin_text x2`). The LEFT-side
   decap rail labels (named rails REGN/SYS → `rail_marker` net-label at the cap's
   IC-side pin) graze the IC's own pin-name text (1.56 + 0.54 mm²). Push the named-rail
   label OUTBOARD of the cap (away from the IC pin field) or onto the cap's far pin, and
   gate on the real overlap. Minor; part of the broader rail-label legibility thread.
3. **The annotation/title overlap** (`annotation_over_annotation x1`). C1 (top VBUS
   decap) sits under the `charger` subsystem title; its value field intrudes into the
   title band. Either give the top decap title headroom (nudge the fan down a grid —
   watch it doesn't worsen #1) or the title needs a reserved band. Lowest stakes.
4. **Auto group→lane classification.** The spreader's outer-lane X is data-driven,
   but WHICH appendage groups go outboard is still explicit in `assemble_spread`.
   Decide it from pin density / collision.
5. **Generalize across the corpus.** (a) `dual_ldo_power_tree` needs an inter-LDO
   rail-handoff primitive (different topology — no dense edge; probed, separate).
   (b) Auto-pick the motif per net + auto-assign appendage regions. (c) Run on more
   hand-ref fixtures and measure per-kind vs gold (now faithful).
6. **four_sided synthetic** (16 pins + 6 appendages / 15 mm, adversarially tight):
   the gold spreads to corners; bounded follow-on, lower priority.
7. **Eventually:** wire the constructive pipeline in as sch_gd's intra-cluster
   placement replacement (keep sch_gd grouping + hierarchy + detectors-as-gates).

## How to run (from kicad_mcp/ with its venv)
```
cd ~/SilkRoute/kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_bq.py <label> spread
```
The harness's `diagnose` now passes `faithful_pin_text=True`, so the lex it prints is
the true defect set. Key files: `motifs.py` (clean-by-construction primitives),
`placer.py` (`motif_footprint` + `place_decoupling`/`place_perimeter`), `spreader.py`
(`signal_lane_x`), `harness.py` (`measure` geom-diag + `electrical` ERC/netlist),
`build_bq.py` (reproducible assembly).

## ⚠ Worktree / branch housekeeping
- The faithful-scoring product change is MERGED to `main` (PR SR-70). The greenfield
  sandbox runs on the MAIN worktree's venv/code, so it picks up the change once the
  main worktree's branch (`phase19-krt-closure-kickoff`) is rebased/merged onto main.
  Until then, the 4 product files may still be present uncommitted in the main
  worktree (== PR SR-70) — that is what lets the sandbox measure faithfully right now.
  If the harness ever reverts to showing the 9 phantom `wire_over_pin_text`, the main
  worktree lost the change — `git -C ~/SilkRoute pull` / rebase on main.
- Product touched by PR SR-70: `boundary_score.py` (the opt-in + trim helpers),
  `sch_gd/scorecard.py`, `sch_gd/verification/corpus_render.py`,
  `tests/test_sch_gd_scorecard.py` (`_HAND_GOLD`).
