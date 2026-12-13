# RALPH LOOP — Item V: generalize + regression-validate the dogbone fanout

Every iteration, FIRST read (your memory + rules):
1. `…/krt_kickoffs_2026-06-15/loops/_SHARED.md`
2. `…/krt_kickoffs_2026-06-15/05_generalize_validate_dogbone.md` (your spec — authority)
3. `loops/LEDGER.md` row **V**, and recent `git log` on silkroute.

Then shared setup (§1) and continue V's plan. Prove `qfp_dogbone_fanout.py`
generalizes beyond kit and that the merged passes (#1 `repair_self_loops.py`, #4
dogbone) cause **zero regression** across the corpus + the SilkRoute testbed:
1. Dry-run `detect_fine_pitch_components` on every `kicad_files/*.kicad_pcb`;
   confirm it picks sane parts (no 0805 arrays). Tighten thresholds if it over-detects.
2. Fanout+route each fine-pitch board with vs. without dogbone: require
   `routed_single` **≥ baseline** and DRC-clean both ways (dogbone must help-or-noop,
   never make a board worse).
3. Idempotence/clean-board: `repair_self_loops.py` + dogbone emit leave a clean /
   no-fine-pitch board **byte-identical** (re-run = "nothing to repair").
4. solar_charger regression: run `tests/test_solar_charger_regression.py` in the
   SilkRoute repo (dogbone is opt-in; this mainly guards repair_self_loops + the
   merged parser changes).
5. Stress-test a handful of `stress-test-router` downloads; **file findings, do not
   auto-open issues** without approval.

Heed the SLOW BOX (_SHARED §2): full routes are >180 s — use generous timeouts.

**DONE** (spec §DONE): every fine-pitch corpus board → dogbone `routed_single` ≥
baseline AND DRC-clean AND conn/orphans not worse; no board corrupted (parse-clean
round-trip); solar_charger regression green; `pytest tests/ -q` green; a
`tests/test_dogbone_fanout.py` case added for ≥1 non-kit fine-pitch fixture.
**STOP:** if the detector mis-fires, tighten thresholds + re-run; if a board needs
genuinely different escape geometry, record it + scope a follow-up rather than
over-generalize. → finish flow (_SHARED §5), ledger+doc, promise.

When DONE or honest STOP is recorded per _SHARED §5/§6:
<promise>V LOOP COMPLETE</promise>
