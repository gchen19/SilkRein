#!/usr/bin/env python3
"""Emit ``--deselect <nodeid>`` args for the fast CI gate (ci.yml).

The plain ``pytest`` fast suite cannot be fully green on ``main`` from repo
contents alone. This script scopes the *fast gate* down to the subset that can
be green, printing the deselection flags on one line for the workflow to splice
into the pytest invocation. The full suite still runs unscoped in nightly.yml.

Two groups are excluded — both tracked as pre-existing debt, NOT introduced by
the CI setup:

1. **Uncommitted corpus baselines (dynamic).** 21 of the 38 sch_gd corpus
   fixtures have no committed ``<fx>.canon.sch`` golden / ``<fx>.combo.json``
   baseline on ``main`` (they live in the dev's gate-train worktrees; regenerate
   with ``SCH_GD_UPDATE_GOLDENS=1``). The three golden/floor tests below error
   with "missing canon golden" / FileNotFoundError for exactly those fixtures.
   Computed dynamically from what's committed, so the exclusion set shrinks
   automatically as goldens land.

2. **Fixed pre-existing reds (static).** sch_gd corpus tests that were red on
   ``main`` before this PR (they also fail on the pre-rebase run), an
   undeployable optional dep, and one test the vendor-symbol provisioning
   invalidates. Remove entries here as the underlying issues are fixed.

Run from the ``kicad_mcp/`` dir with the venv python so imports + the
goldens glob resolve.

``--verify`` (SR-1116) proves every entry still BINDS: a ``--deselect`` naming a
node id that no longer collects is a silent no-op, so a rename or a changed
parametrization id un-mutes a test with no signal at all. ~2 s, collection only.
It is an always-run step on ci.yml / pr.yml and a hard precondition of the gate
train, and ``tests/test_ci_deselect_ledger.py`` asserts the same thing.

⚠ **The "nightly still sees it" premise does not currently hold for ``@slow``
tests** (2026-07-25 audit, SR-382). This ledger is safe to grow only because the
nightly lanes run unscoped and keep every deselected test visible. That is true
of ``nightly.yml`` (default markers) — it ran clean on ``silkroute-local`` on
07-25 and its 58 reds are reconciled against this file below. It is **not**
currently true of ``nightly-heavy.yml``, which carries the whole ``slow`` tier
(the L6 legibility floor + ratchet, the selection goldens, the registry
combo-lock). That lane has not produced test output since 2026-07-20: 07-21..24
cancelled on timeout, 07-25 hard-exited on the wrong-runner guard (it landed on
``wsl-runner``), and it has not been green in 19 days. So every ``@slow`` entry
below — notably the seven registry combo-lock fixtures — is currently asserted
against a run that predates two weeks of merges. Re-verify before trusting one.

Lane scope since SR-940 (2026-09-28): ``nightly-heavy.yml`` carries the ``slow``
tier MINUS ``sch_gd_heavy`` — the 19 heavy-fixture rows listed in
``kicad_mcp/tests/_sch_gd_heavy.py``, which run once a week in
``weekly-heavy.yml``. An ``@slow`` entry below on one of those ids is therefore
re-checked weekly, not nightly.

The lane itself is fixed in this same change (SR-307: the Linux box now carries a
custom ``fr-capable`` label and ``nightly-heavy.yml`` targets it directly, so a
night can no longer be lost to landing on ``wsl-runner``). But **fixing the lane
is not the same as having the signal**: nothing is re-verified until a heavy run
completes end to end. Treat the ``@slow`` entries as unverified until then, and
expect that first completed run to be noisy — the 07-20 run found 77 reds, of
which the ledger declares 7.

2026-07-25 audit reconciliation, measured against nightly run 30154424959
(unscoped, ``silkroute-local``, 58 failed / 7382 passed) rather than assumed:

* 49 of the 63 emitted node ids are still genuinely red — left in place.
* 13 are ``@slow`` (registry combo-lock) and nightly cannot see them — see the
  warning above.
* 1 was stale (``test_pad_short_guard[tps59124]``) and is removed.
* 1 was fixable, not env-bound (``test_pcb_3d_models``, SR-514) — fixed and removed.
* 5 were WRONGLY un-deselected on 07-24 (``test_openems_loss::test_analytic_alpha_*``,
  "provisioned on the CI box now"). That check was run in the dev venv; the
  runner's venv has no openEMS bindings and they have been red every night
  since. Root cause was not provisioning at all — a closed-form helper imported
  ``openEMS.physical_constants.C0`` for one constant (SR-511). Fixed at the source
  rather than re-deselected, so they now pass with or without bindings.
* 2 were undeclared reds with no issue (SR-512, SR-513) — declared below.

Lesson for the next person appending here: **verify in the runner's venv, not
your own.** Two venvs exist on the CI box and only one has the optional deps.

SR-440/SR-382 conflict-resolution pass (2026-07-24): this branch and ``main``
pruned this ledger independently, so the merge reconciled every disputed
entry by re-running it against CURRENT ``main`` product code (the branch's
own measurements were taken on a base that ``main`` has since advanced past —
SR-401 fb_divider pose, the four_sided_chip golden ratchet, boundary_score
changes). Fifteen entries proved GREEN (or dead) on today's HEAD and were
un-deselected; ``bjt_current_mirror`` and the seven registry combo-lock
fixtures below stay red and stay deselected. Verdicts are recorded inline.
"""
from __future__ import annotations

import difflib
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# --- group 1: corpus tests parametrized per-fixture, keyed on the golden set ---
GOLDEN_GAP_TESTS = [
    "tests/test_golden_harness.py::test_emit_golden_fast",
    "tests/test_sch_gd_corpus_lethal_floor.py::test_corpus_lethal_hard_floor",
    "tests/test_sch_gd_power_symbol_overlap_floor.py::test_corpus_cross_net_power_symbol_floor",
    # Same missing-baseline dependency: reads <fx>.combo.json (FileNotFoundError
    # on the uncommitted-baseline fixtures). Regenerated with SCH_GD_UPDATE_GOLDENS
    # alongside the canon goldens, so it belongs in the golden-gap set, not STATIC.
    "tests/test_sch_gd_registry.py::test_registry_selects_recorded_combo",
]

# --- group 2: fixed pre-existing reds (see module docstring) ------------------
STATIC_DESELECT = [
    # (SR-832 declared 2026-08-19 — the Layer-1 order-independence gate lands
    #  RED BY DESIGN, per the issue's own plan ("land red, go green as they
    #  land"). solve_layout is proven node-order-sensitive: 50 distinct
    #  layouts from the full 720-permutation census of the evidence shape
    #  (1 IC + 4 clustered decaps + 1 R), worst positional delta 34.8 mm —
    #  the same class the issue measured (541/720, 26.9 mm; the count varies
    #  with seed geometry, the property failure is the point). Production is
    #  deterministic only because canonicalize_spec_order pins the order the
    #  solver receives (test_sch_gd_input_order gates that); the FUNCTION's
    #  contract is what this gate asserts.
    #
    #  EXIT CONDITION RE-MEASURED 2026-08-23 (SR-828). The original note said
    #  "un-deselect as SR-827/SR-828/SR-829 land". The SR-828 half of that is now
    #  measured and it is NOT a drop-in:
    #    * SR-828 alone DOES clear this census. Making _project_nonoverlap's
    #      Gauss-Seidel sweep iterate sorted(pos) instead of dict insertion
    #      order takes the 720-permutation census from 50 distinct layouts /
    #      34.8 mm to 1 / 0.000 mm, with no help from SR-827 or SR-829.
    #    * But it re-bases the CORPUS. 40 of the 100 emit goldens move, and
    #      the L6 legibility floor rises on 6 of 33 fixtures including a NEW
    #      LETHAL on tps65263 (0,3,3) -> (1,2,3) wire_over_pin_stub.
    #      gen_legib_baseline.py REFUSES the re-record, correctly.
    #    * Every order-independent variant measured lands a lethal SOMEWHERE:
    #      sorted-by-ref GS -> tps65263; geometric (x,y) sweep GS ->
    #      tps546c23 (0,0,0) -> (1,3,0); sorted-ref Jacobi -> tps61088
    #      (0,0,1) -> (1,1,1). The variant that avoided a lethal (geometric
    #      (y,x) sweep) blew tps59124 from 1 hard to 12.
    #    * CONTROL that explains why: simply REVERSING the existing sweep
    #      order — no fix at all, just a different arbitrary order, which
    #      main's own contract permits — moves the floor on 4 of 6 spot
    #      fixtures (tps59124 1 hard -> 6). The committed floor baseline is
    #      therefore not a robust property of the corpus; it is substantially
    #      an artifact of the one arbitrary iteration order main happens to
    #      produce. That is SR-832's thesis, now measured on the floor.
    #  So SR-828 cannot land as a standalone one-liner: it needs a paired
    #  floor re-baseline lane that adjudicates the lethal-tier rises with
    #  renders (the SR-878 bar), not a silent re-record. See
    #  design/sch_gd_828_order_independence_measurement_2026-08-23.md.
    #  The edge-order half of the gate and the negative control are GREEN
    #  and not deselected.)
    #  (SR-2161 2026-10-20: entry REMOVED — now a strict
    #   `xfail(raises=AssertionError)` on the test itself. The unscoped nightly
    #   `regression` lane runs this ledger's rows regardless, so a deselect kept
    #   the nightly red for as long as SR-828 is open; the strict xfail still runs
    #   it in every lane and XPASS-fails the day SR-828 clears the census. This
    #   block stays as the measurement history.)
    # (SR-1594 declared 2026-09-14 — four lever strict-improvement rows. They are
    #  NOT one failure mode, and a bulk re-record would bury the two that
    #  matter, so each is declared with its own reason. Measured on main
    #  @fdd44777; two identical runs gave byte-identical lex tuples, so these
    #  are deterministic, not flake.
    #
    #  These rows score through `corpus_render.diagnose()`, which has EVERY
    #  detector ON, so a newly-added detector moves them the day it lands even
    #  when production does not consult it yet. Three ruler commits landed in
    #  the week before this: SR-1534/SR-1535/SR-1536 (e5261fa2), SR-1547 (5aa8800a,
    #  which made `power_glyph_on_label` LETHAL), SR-1559, SR-1560.
    #
    #  lt8640 / tps56a37 -> SR-1629, a REAL lever defect the new ruler exposed.
    #    The fb_divider lever ADDS `power_glyph_on_label` LETHALs the OFF arm
    #    does not have (lt8640 +1 with OFF carrying no lethal at all; tps56a37
    #    +2 while removing 2 `wire_through_body`, so the lethal COUNT is 3 in
    #    both arms and the tuple hides it). Deliberately NOT re-recorded: the
    #    recorded rows are what make that visible.
    #  tps546c23 -> genuinely stale. Its single `power_glyph_on_label` LETHAL is
    #    present in BOTH arms (pre-existing, not the lever), and the lever still
    #    improves hard 4->3. Re-record once the scorer arc settles; SR-1548/SR-1552/
    #    SR-1571 are still open and would stale it again this week.
    #  tps61088 -> the lever no longer improves it at all: no lethals either
    #    side, hard unchanged at 1, soft 3->4 and cosmetic 13->15 with the lever
    #    ON. If the new pricing is right this row belongs on the DECLINE side,
    #    not re-recorded on the accept side. Needs that decision, not a number.
    #
    #  EXIT: SR-1629 fixed for the first two; a decision for tps61088; a re-record
    #  for tps546c23 once the scorer stops moving. `tps7h4012`, the third row in
    #  the same LEVER_ACCEPTS table, still PASSES — this is not a blanket shift,
    #  and it is the control that says so.)
    #  PER-PARAMETER, deliberately: deselecting the whole parametrization would
    #  also hide tps7h4012 (fb_divider) and the passing bootstrap_cap fixtures,
    #  and tps7h4012 is the control this entry leans on.
    #
    #  (SR-2037 2026-10-13: fb_divider[lt8640] REMOVED — it passes on main
    #   @05020523, twice, matching its recorded row ((0,2),(0,0)) again. Flipped
    #   by SR-2001 (0bd4b317, "move the glyph"): at 0bd4b317~1 ON=(1,0,3,14), the
    #   SR-1629 `power_glyph_on_label` LETHAL; at 0bd4b317 ON lethal is 0.
    #   tps56a37 is still red on main (OFF=(3,3,4,20) ON=(3,6,7,19)), so it stays.)
    #
    #  (SR-2161 2026-10-20: the three rows above — fb_divider[tps56a37],
    #   bootstrap_cap[tps546c23], bootstrap_cap[tps61088] — REMOVED, now
    #   per-parameter strict `xfail(raises=AssertionError)` marks in their own
    #   files, for the same reason as the SR-828 entry: the unscoped nightly
    #   `orphan-rows` lane runs them anyway. Re-measured on main @c745f532,
    #   (lethal, HARD) OFF -> ON: fb_divider[tps56a37] (3,3)->(3,6);
    #   bootstrap_cap[tps546c23] (1,1)->(1,3) — the lever now ADDS HARD, so this
    #   is no longer the "genuinely stale" row described above;
    #   bootstrap_cap[tps61088] (0,1)->(0,1). The exits are unchanged and stay
    #   with SR-1594 / SR-1629.)
    # (SR-1594 extended 2026-10-03 — two more rows in the same family, found red
    #  and UNDECLARED by the 10-03 triage. Measured on main @e548242b, kind
    #  breakdowns from a one-off probe running the tests' own build paths.
    #
    #  bootstrap_cap[tps56a37] -> stale exact tuple, the lever is BETTER than
    #    recorded. Recorded ((3,2),(2,4)); measured OFF (3,2,4,21) vs ON
    #    (2,3,1,14). The lever still strictly improves (it clears the one
    #    `inter_net_wire_crossing` LETHAL); ON HARD is 3, not 4 (1
    #    `body_over_foreign_pin` + 2 `label_inside_body`; OFF's `body_overlap`
    #    is gone). The `on < off` half of the test PASSES — only the pinned
    #    tuple fails. NOT SR-1629: neither arm carries a `power_glyph_on_label`.
    #    EXIT: re-record (2,3) with the tps546c23 row above once the scorer
    #    arc settles.
    #  label_eclipse_slides[tps546c23] -> the fixture is no longer a carrier.
    #    Measured OFF (1,1,11,28) vs ON (1,1,8,27): no label_over_label, no
    #    revoked demotion, no minted LETHAL, netlist kept — those asserts pass.
    #    The red is "HARD strictly drops" (1 < 1): the OFF arm no longer has
    #    a HARD label_over_label to clear, and its only HARD,
    #    `label_on_connector_strip`, is in BOTH arms. The single LETHAL is the
    #    same pre-existing `power_glyph_on_label` as the bootstrap_cap
    #    tps546c23 row, also in both arms. The lever still lowers soft 11->8.
    #    EXIT: a decision on whether the row needs a carrier that still
    #    carries, or a weaker "no regression" assert for this fixture.
    #    tps546c25, the sibling parameter, is not deselected.)
    #
    #  (SR-2161 2026-10-20: both rows above REMOVED, now strict
    #   `xfail(raises=AssertionError)` marks in their own files. Re-measured on
    #   main @c745f532: bootstrap_cap[tps56a37] (3,3)->(2,5), still a LETHAL
    #   clear; label_eclipse_slides[tps546c23] HARD 2->2, soft 10->7. Its
    #   sibling label_eclipse_slides[tps546c25] was ALSO red and undeclared —
    #   lex [0,5,15,30] -> [0,5,14,13], HARD 5->5 — hidden because the orphan
    #   lane timed out before reaching it (SR-2158); strict-xfailed with the rest.)
    #
    #  (SR-1594 2026-11-08: ALL SIX strict xfails REMOVED — re-adjudicated on
    #   main @1b000aae, per kind, in each file's own lens. Moved to the DECLINE
    #   side: bootstrap_cap[tps61088] (0,11)->(0,15), bootstrap_cap[tps56a37]
    #   (0,5)->(1,8) (mints an `unnamed_wire_over_power_glyph` LETHAL),
    #   fb_divider[tps56a37] (0,5)->(0,8). Re-recorded on the accept side:
    #   bootstrap_cap[tps546c23] (1,19)->(1,17). label_eclipse_slides:
    #   tps546c25 is still a carrier and its strict HARD drop is now asserted
    #   in the rescue rung's own ink-off lens (3->2); tps546c23 is no longer a
    #   carrier and asserts exactly that plus no regression. The ledgers' lens
    #   is not the selector's frame — SR-2519.)

    #   (lmr33630 registry combo lock declared 2026-08-06, SR-925 — RESOLVED
    #    2026-08-13, entry removed below; the block stays as the mechanism's
    #    history. At declaration time the SR-770/SR-905
    #    netlist floor REFUSED the recorded pick, which is the floor working,
    #    not a regression. Production selects {connection_aware_orient}; the
    #    committed golden is {connection_aware_orient, pin_anchor}. `Lever.accept`
    #    gained a MEASURED netlist floor in SR-905 (rescue_levers has checked
    #    _netlist_preserved since SR-102; the registry fold never did, so it scored
    #    DELETED WIRES as cleared defects) — so the floor measured that adopting
    #    pin_anchor here changes the netlist partition, i.e. the committed combo
    #    golden encodes a netlist-BREAKING pick. Same class as tlv70033, whose
    #    production pick reached a better lex in BOTH lenses while shipping R1.1
    #    disconnected, with ERC silent throughout (a one-pin labelled net is not
    #    an ERC error). Attributed by controlled bisect: PASS at 8df650ba, FAIL at
    #    29fe2a9b, still FAIL at 56fbca00 after SR-919 was reverted — so it is SR-898
    #    or SR-905, and SR-905 is the one that changes selection.
    #    ⚠ lmr33630 is SR-710 criterion 2's fixture and SR-911/SR-921 are landing
    #    criterion-2 fixes on it — COORDINATE before regenerating. Resolve on the
    #    PARTITION measurement, never on the lex.)

    #   (opamp_differentiator RE-DESELECTED 2026-08-06 — SR-919 REVERTED. The SR-897
    #    rescue rung was correct about opamp_differentiator and wrong about its
    #    blast radius, which was never censused before merge. MEASURED by the
    #    first GATE_TRAIN_NO_DESELECT=1 run since the epic began
    #    (main@29fe2a9b, registry group 8 failed / 100 passed, 3 h 44 m): the
    #    annotation_over_annotation rung fires on OTHER opamp carriers and
    #    changes their production pick, e.g.
    #      opamp_buffer: production {port_labels, connection_aware_orient}
    #                    vs recorded {port_labels}
    #    Controlled at 8df650ba (the commit BEFORE SR-919): opamp_buffer,
    #    opamp_sallen_key and transimpedance_amp all PASS there and fail after,
    #    so SR-919 caused exactly those three; signal_chain_3block fails in both
    #    arms and is pre-existing. Trading one declared entry for three
    #    UNDECLARED reds is a net loss, and regenerating the three goldens to
    #    make the change look clean is the blessing-drift anti-pattern this epic
    #    exists to remove (SR-742: a regenerated combo golden makes canon.sch
    #    self-consistent and can hide the defect). Re-landing SR-897 requires the
    #    accept/decline census over all annotation_over_annotation carriers
    #    FIRST — the lane found 27 in 85 fixtures before it was interrupted.)

    # Inherited from the SR-179 greenfield merge: the slice-6 cascade->registry
    # selector migration changed the recorded pick on three fixtures WITHOUT a
    # reviewed golden regen, and the live emit differs from the committed (cascade-
    # era, reviewed) canon.sch. Two are neutral/better (diff_pair cosmetic 4->2,
    # i2c 8->7) and one REGRESSES (indicator cosmetic 4->6), so we keep the
    # reviewed cascade-era goldens rather than bless the drift here; the registry
    # combo-lock is the only gate that fires on it (test_selection_golden_slow is
    # slow-excluded from the main group). Fix in a dedicated selector-fidelity pass
    # (regen with render+measure, or restore the cascade pick). regulator is NOT
    # here: its live pick serialises byte-identical, so its combo-golden was
    # regenerated instead (output-neutral). diff_pair_mirror got its selector-
    # fidelity pass with the #111b coupled_mirror fix (goldens regenned with
    # render+measure, live pick == recorded {coupled_mirror}) and is un-deselected.
    #   (2026-07-20: five more SR-306 drift carriers added below. They fail the
    #    combo-lock identically on clean origin/main — verified by running
    #    main's own test file on them — so they are pre-existing, undeclared
    #    reds, NOT introduced by the SR-280 memo-bypass this branch adds (the
    #    bypass makes the lock observe production; these fixtures' PRODUCTION
    #    pick simply differs from their committed golden, which is the SR-306
    #    drift itself). They surface here only because they are @slow — the
    #    heavy/full train runs them, the fast group does not. Same dedicated
    #    selector-fidelity pass (regen with render+measure, or restore the
    #    cascade pick) clears all of them; do NOT bless the drift blind.)
    #   (indicator_not_anchored un-deselected 2026-07-24 — re-run on current
    #    main HEAD (combo-lock) PASSES; the other seven still fail and stay.
    #    SR-440/SR-382 conflict-resolution re-verification.)
    #   (same_net_doubled_wire un-deselected 2026-07-31 — measured green in all
    #    three frames (pre-rescue pick == post-rescue production == recorded
    #    golden). It was one of SR-742's three stale ledger entries. tps56a37, the
    #    second, is NOT un-deselected: see the SR-755 block below. The third,
    #    tps65263, is still being measured.)
    #   (SR-742 ADJUDICATED 2026-08-05 — all 20 registry combo-lock entries were
    #    re-measured in THREE frames per fixture (pre-rescue registry pick /
    #    `golden.select_combo` = the size-gate-aware POST-rescue production combo
    #    the lock now reads / committed `<fx>.combo.json`) plus a FOURTH: the SHIP
    #    frame, `diagnose(serialize(**golden.SERIALIZE_KW))` — the bytes
    #    `<fx>.canon.sch` actually holds. 18 of the 20 are now clear; the two that
    #    stay are named below, both on what the RENDER (not the lex) showed.
    #      · regulator_with_fb_and_indicator — GREEN, all three frames agree.
    #      · i2c_bidir_ports — the recorded `{port_labels, pullup_column}` sheet
    #        ships a LETHAL power_glyph_on_body + a HARD label_over_annotation;
    #        production's `{pin_anchor, port_labels, power_avoid_wires}` clears
    #        both (ship lex (1,1,0,7) -> (0,0,2,11)). Reviewed regen.
    #      · opamp_integrator / opamp_inverting / opamp_summing — the recorded
    #        `connection_aware_orient` is a FOSSIL: `_orient_trigger` fires only on
    #        overlay_short > 0 and measures 0 on every opamp fixture, so the combo
    #        is UNREACHABLE by today's selector. Emit is byte-identical under both
    #        combos (canon.sch unchanged by the regen) — a pure combo-golden fix.
    #    opamp_differentiator carries the same fossil but is NOT output-neutral:
    #    dropping the unreachable orient costs 1 soft annotation_over_annotation +
    #    1 graze (ship (0,0,0,6) -> (0,0,1,7); render 742-opamp_differentiator/
    #    shows Rf's value text clipped by its own body). Blessing that would record
    #    a strictly worse sheet, and the better one cannot be selected without
    #    broadening the orient trigger corpus-wide — a product change, not a regen.
    #   (signal_chain_3block, ltm4644, tps59124 declared 2026-08-06, SR-927 — three
    #    PRE-EXISTING registry combo-lock reds that no ledger entry covered. Found
    #    by the first GATE_TRAIN_NO_DESELECT=1 run since epic SR-815 began
    #    (main@29fe2a9b, registry 8 failed / 100 passed, 3 h 44 m) and re-confirmed
    #    on main@d23ec92c after SR-919 was reverted (3 failed in 53 m 54 s). NOT from
    #    this epic's lanes: signal_chain_3block and ltm4644 both fail at 8df650ba
    #    too, i.e. they predate these merges. ltm4644 is already SR-863 — this is the
    #    SECOND train to catch it. tps59124 is touched by SR-911/SR-921 (SR-710
    #    criterion 2) and by SR-594/SR-916's seed tie-break, so attribute against those
    #    before calling it independent drift. signal_chain_3block is also one of
    #    the 7 fixtures whose emit golden moves under SR-692's faithful_pin_text fix
    #    — check the interaction before regenerating either.
    #    ⚠ Resolve on the PARTITION/RENDER evidence, not the lex: tlv70033 (SR-770)
    #    is the standing proof that a lex win in BOTH lenses can be bought by
    #    deleting connectivity, with ERC silent throughout.)
    #   (lmr33630 UN-DECLARED 2026-08-13, SR-925 CLOSED — the red no longer
    #    reproduces. Re-measured cold on main@2fb35a89: select_combo returns the
    #    committed {connection_aware_orient, pin_anchor} and the lock PASSES
    #    (104 s incl. floor tests; independently 1 m 35 s in the SR-941 re-sweep
    #    at the same head). Fixed in passing by ae713983 (SR-734/PR SR-922, the mcr lever's
    #    final-frame decline judgment in registry.py — the only selection-path
    #    change between the e614bad8 measurement of the pruned pick and this
    #    one). Decided on the PARTITION measurement as SR-925 prescribes: the
    #    shipped emit at the adopted pick is netlist-GREEN ({} diff), so the
    #    SR-905 floor no longer refuses pin_anchor on the SR-922 decision frame.
    #    Neither golden file moves — the recorder rewrites combo.json
    #    byte-identically. NB while measuring this, an UNDECLARED floor red
    #    surfaced on the same fixture -> SR-961.)
    #   (opamp_differentiator UN-DESELECTED 2026-08-16, SR-897 FIXED — all THREE
    #    gates green (registry 5.4 s, selection 6.9 s, emit 1.2 s) and NO golden
    #    moved: the rescue ladder now reaches connection_aware_orient through a
    #    kind-matched rung, and the post-rescue combo is byte-equal to the
    #    RECORDED {connection_aware_orient, port_labels}. Ship-frame diag lex
    #    (0,0,1,7) -> (0,0,0,6), the annotation_over_annotation cleared and Rf's
    #    Value text un-clipped from its own body.
    #    ⚠ This is SR-919 RE-LANDED, and only after the census it never had. SR-919
    #    cost four undeclared reds because `rescue_levers` calls the shared
    #    `_override_holds` with DEFAULTS — lethal + HARD guarded, SOFT and
    #    COSMETIC free — which is incoherent for a rung whose TARGET is a soft
    #    kind: lt8640 went (0,1,0,9) -> (0,1,3,22), +3 soft +13 cosmetic, and was
    #    ACCEPTED because the acceptance tier tuple is filtered to RESCUE_KINDS
    #    and could not see the collateral. `_RESCUE_GUARD_POLICY` now makes this
    #    ONE rung hold soft+cosmetic; every other rung keeps its contract
    #    byte-for-byte (a universal final-frame lens was measured harmful in
    #    SR-217). lt8640 declines back to main's pick under the guard.
    #    ⚠ The rung fires on fixtures carrying NO annotation_over_annotation in
    #    their SHIPPED frame — it triggers on the INCUMBENT's rescue frame — so a
    #    ship-frame carrier census does NOT bound its blast radius. The instrument
    #    that does is the unscoped registry group: 8 failed / 100 passed
    #    (2 h 58 m), = 3 declared + 4 movers + regulator_with_fb_and_indicator,
    #    which reproduces on CLEAN main and is therefore not this rung's (-> SR-1004,
    #    a pre-existing undeclared red).
    #    The 4 movers are all strict improvements, re-recorded through the
    #    SELECTION path with renders under
    #    kicad_mcp/renders/schematic/2026-08-16/897-orient-rung/:
    #      opamp_buffer        (0,0,1,4) -> (0,0,0,4)  the "buffer" caption stops
    #                          printing through Cvp's 100nF
    #      opamp_sallen_key    (0,0,1,6) -> (0,0,0,6)
    #      transimpedance_amp  (0,0,1,9) -> (0,0,0,7)
    #      instrumentation_amp (0,0,3,17) -> (0,0,3,15))
    #   (ltm4644 UN-DECLARED 2026-08-18, SR-863 FIXED by a measured combo-golden
    #    re-record: `emit_fixed` under the recorded {connection_aware_orient}
    #    and the production {} is BYTE-IDENTICAL (sha add8532be4eb04a5 both
    #    arms; ship-frame diag lex (0,0,17,18) and per-kind counts equal, so
    #    netlist equal by construction). The recorded orient was a FOSSIL on
    #    this fixture — inert on its final frame, the same class as the opamp
    #    fossils above — so the golden now records the {} production ships.
    #    NOT regenned blind: the SR-863 body's SR-838 caution was answered by the
    #    byte-compare, the strongest evidence available. Re-recorded through
    #    the SELECTION path (`check_selection_golden`); canon.sch unmoved.)
    #   (signal_chain_3block UN-DECLARED 2026-08-18, SR-923 FIXED by a reviewed
    #    combo+canon re-record. The lost decap_anchor changes the BYTES here
    #    (unlike ltm4644/SR-1004), so it was adjudicated on all three signals
    #    before blessing: (1) ship-frame diag lex (0,0,0,5) AND per-kind
    #    counts identical in both arms; (2) kicad-cli netlist partitions of
    #    both arms EQUAL to the spec partition (4 groups) — no tlv70033-class
    #    connectivity loss; (3) renders eyeballed side by side, equivalent
    #    quality (renders/schematic/2026-08-18/923-decap-anchor-drift/ in the
    #    main checkout). Re-recorded through the SELECTION path; the new
    #    canon verified byte-equal to canonicalize(emit_fixed(production)).)
    # (tps59124 UN-DECLARED 2026-08-23, SR-920 — ALL THREE of its gates come off
    #  in one adjudicated re-record. The prescribed adjudication ran on
    #  main@eff14068: the LIVE pick {derake_body_ride, port_labels} beats the
    #  recorded {orient, coupled_mirror, pin_anchor, port_labels} on every
    #  signal — diag lex (0,2,8,51) -> (0,0,7,56) (BOTH SR-920 HARDs gone:
    #  the wire_through_body stub rake and the label_over_annotation),
    #  ship-frame lex (0,1,45,52) -> (0,0,46,54), in-process netlist GREEN in
    #  both arms, renders eyeballed side by side
    #  (renders/schematic/2026-08-19/878-tps59124-shipped-frame/ = recorded arm,
    #  renders/schematic/2026-08-22/920-tps59124-live-pick/ = live arm, local).
    #  Re-recorded through the SELECTION path
    #  (SCH_GD_UPDATE_GOLDENS=1 check_selection_golden), never by hand; the
    #  legibility-floor baseline ratcheted DOWN at the new derived frame in the
    #  same PR, and the KNOWN_LETHAL_CARRIERS entry is deleted — which is
    #  SR-920's definition of done.)
    # SR-755 (2026-08-01): the combo lock used to compare the PRE-rescue registry
    # pick against a golden `golden.select_combo` writes from the POST-rescue
    # production combo. Every fixture below was classified by measuring all THREE
    # values — pre-rescue pick, `golden.select_combo`, committed `<fx>.combo.json`
    # — on all 99 corpus fixtures at `a91cbba2`. 18 are red under the old frame,
    # matching the unscoped full train's registry count exactly.
    #
    # CLEARED by the frame fix (5) — never drift, the gate was reading a frame no
    # user receives; none were ledgered, so nothing to remove here:
    #   wheatstone_bridge_rail, tps7h4012, bq25622, mcu_decoupling_congestion,
    #   tps61088.   (tps7h4012 vindicates SR-599: its rescue ladder still supplies
    #   fb_divider — the gate just never looked at the frame that has it.)
    #   [SR-3133, 2026-12-01: true when written, not since SR-2845 / PR SR-2940. The
    #   pick moved to {connection_aware_orient, pin_anchor}; on it the ladder
    #   declines the fb_divider rung at the SR-2574 own-body-caption guard and the
    #   fixture ships one divider_as_floaters (the accepted floor rise).
    #   tests/test_rescue_fb_divider.py asserts that decline now. The SR-1594 note
    #   above ("tps7h4012 ... still PASSES") is about the lever ledger in
    #   test_sch_gd_fb_divider.py, whose tps7h4012 row is still an ACCEPT.]
    #
    # REVEALED by the frame fix (7, below): their recorded combo predates the
    # rescue's inclusion in the recorder (SR-630). Stale goldens, not new breakage —
    # and the staleness is load-bearing, because `<fx>.canon.sch` is ONE file read
    # by both `check_emit_golden` (fixed frame, main group) and
    # `check_selection_golden` (production). Measured on bus_with_third_consumer,
    # debug_header_cortex10 and indicator_not_anchored: `emit_fixed(recorded) ==
    # canon` but `emit_auto != canon` — the FAST emit gate that actually gates emit
    # work is green against a sheet nobody receives. Clearing each is a reviewed
    # regen of BOTH the combo golden and canon.sch, with renders + measurements
    # (SR-755) — never a blanket regeneration.
    #   pre-rescue pick -> what the rescue composes on top:
    #     bus_with_third_consumer  + label_outward_justify
    #     debug_header_cortex10    + power_glyph_avoid_pierce
    #     indicator_not_anchored   + power_glyph_avoid_pierce
    #     mcu_reset_supervisor     + label_outward_justify
    #     timer_555_pwm            + label_outward_justify
    #     tps546c23                + derake_body_ride
    #     tps56a37                 + fb_divider
    #
    # SR-742 DONE 2026-08-05 — the reviewed regen this block asked for, all seven:
    #   bus_with_third_consumer  GREEN already (the recorded combo carries the
    #                            rescue's label_outward_justify) — stale entry.
    #   indicator_not_anchored   GREEN already — stale entry (same shape).
    #   debug_header_cortex10    ship lex (0,0,0,4) -> (0,0,0,3): the pierce lever
    #                            clears 2 same_net_power_symbol_overlap. Regen.
    #   mcu_reset_supervisor     (0,0,2,3) -> (0,0,1,1); the render shows U1's NRST
    #                            label un-piled off its own pin text. Regen.
    #   timer_555_pwm            (0,0,8,9) -> (0,0,5,8); the NE555's DISCH/THRES/
    #                            TRIG labels stop overprinting the pin names. Regen.
    #   tps56a37                 (0,1,5,20) -> (0,1,4,21): fb_divider resolves the
    #                            soft/divider_as_floaters — R1/R2 become a wired
    #                            divider column at FB instead of two strays. Regen.
    #                            (SR-599 again, on the frame that has it.)
    #   tps546c23                TIE (0,0,6,34) both ways, defect kinds identical —
    #                            derake_body_ride only lifts U1's BOOT label off the
    #                            body ride, so BOOT reads on both U1 and C5 (render
    #                            742-tps546c23/). Regen. ⚠ COST: its
    #                            `golden.select_combo` took 3602 s cold (the SR-801
    #                            N^3 selection cost, box at load ~66) against 2-70 s
    #                            for every other fixture here; budget an hour per
    #                            measurement, and re-record from an explicit
    #                            already-measured combo rather than paying a second
    #                            sweep.
    # The block's own diagnosis was right and is now confirmed on all seven: the
    # FAST emit gate was green on every one of them (`emit_fixed(recorded) == canon`)
    # while `emit_auto != canon` — a green gate measuring a sheet nobody ships.
    #
    # SR-1148 (2026-08-28) — `bus_with_third_consumer` regressed OUT of that "GREEN
    # already" verdict, and the cause is an IMPROVEMENT, not breakage. Bisected to
    # `2ac65b12` (SR-622, flag_rot_faithful=True): the pre-rescue build's faithful
    # wire-on-pin count went 2 -> 0, while the `+label_outward_justify` rebuild
    # still carries its own 2. `_override_holds` compares the two with `<=`, so a
    # rung that used to tie (2 <= 2, accepted) now visibly regresses the incumbent
    # (2 > 0, declined) — the rescue correctly stops composing, and the fixture
    # ships wire-on-pin-clean at the price of 4 `label_over_pin_text`. Combo +
    # canon.sch re-recorded together (never one alone), renders in
    # `renders/schematic/2026-08-28/1148-bus-third-consumer-combo-relock/`. The 4
    # residual labels are SR-1274. `mcu_reset_supervisor` and `timer_555_pwm` — the
    # two siblings that share the `+label_outward_justify` shape — were re-measured
    # and stay GREEN, so this is one fixture, not the family.
    #
    # SR-742 GENUINE selection drift (7) — red in BOTH frames, so the frame fix does
    # not touch them. These were SR-742's undeclared set; each now carries a named
    # cause and a verdict adjudicated on `registry._diag_lex_final` (the FINAL
    # shipped emit under the full diagnose lens, not the production serial lex,
    # which is blind to diagnose-only kinds). Declared here so the train's registry
    # group reports green-means-green; the fix/regen work stays on SR-742 and SR-770.
    #   crystal_damping_r    gained decap_anchor   `9e934859` (SR-431, PR SR-672)
    #                        REGRESSION: final lex (0,0,0,2) -> (0,0,0,4)
    #   compensation_network lost   decap_anchor   `9e934859`, same commit
    #                        reviewed WIN: (0,0,1,3) -> (0,0,1,1) — regen candidate
    #   mosfet_gate_drive    lost   pin_anchor     `9e934859`, same commit
    #                        REGRESSION: (0,0,2,7) -> (0,0,2,8)
    #     (SR-431 re-recorded crystal_damping_r's EMIT golden and said so in its
    #      commit body; it touched no COMBO golden, so the selection change on all
    #      three went unrecorded. One commit, three fixtures.)
    #   debug_header_bdm26   gained connection_aware_orient  `a6c68afd` (SR-280 fold
    #                        of INTER_NET_POWER_SYMBOL_OVERLAP into
    #                        OVERLAY_SHORT_KINDS) — verified against its parent
    #                        `535c9956` with the fixture spec restored into the
    #                        tree. reviewed WIN: final lex TIE (3,0,3,6) both ways.
    #   tlv70033             swapped connector_ic_compact -> comb_planner
    #                        `079fe41d` (SR-443). REGRESSION -> SR-770: glue.py
    #                        auto-enables power_glyph_refine +
    #                        power_glyph_avoid_pierce only `if connector_ic_owned:`
    #                        so the pair went with the swap. (0,0,0,3) -> (0,1,1,1);
    #                        same pick + the pair is (0,0,1,0).
    #   adp5052              gained joint_power_annotation   not yet bisected
    #   tps25810             not in SR-742's table — an additional undeclared red on
    #                        current main; not yet bisected.
    #
    # SR-742 RE-ADJUDICATED 2026-08-05 — six of the seven are cleared, and the block
    # above got FIVE of its seven verdicts wrong because `_diag_lex_final` is not
    # the frame the golden records. It serializes with `paper="A4"` only; the SHIP
    # frame (`golden.SERIALIZE_KW`) adds `relocate_crossing_stubs` +
    # `center_on_page`, which CLEAR defects the diag lens still counts. Measured
    # (ship lex, recorded -> production; renders under
    # kicad_mcp/renders/schematic/2026-08-05/742-<fx>/):
    #   adp5052              GREEN. 34 parts, over the SR-708 `_AUTO_LEVER_MAX_PARTS`
    #                        ceiling, so production ships one unselected `_run_once`
    #                        and the recorded `{}` IS the pick — SR-826/PR SR-842's
    #                        size-gate mirror in `select_combo` cleared it. Its
    #                        emit is poor ((0,2,11,36), 2 HARD) but that is the
    #                        over-ceiling no-selection path, not combo drift.
    #   compensation_network WIN (0,0,0,3) -> (0,0,0,1). Reviewed regen.
    #   crystal_damping_r    (0,0,1,1) -> (0,0,1,3): COSMETIC-only (lethal/HARD/
    #                        soft all held); the render also pulls a stray GND glyph
    #                        back inside the sheet box. Blessed as a regen.
    #   debug_header_bdm26   the old "TIE (3,0,3,6) both ways" is WRONG: production
    #                        now composes power_glyph_destack + avoid_pierce via the
    #                        rescue and clears all THREE
    #                        lethal/inter_net_power_symbol_overlap — (3,0,3,6) ->
    #                        (0,0,3,6). The committed golden was shipping a
    #                        3-LETHAL sheet and the fast emit tier was GREEN on it.
    #   mosfet_gate_drive    TIE (0,0,0,7) both ways in the ship frame; the claimed
    #                        "(0,0,2,7) -> (0,0,2,8) REGRESSION" is the diag lens
    #                        only. Reviewed regen.
    #   tps25810             GREEN — cleared by SR-755's frame fix (its recorded combo
    #                        already carries the rescue's label_outward_justify +
    #                        power_glyph_avoid_pierce). Never needed a bisect.
    # (tlv70033 un-deselected 2026-08-06 — SR-770 DONE, and the render's read was
    #  right while BOTH lexes were wrong. "comb_planner strands R1 with no drawn
    #  wire" is not a legibility complaint: the emit is netlist-BROKEN. Measured
    #  on the AUTHORITATIVE oracle (kicad-cli sch export netlist), not just the
    #  in-process harness — the comb_planner emit has 5 nets to the spec's 4,
    #  with R1.1 (the 100k EN pull-up) alone in its own net, while the recorded
    #  connector_ic_compact emit is partition-equal. ⚠ ERC is SILENT on it (a
    #  one-pin labelled net is no ERC error), so ERC was never the gate here.
    #  ROOT CAUSE was NOT the glue.py `if connector_ic_owned:` coupling this
    #  block's predecessor blamed — restoring power_glyph_refine +
    #  power_glyph_avoid_pierce at the comb_planner pick takes the ship lex to
    #  (0,0,0,0) and leaves R1 just as disconnected. The selector simply had NO
    #  correctness floor: `rescue_levers` has checked `_netlist_preserved` on its
    #  candidates since SR-102, but `Lever.accept` never did, so every scorer read
    #  the deleted wires as cleared defects ((0,0,0,3) -> (0,0,0,1)) and the fold
    #  took the split. registry.Lever.accept now rejects any candidate with a
    #  MEASURED partition change (unmeasurable => not rejected, three-valued, so
    #  a harness error can't silently re-pick a fixture). Pick is back to the
    #  recorded {connector_ic_compact, port_labels}; no golden moved. Corpus:
    #  instrumented all 100 routine fixtures on main first — tlv70033 was the
    #  ONLY fixture with a partition-breaking accept, so no other pick changes.
    #  tests/test_registry_netlist_floor.py; renders under
    #  renders/schematic/2026-08-06/770-tlv70033-netlist-floor/.)
    # (test_sch_gd_invariants[regulator_with_fb_and_indicator] un-deselected
    #  2026-07-24 — the pack_snap off_page invariant PASSES on current main HEAD
    #  (serialize's relocate+center now lands the decap row on-page at the live
    #  regulator pick). SR-440/SR-382 conflict-resolution re-verification.)
    # (test_comb::test_comb_planner_radial_four_sided un-deselected 2026-07-15 — the
    #  QFN16 resize made a ±x tooth's VDD arrow stack on its GND triangle, an
    #  inter_net_power_symbol_overlap LETHAL comb._emit_comb_teeth now clears by
    #  staggering the second co-planned glyph outboard. four_sided golden byte-identical;
    #  test_comb 9/9; scorecard[four_sided] still green. Windows + Linux verified.)
    # (the 9 lane-arbiter "over-fire" entries un-deselected 2026-08-03 — SR-819 DONE,
    #  and it was neither of the two causes the issue proposed. The trigger never
    #  broadened: its only change since the census (_dedup_ladder_dividers,
    #  b30c1482, SR-175) NARROWED it. The census was written 2026-06-12 (1eeb193d)
    #  when the corpus held exactly two multi-group single-edge ICs; all nine
    #  fixtures were added 2026-06-16..06-27, AFTER it, and every one is a
    #  multi-rail regulator with an FB divider plus cap banks — the detector's
    #  contract verbatim. Measured on main@2b723947: 11 routine fixtures fire the
    #  trigger, 11 get a non-empty arbitrate_lanes, and the lever is ADOPTED on
    #  TWO (regulator_with_fb_and_indicator + lt8640, read off the committed
    #  combo goldens). lt8640 — which this entry called an over-fire — carries
    #  "lane_arbiter": true in a golden whose registry combo lock is GREEN, so
    #  the lever legitimately won there and was blessed.
    #
    #  The load-bearing correction: byte-identity was never a property of trigger
    #  strictness. lane_arbiter is OPT-IN and the registry adopts it only on a
    #  strict (lethal, HARD, family, soft) drop (_lane_improves, rank 10). Seven
    #  of the nine carry a GREEN test_registry_selects_recorded_combo, so their
    #  arbiter-free recorded combo IS production's pick — the improvement gate
    #  declined it unaided. The test asserted a property that was never the
    #  guarantee, so it is now split: a declared trigger census (a 12th fixture
    #  still reds) plus test_lever_adoption_is_a_strict_subset_of_the_trigger,
    #  which pins the set of sheets the arbiter actually owns. Renamed to
    #  test_trigger_fires_only_on_the_declared_multi_group_ics — the old name
    #  was a lie at 11 fixtures. Suite: 105 passed.
    #
    #  ⚠ Filed once before as "the pre-existing vendor missing-lib deselects"
    #  (b30c1482's own commit message). It is not a provisioning problem.)
    # (SR-797 test_solar_charger_netlist_matches_spec[mcu_touch_display] and
    #  [charger_and_usb_pd] un-deselected 2026-08-05 — the four real merges are
    #  FIXED, not re-baselined. The netlist tier now runs green: mcu 63->66/66,
    #  charger 65->66/66, with the lex tuple flat-or-better (mcu LETHAL 6->3,
    #  charger SOFT 196->186). SR-811's root cause held up under re-measurement:
    #  a net-naming ANCHOR on a foreign net's geometry is the bonding element,
    #  not a bare wire crossing. Three producers, each now guarded, all three
    #  promoted into the use_cluster_architecture umbrella:
    #    P1 relocate_labels_off_foreign_wires (already existed, was default-off
    #       and outside the umbrella) — closes charger {R6.1,R6.2,U5.9,U5.10}
    #       and mcu /+3V0_Display swallowing {C30.2,J6.18}.
    #    P3 guard_label_stubs_from_power_pins (NEW) — `_foreign_pin_on_segment`
    #       is built from `placed`, so it never saw the `#PWR_*` glyphs the
    #       power strat emits later. Q1.3's stub ran through C26.2's #PWR_GND
    #       pin: the switch-node-to-GND short.
    #    P2 giveup_on_foreign_lane_overlap (NEW) — ⚠ SR-811's attribution was
    #       one step off here. It is NOT `use_wire_keepout`'s collinear-overlap
    #       test: mcu {C32.2,J6.22}+{C33.2,J6.23} share exactly ONE POINT
    #       (Net-(C33-Pad2)'s vertical ends on Net-(C32-Pad2)'s corner vertex
    #       at 510.54,111.76), so the >=2.54 mm overlap run measures zero. The
    #       new flag adds the vertex-on-foreign-wire test KiCad's
    #       connect-by-coordinate rule actually implements, and splits it out
    #       of `use_wire_keepout` — whose OTHER half (feeding drawn segments
    #       back to route_2node_wire) re-routes charger into a fresh merge
    #       ({R25.2,U5.18}+{R6.1,U5.10}) and stays off.
    #  ⚠ Keep the SR-811 triage lesson: those two params looked like a nightly
    #  regression only because SR-799 ADDED the tier after the last green
    #  nightly was cut. Before filing a nightly regression, check whether the
    #  test is NEWER than that nightly's head SHA.)
    # netlist != spec partition — REAL net-merge defects on the emit, NOT a
    # baseline gap (SR-603 triage 2026-07-28 re-ran all 7 individually on main;
    # product issue SR-658 names the offending nets):
    #   ltm4644    13→5 nets: GND+VIN1..4+VOUT1..4 fused into one 72-pin group
    #   tps546c23  16→15:     GND+VOUT fused (26 pins) + 1 GND pin isolated
    #   tps546c25  19→18:     GND+GOSNS fused (23 pins)
    #   tps56a37    9→7:      VIN+VOUT+FB fused — kicad-cli tier ONLY
    #                         (in-process green: its T-junction blind spot)
    # (tps59124 un-deselected 2026-07-18 — SR-103 root-caused: legibility_refine's
    #  cap-nudge dragged a FOREIGN net label off a stacked pin (C7.2/GND landed on
    #  R8.1/V5IN at placement; the nudge kidnapped R8.1's V5IN label onto C7's new
    #  tip → V5IN↔GND name-fuse + R8.1 dangle). Net-guarded drag fixes both tiers.
    #  SR-658's four are the remaining members of that class.)
    # (tps546c25 un-deselected 2026-07-28 — SR-582: the "mismatch" was the SPEC's
    #  own R4.2 declared on both GOSNS and GND (not an emitter bug; SR-627
    #  mis-attribution). parse_spec now refuses pad-on-two-nets and the fixed
    #  spec passes BOTH tiers. tps546c23 had the same spec defect (U1.29 on
    #  VIN+AVIN, also fixed) but stays red: a residual VOUT/GND-group fuse
    #  remains on the default-combo emit — see SR-581.)
    # (ltm4644 + tps546c23 un-deselected 2026-07-30 — SR-658 FIXED, both tiers, and
    #  the "one class" framing above was wrong: the four were THREE unrelated
    #  causes.
    #    ltm4644   — `extra_units` emit COINCIDENT, and the symbol's four units
    #                share 14 library-local pin positions, so unit1.A1/VOUT1 sat
    #                on unit2.A4/GND. `geometry.unit_world_offsets` separates
    #                colliding units (zero offsets otherwise ⇒ byte-identical for
    #                the other 15 multi-unit instances). This is exactly the exit
    #                condition the pin_coordinate entry below recorded.
    #    tps546c23 — `legibility_refine._translate_cap` dragged glyphs by
    #                PROXIMITY; its label branch was net-guarded by SR-103 but its
    #                POWER-SYMBOL branch never was, so a foreign GND glyph on
    #                C3.1/VOUT was kidnapped onto the cap's new tip. The isolated
    #                GND pin listed above was the same bug (R5.2 dangling), not a
    #                second defect — its ERC pin_not_connected is gone too.
    #  Evidence: test_netlist_equivalence 203 passed / 1 failed (the 1 = tps56a37
    #  below); 97/99 corpus fixtures byte-identical to main; ltm4644 lex HARD
    #  142→7; ERC 1→0 on tps546c23.)
    # (kicadcli[lt3045] + [tps65263] un-deselected 2026-07-24 — both PASS on
    #  current main HEAD on the CI box. SR-440/SR-382 conflict-resolution re-verify.)
    # (the five test_openems_loss analytic deselects removed 2026-07-24 — the
    #  openEMS bindings are provisioned on the CI box now; all 5 PASS on current
    #  main HEAD. SR-440/SR-382 conflict-resolution re-verification.)
    # (the two sch_gd hand-reference scorecard nodes — SR-823,
    #  test_hand_gold_is_clean[indicator_not_anchored] and
    #  test_hand_gold_no_wire_body[indicator_not_anchored] — un-deselected
    #  2026-08-05. Both were still RED on main@e89eb16f; both PASS now. The issue
    #  and the note below were BOTH wrong about the hand gold: it is not dirty
    #  and never was. Two causes, one per pass:
    #
    #  PASS 1 (PR SR-855, merged): the SPEC was reverse-biased, not the sheet.
    #  Correcting it cleared two `net_merge` LETHALs; lex (3,1,0,1) -> (1,1,0,1).
    #
    #  PASS 2 (this change): the surviving lethal was a SCORER false positive.
    #  ``Device:LED``'s emission arrows reach 0.762 mm PAST the cathode's
    #  connection point along the pin axis but are offset sideways, so the
    #  axis-aligned body bbox swallows the first 0.762 mm of the GND wire
    #  leaving K — over BLANK CANVAS (render-verified,
    #  renders/schematic/2026-08-05/823-hand-gold-led-false-positive/). The
    #  demotion for exactly this case already existed ("matched pin recessed
    #  inside a loose graphic bbox") but `_wire_is_body_stub` kept `matched_pin`
    #  in a single LAST-WRITE-WINS slot: the K-pin match was overwritten by the
    #  GND power-symbol pin at the wire's other end, which `_iter_pins_on_body`'s
    #  nearest-bbox heuristic also assigns to the LED. The verdict therefore
    #  depended on ENDPOINT ORDER. Now every matched own-pin is considered.
    #  Hand-gold lex (1,1,0,1) -> (0,1,0,2) and wire_through_body 1 -> 0; the
    #  same false positive also cleared 1 lethal on ldo_3v3_board (ungraded).
    #  Emit is unaffected — no golden moved.
    #
    #  ⚠ The frozen _HAND_GOLD read (0,1,0,2) BEFORE pass 1 too — but for the
    #  wrong reason: it was recorded while the sheet still had D1 at rot 270,
    #  the orientation that AGREES with the wrong spec. It was green because the
    #  circuit was wrong. It is green again now because both are right.)
    # Verified pre-existing on pristine origin/main@afbf0493 (2026-07-22
    # clean-worktree rerun of exactly these nodes — evidence in the PR SR-437
    # comment). Newly EXPOSED, not newly introduced: SR-423's golden enrollment
    # shrank the dynamic golden-gap group above, so the floor/netlist tests
    # now run on fixtures they used to skip. Remove per-entry as fixed.
    # (ltm4644 un-deselected 2026-07-31 — SR-717 FIXED. SR-658 had separated the four
    #  stacked units but nothing downstream knew the part had grown: the unit-blind
    #  ``catalog.body_bbox`` said U1 ended at x=200.66 while unit 4 sits at
    #  +101.6 mm, so every space-reserving pass (placement, keepouts, the label and
    #  annotation placers) reserved a box the part had outgrown, and other parts'
    #  glyphs were placed on units 2..4. Three fixes, each byte-identical off the
    #  separated path:
    #    1. ``body_world_bbox`` reports the UNION over emitted units       7 -> 4 HARD
    #    2. per-unit boxes where a caller EXEMPTS the part's own body — the
    #       union exemption let U1's own caption land on U1's siblings     4 -> 2 HARD
    #    3. ``collinear_power_runs(span_is_clear=…)`` — the strict 2.54 mm bound is
    #       a PROXY for "nothing in between" and shredded ltm4644's two 11-glyph GND
    #       columns (gaps alternate 2.54/5.08) into fragments, so the SR-443 column-bus
    #       never fired. Replaced by a real interior emptiness test, NOT a wider
    #       proxy: no pin tip inside the span and no foreign-wire contact. ⚠the
    #       actor's accept gate could not be leaned on — it compares the in-process
    #       netlist partition, which is endpoint-only and blind to exactly this
    #       (the SR-715 blind spot).                                         2 -> 0 HARD
    #  Default frame (0,7,54,28) -> (0,0,84,18). SOFT rises because the GND bus runs
    #  alongside pin-name text (wire_over_pin_text 22->60) while label_over_pin_text
    #  falls 28->20 — the render shows the trade is a clear win: ~22 stacked GND
    #  glyphs become 2 bus lines. Rendered + eyeballed at
    #  renders/schematic/2026-07-31/717-body-aware-units-fix/ltm4644.png.
    #  98/99 corpus fixtures byte-identical; the other SR-443 carriers
    #  (debug_header_cortex10, tps25810) unchanged; ltm4644 netlist green both tiers.)
    # (the 3 corpus-floor entries — adp5052, lt8640, tps546c25 — un-deselected
    #  2026-08-05, SR-820. They were THREE unrelated defects, not one cause:
    #    adp5052   FIXED. Its 2 HARDs were one geometry bug, not two:
    #              ``compute_subsystem_bboxes`` sizes a subsystem box from the
    #              parts that CARRY a ``subsystem``, but the rectangle is DRAWN
    #              around the whole cluster. adp5052's grouping leaves 11 of 34
    #              parts unassigned — INCLUDING U1, a 124.5 mm Conn_01x49
    #              placeholder — so U1's body top sat 3.38 mm ABOVE the box top,
    #              inside the title strip (8.48 mm2 annotation_over_foreign_body),
    #              and a 24.1 mm horizontal trunk 1.27 mm lower sat in it too
    #              (2.41 mm2 label_over_annotation). ONE body-aware strip lift
    #              (serialize._lift_title_strips_clear_of_bodies, the SR-431 wire
    #              lift's sibling) clears BOTH — lifting past the body top carries
    #              the strip over the trunk as well, so the SR-431 pass's deliberate
    #              vertical-wires-only scope (the lmr33630 lesson) is untouched.
    #              (0,2,42,36) -> (0,0,42,33), lex_le componentwise. Static scan of
    #              all 100 committed emit goldens: adp5052 is the ONLY one with a
    #              body in a title strip, so the other 99 are byte-identical.
    #              Golden re-recorded from check_emit_golden; render eyeballed at
    #              renders/schematic/2026-08-05/820-floor-carriers/adp5052-fixed.png.
    #    lt8640    NAMED CARRIER (KNOWN_LETHAL_CARRIERS) — see the entry for the
    #              measurement. SR-443-class label chain, same class as tps65263.
    #    tps546c25 NAMED CARRIER — a SR-443-class GND glyph column the bus actor
    #              structurally cannot bond, plus a wire_through_body rake with no
    #              rescue rung. See the entry.
    #  The two carriers move from INVISIBLE (deselected) to NAMED red-by-design,
    #  which ``test_known_carriers_still_carry`` ratchets — a strict visibility
    #  gain, and the mechanism the floor test's own docstring prescribes.)
    # (tps56a37 un-deselected 2026-07-30 — SR-715 FIXED, the last of SR-658's four.
    #  The issue's hypothesis (a label stub PLACED onto FB's trunk) was backwards:
    #  the VIN/VOUT stubs were placed on then-CLEAR space, and the hop-reroute
    #  passes (resolve_pin_stub_rakes / resolve_inter_net_crossings) LATER settled
    #  the FB trunk at y=109.22 across both stub tips. Their accept gate scores
    #  with detect_net_merge=True and still took it, because that detector — like
    #  the in-process netlist tier — only unions wire ENDPOINT-to-ENDPOINT and
    #  never tests an endpoint against a segment's INTERIOR, which is exactly what
    #  KiCad bonds. glue._foreign_contacts folds the BONDING-contact count (not
    #  X-crossings: KiCad does not bond those, and counting them would fight the
    #  crossing pass) into the gate's lethal tier.
    #  Evidence: test_netlist_equivalence + test_sch_gd_foreign_wire 213 passed /
    #  0 failed; 98/99 corpus fixtures byte-identical to main (tps56a37 the only
    #  change, 27→24 wires); gate predicate <=0.2% of emit wall time.)
    # SR-423's "still red on purpose" emit-golden regression (genuine emitter
    # drift documented in PR SR-423, kept red rather than re-baselined; deselected
    # here so GREEN means green — nightly runs unscoped via
    # GATE_TRAIN_NO_DESELECT=1 and still sees it). SR-440 tracks the regen pass.
    # (opamp_difference regenerated (SR-440, commit on this branch) + un-deselected
    #  2026-07-24: the SR-423-era structural drift no longer reproduces on main;
    #  the residual diff was purely the two additive SR-319 power:PWR_FLAG symbols
    #  on V+/V-. Reviewed + rendered; test_emit_golden_fast[opamp_difference]
    #  PASSES on current main HEAD against the regenerated golden.)
    # bjt_current_mirror stays red, now with the cause BISECTED and split out to
    # its own issue SR-692 (SR-440 2026-07-29 pass). Both sides of this diff are
    # wrong, which is why neither a regen nor a revert clears it:
    #
    #  * the EMIT lost 3 IREF pin->label escape stubs (12 wires -> 9) and moved
    #    all 4 IREF labels onto their pins, the Qout base one at rot 180 — which
    #    reads back across its own base pin and into the Q_NPN body. diag lex
    #    (all opt-in detectors, corpus_render.diagnose) goes (0,0,0,2) ->
    #    (0,0,0,5): +3 structural_pin_label (the demoted label_inside_body).
    #    Netlist is unaffected (both netlist_equiv tiers pass) — pure legibility.
    #  * the committed GOLDEN was recorded at a1b5eb8e (SR-316 footprint-stamping
    #    regen of 31 motif goldens) on a branch base WITHOUT SR-399, and rode into
    #    main inside the same merge as SR-399 itself, so it has never been green on
    #    main. Its 2.54 mm stubs are an artifact of the mirror-then-rotate pin
    #    coords SR-399 fixed — you cannot restore them without restoring the lie.
    #
    # Bisect (--first-parent over 1883cfcc..main, oracle = "does the fixed-combo
    # emit still have 12 wires + the IREF label at rot 90?", independent of any
    # committed golden): 1883cfcc GOOD -> 8f0ef164 first BAD = PR SR-409
    # integration/unbreak-ci, which closes SR-399. NOT SR-319 despite SR-440's title:
    # neutralising classify_pwr_flag_nets leaves the emit byte-identical and its
    # real decision here is need=[] suppress=[] driven=[] — a measured no-op.
    #
    # Exit condition (SR-692): fix the label PRESENTATION (no rot-180 label back
    # over its own pin; Rref's Value back in the annotation column beside its
    # Reference), get diag lex to (0,0,0,2) or better, THEN regen with
    # SCH_GD_UPDATE_GOLDENS=1 + a reviewed render and delete this entry.
    #   (bjt_current_mirror ROOT-CAUSED 2026-08-09, SR-692 — NOT a stale golden.
    #    glue._run_once's label-slide guard scores with the DEFAULT pin-text
    #    model, which posits a pin-name label for EVERY pin including symbols
    #    that draw none (Device:R, Device:Q_NPN). It therefore judges the slide
    #    against ink absent from the shipped sheet: phantom frame
    #    (0,0,6,6)->(0,0,8,3) reads as a soft regression and REVERTS, while the
    #    truthful frame is (0,0,0,6)->(0,0,0,3), a strict improvement. The
    #    committed canon.sch ALREADY holds the good sheet — fix the guard and
    #    emit_fixed(recorded) becomes byte-identical to it, so this fixture needs
    #    NO regen. The emitter was wrong, not the golden.
    #    ⚠ Why it is still deselected: the guard runs INSIDE _run_once, so
    #    changing which slides it accepts changes each candidate's lex and
    #    reorders the SELECTOR. Paired corpus test_selection_golden_slow sweeps
    #    (clean main@2c7d05c9 vs patch, ~3.5 h/arm): clean 4 failed/96 passed,
    #    broad faithful_pin_text 8 failed/92 passed — bjt fixed, FIVE broken
    #    (bus_with_third_consumer, i2c_bidir_ports, mcu_reset_supervisor,
    #    mosfet_gate_drive, usb_front_end_c), all COMBO CHANGED. A NARROW variant
    #    (expose drop_hidden_pin_names on score_schematic; skip the
    #    MEASUREMENT-only model_pin_numbers / tip-overhang trim / SR-192 S3
    #    exemptions) halves it to THREE broken — still 1 cleared for 3 broken.
    #    So this is a selector-affecting PRODUCT change needing reviewed
    #    combo.json + canon.sch regens with renders per moved fixture, judged on
    #    the render and the partition, not the lex. Its own lane, like SR-897.
    #    ⚠ test_emit_golden_fast CANNOT see this — it passed 102/102 with the
    #    broad patch, because it runs the FIXED-combo path (SR-742's lesson).
    #    ⚠ check_emit_golden and check_selection_golden read the SAME canon.sch:
    #    regenerating via the fast path writes the fixed-combo emit into a file
    #    the auto gate then rejects. Regenerate via the SELECTION path.
    #    Full measurement + the preserved patch are on SR-692.)
    #   (bjt_current_mirror UN-DESELECTED 2026-08-14, SR-692 FIXED — both its
    #    entries, the emit gate here and the selection gate below. The guard now
    #    scores with drop_hidden_pin_names=True, so it stops judging its own
    #    slide against pin-name ink that Device:R / Device:Q_NPN never draw. The
    #    fixture needed NO regen, exactly as the diagnosis above predicted:
    #    emit_fixed(recorded) is byte-identical to the committed canon.sch again
    #    (0.74 s PASS), emit_auto matches it too (4 s), and the registry lock was
    #    green throughout (5 s). Ship-frame diag lex (0,0,0,5) -> (0,0,0,2),
    #    structural_pin_label 4 -> 1 — the committed golden's own recorded value.
    #    Blast radius re-measured with PAIRED corpus test_selection_golden_slow
    #    sweeps at main@e2b673d8 (3 h 30 m clean / 3 h 16 m patch, two worktrees,
    #    never a stash): clean 4 failed / 96 passed — EXACTLY the four entries
    #    below, i.e. corpus-wide confirmation that the SR-941 declarations were
    #    complete — and patch 5 failed / 95 passed. Set difference: bjt CLEARED,
    #    timer_555_pwm + usb_front_end_c moved. Both re-recorded through the
    #    SELECTION path with renders and the kicad-cli netlist oracle green:
    #      timer_555_pwm    combo STABLE, canon only. WIN on the render — the
    #                       DISCH net label sat ON R1's body with 4.7k/1k stacked
    #                       under it; it now slides clear onto the stub and 1k
    #                       returns to the annotation column. Diag (0,0,5,8) ->
    #                       (0,0,5,7): the LEX barely moves while the render
    #                       clearly improves — judge on the render.
    #      usb_front_end_c  combo {decap_anchor} -> {decap_anchor, align_decaps},
    #                       canon + combo. TIE, measured: diag lex AND every
    #                       violation-kind count identical (0,0,14,22); the only
    #                       visible change is C2 sliding so its 4.7uF value
    #                       clears the body. Blessed as a reviewed regen on that
    #                       evidence, not on the lex alone.)
    # (test_exp_f_no_avoidable_wire_wire_crossing[dual_ldo_power_tree]
    #  un-deselected 2026-07-24 — PASSES on current main HEAD (its 2026-07-16
    #  exit condition was met by later routing work). SR-440/SR-382 re-verify.)
    # (test_override_holds::test_wire_family_regression_rejects un-deselected
    #  2026-07-15 — the monkeypatch targeted glue._orient_override_metrics, but the
    #  Slice-6 refactor relocated _override_holds into selection.py, which resolves
    #  that name from its own module (imported from scoring). Patched the right seam;
    #  the product guard was always correct. Passes on Windows + Linux.)
    # (both test_snap_is_lex_invariant params — [four_sided_chip] and
    #  [mcu_quad_decoupling] — un-deselected 2026-07-24: both PASS on current
    #  main HEAD (four_sided after its golden ratchet 8eb90854; mcu_quad after
    #  the SR-280 debt-ledger retirement 96595b4f). SR-440/SR-382 re-verify.)
    # (test_router_column_raking::...[four_sided_chip] un-deselected 2026-07-16 —
    #  the four_sided IO1 U1.1→R1 2-node route hit route_2node_wire's
    #  UNCONDITIONAL fallback (no clean detour column), whose first leg raked
    #  the bottom pin-tip row (pins 2/3/4). The bail-to-labels guard only ran
    #  the stub-BAND check (strict interior, excludes y=tip); added the tip
    #  check, and made the label-stub fallback rake-aware so the U1.1 stub
    #  escapes DOWN (true outward) instead of +X along the row. Byte-neutral on
    #  the emit goldens (gated behind avoid_pin_raking). Windows + Linux.)
    # (both test_relative_anchor floors — test_pin_local_anchor_hugs_pin_and_
    #  lands_orthogonal and test_side_opposite_placed_near_not_flung — un-deselected
    #  2026-08-05, SR-850. Root cause is a LIMIT CYCLE in _legalize, not the freeze
    #  policy and not the pad-short resolver. The push-apart is pairwise, memoryless
    #  and only ever slides along the SMALLER-overlap axis, so a movable part parked
    #  between two fixed parts is pushed off one and straight back into the other
    #  inside a single sweep. Traced on bq25622_charger with one anchor (C3→U1.17,
    #  which freezes {C3, U1}): pair U1/C1 slides C1 y 2.84→1.16, then pair C1/C3
    #  slides it back to 2.84 — 400/400 sweeps, net displacement 0.00 mm, still
    #  overlapping on exit. Lateral escape is the LARGER-overlap axis, so the rule
    #  can never reach it. _escape_wedged relocates each still-overlapping movable
    #  part to the nearest axis-aligned clear pose, and runs ONLY on the
    #  budget-exhausted exit — measured over all 103 hand-authored reference specs,
    #  every unconstrained place_board converges, so the corpus is byte-identical.
    #  Both floors go to 0 overlaps (was 2 and 3), and _resolve_pad_shorts becomes a
    #  no-op on both (it was a red herring: it only ever reacted to the overlap the
    #  limit cycle left behind). 227 passed / 1 skipped over 18 placement suites.)
    # (test_between_pins_beats_single_pin_on_bridge_span un-deselected 2026-08-05,
    #  SR-851 — RETIRED ON MEASUREMENT, and the issue's own remedy was wrong. The
    #  entry read as "the single-pin baseline improved and overtook the lever", but
    #  the cause is geometry, not drift in either path: RWL0009A is 0.4 mm-pitch
    #  VQFN-HR, pin1↔pin3 D = 1.270 mm while C1's own pads are L = 1.650 mm apart
    #  (L > D ⇒ no pose lands a pad on each pin), and the pin midpoint sits INSIDE
    #  U1's courtyard, so the cap must stand off 1.770 mm past it. The ideal
    #  straddle |D−L| = 0.380 mm is unreachable; 2.83/2.83 is the best legal pose.
    #  The issue proposed swapping the objective to loop area — measured, that
    #  loses HARDER (between 2.386 vs single 1.063 mm², 2.2×). between loses on
    #  span, area, perimeter AND mounting inductance; it wins only on leg balance
    #  (0.000 vs 2.121) and worst leg (2.829 vs 3.621). So the test now asserts the
    #  balance/worst-leg claim the lever's name makes, with ABSOLUTE floors (worst
    #  leg ≤ 3.0 mm, span ≤ 6.0 mm) rather than a re-baselined margin, renamed
    #  test_between_pins_balances_the_bridge_and_cuts_the_worst_leg. The retired
    #  span claim is guarded two ways so this cannot rot into blessed drift: an
    #  executable premise check (test_bridge_is_geometrically_unreachable_on_this_
    #  package, reds if L ≤ D or the midpoint leaves the body) and a tripwire that
    #  reds if between ever DOES win on span. Re-targeting the module at a truly
    #  edge-adjacent part — TPS25810 VOUT/PGND — is the standing follow-up.)
    # SR-630 → SR-642 (re-baselined 2026-07-29): the divergence was select_combo
    # recording the PRE-rescue combo (SR-641 fixed the code; SR-642 re-recorded the
    # .combo.json goldens onto the POST-rescue combo). bq25622 /
    # mcu_decoupling_congestion / tps61088 verified emit_fixed(post-rescue
    # combo) == committed canon byte-for-byte and are UN-DESELECTED. tps25810 was
    # the third and is now DONE (SR-742, 2026-08-01): SR-443/PR SR-670 has MERGED
    # (079fe41d), so the "whichever lands second re-records the combo" step this
    # entry was waiting on came due and was taken. Re-running select_combo on the
    # merged tree composes +power_glyph_avoid_pierce exactly as predicted above;
    # tps25810.combo.json now records it. canon.sch is byte-UNCHANGED — the extra
    # lever is a no-op on this fixture, verified in both frames
    # (canonicalize(emit_fixed(recorded)) == canon and canonicalize(emit_auto())
    # == canon, both True, same raw lex (0,0,12,2)) — so this is a combo-record
    # regen only, with no emit to review. test_emit_golden_fast[tps25810] passes
    # and comes out.
    #
    # (test_emit_golden_fast[tps65263] un-deselected 2026-08-04 — SR-826 DONE, and
    #  the budgeted sweep this entry was waiting on turned out to be the wrong
    #  answer entirely. tps65263 is 31 parts against the SR-708 ceiling of 30, so a
    #  bare run_on_spec is SIZE-GATED: it ships one unselected _run_once, no
    #  registry pick and no rescue. golden.select_combo called the registry
    #  selector unconditionally, so it recorded {connection_aware_orient} against
    #  a production emit of {} — the SR-630/SR-742 frame bug one level up, and the
    #  reason the fast tier was red. select_combo now mirrors the size gate.
    #  Measured on main@2b723947: emit_auto(tps65263) == emit_fixed(tps65263, {})
    #  byte-for-byte and NEITHER matched the old canon.sch, which had been
    #  written from the selected combo. combo.json -> {} and canon.sch re-recorded
    #  from check_selection_golden; production lex unchanged at (0,3,43,30) —
    #  nothing users receive moved, only what the goldens claim they receive.
    #  Bonus: test_registry_selects_recorded_combo[tps65263] now costs 2 s
    #  instead of the sweep, because select_combo short-circuits above the
    #  ceiling. Guarded by test_golden_selection_invariant.py's SR-826 section.)
    # (test_fetch_miss un-deselected 2026-08-03 — SR-822 DONE. The entry was right
    #  about the cause: the test asserted BQ25622RYKR is a stock-symbol MISS, and
    #  we provision BQ25622RYKR.kicad_sym for the bq25622_charger golden, so the
    #  backend legitimately found it. Measured on this box: ok=True, "symbol
    #  carries no default footprint (generic symbol — pick a package)". It is not
    #  CI-only; any provisioned environment reds.
    #
    #  The fix is the one the issue asked for — assert against a subject that is
    #  absent in BOTH environments — done with a SYNTHETIC sentinel MPN
    #  ("ZZ-KICAD-MCP-NO-SUCH-PART-0000") rather than another real part. Naming a
    #  different real MPN would only reset the clock: any part we name can be
    #  provisioned tomorrow by an unrelated golden. Verified the miss still takes
    #  the intended path ("no KiCad stock symbol matches …"), and the positive
    #  half of the contract stays with test_fetch_wildcard_variant_resolves,
    #  which is @live because it needs real installed KiCad libraries.
    #
    #  ⚠ SR-822's SECOND half — test_pcb_3d_models::test_every_catalog_key_is_
    #  mapped_or_documented — was already fixed and un-deselected on 2026-07-25
    #  (SR-514, order-dependence, not provisioning; see the note further down).
    #  The issue text is stale on that point.)
    # (The two `test_solar_charger_label_*` floors were re-baselined and
    # un-deselected 2026-07-02 — issue SR-148. The `_reconcile_net_labels`
    # pass lifted the drop above an honest -0.52 floor; they now pass in
    # the fast gate.)
    # (test_sch_gd_power_symbol_overlap_floor::test_known_carriers_still_carry
    #  un-deselected 2026-07-20 — the entry was DEAD. Its exit condition ("the
    #  same debt-ledger re-baseline that clears its siblings") landed with SR-366
    #  (96595b4f), which retired the ledger to the shipped lens and DELETED this
    #  test outright; the file has carried a single test since. Deselecting a
    #  non-existent nodeid is a silent no-op, so nothing changes in the gate —
    #  but it read as live debt in a file whose whole job is to be an honest
    #  ledger.)
    # (test_pad_short_guard[tps59124] un-deselected 2026-07-25 — STALE. It PASSES
    #  unscoped on the CI box (nightly run 30154424959) and locally on clean
    #  main@184a6d41; the tps59124 U1↔R4 multirail pad short its 2026-07-19 entry
    #  described no longer reproduces. SR-382 §A listed it as still-red on
    #  origin/main@1883cfcc, so the fix landed somewhere in between.
    #  RE-DECLARED 2026-07-26 on a DIFFERENT claim — see SR-594 below. The green
    #  above is real and still reproduces; it is just not the whole story.)
    #   SR-594 — the verdict was MACHINE-DEPENDENT: green on silkroute-local
    #   (nightly 30154424959), red on the macOS runner added by SR-569 (run
    #   30211641297, U1↔R4 ×3). Two hypotheses were open — platform-dependent
    #   placement, or the SR-514 order-dependence class.
    #   RESOLVED + un-deselected 2026-08-06. The SR-514 order-dependence
    #   hypothesis does NOT reproduce: standalone [tps59124] 1 passed in
    #   29m17s, and the whole file — BOTH params in ONE process — 8 passed in
    #   42m41s. What is real is that the test's INPUT was chosen by an unstable
    #   comparison. `render_nogold_wiring._best_seed` built N_SEEDS=4
    #   candidates and took `if best_key is None or key > best_key` over a raw
    #   float `placement_score` — strict-greater, FIRST-MAX-WINS — so a tie was
    #   decided by nothing but enumeration order. Measured on current main, all
    #   FOUR tps59124 seeds score BIT-IDENTICALLY (0.2542805866408041 =
    #   0x1.0462214e85112p-2); on main@bf0a0c0f~ it was a 2-way tie at
    #   0.7899253800031358. A 4-way exact tie means the "best of 4 seeds" pick
    #   is 100% enumeration order, so any last-ulp difference on another
    #   platform's libm hands the build to a different seed and a different
    #   placement. Fixed by making the comparison TOTAL (`_selection_key`:
    #   quantize the score, then break ties on lowest seed / un-stripped arm) in
    #   both no-gold harness scripts, with tests/test_nogold_seed_tie_break.py
    #   pinning order-independence (verified RED without the fix: 4 of 6 fail).
    #   Linux's answer is unchanged — seed 0 still wins — but now by
    #   construction rather than by luck.
    #   HONEST RESIDUAL: all four Linux seeds emit shorts=[] grazes=[], so the
    #   macOS U1↔R4 red is NOT simply "the tie picked the shorting seed" — on
    #   macOS the placement geometry for some seed must ALSO differ. This fix
    #   removes the unstable selection (one of the two necessary conditions) and
    #   pins the input; if the macOS runner still reds after it, the residual is
    #   placement geometry itself, and these four measurements are the evidence
    #   that narrows it. Re-declare on macOS evidence, not on suspicion.

    # (test_pcb_3d_models::test_every_catalog_key_is_mapped_or_documented
    #  un-deselected 2026-07-25 — FIXED, not re-diagnosed. Its old entry blamed
    #  CI-only vendor-footprint provisioning and concluded "a static
    #  _KNOWN_UNMAPPED update can't satisfy both envs", i.e. unfixable. SR-382 §B
    #  root-caused it as ORDER-dependence instead: register_footprint() mutates
    #  FOOTPRINT_CATALOG process-globally with no teardown, so the assertion saw
    #  whatever ran earlier in the same xdist worker (hence a different "extra"
    #  key on every PR). pcb_writer.py:974 already froze the right set —
    #  STATIC_FOOTPRINT_FAMILIES — and the test now iterates it. Verified
    #  order-independent (7 passed both alone and after test_between_pins.py).
    #  SR-514.)
    # --- undeclared reds found by the 2026-07-25 audit (see module docstring) ---
    # Both fail unscoped on the CI box (nightly 30154424959) with no ledger entry
    # and no issue — the SR-382 §D class. Declared here so the fast gate stays
    # honest; each has an issue that defines done. Neither is a re-baseline
    # candidate until it's settled which side (predictor or expectation) is right.
    #   (SR-512 test_board_step_frame un-deselected 2026-07-28 — root cause was
    #    the test premise, not the exporter: since SR-318 build_pcb footprints
    #    carry (model …) refs, so kicad-cli embeds the 0603 bodies and their
    #    seat-plane placement frames (substrate+cu+0.05 = 1.615) enter the
    #    transform-naive point scan as zmax. "Bare board" restored with
    #    --no-components; sibling seat-planes test premise fixed alongside.)
    #   (SR-513 test_emitted_board_all_heuristic un-deselected 2026-07-28 — root
    #    cause was the TEST, not the table: the board holds R1 (R_0603 → 0.55)
    #    and C1 (C_0603 → 0.9, _CHIP_C_MM MLCC max) but the heuristic branch
    #    asserted 0.55 for BOTH parts. Latent since 1522de9c: it only passed on
    #    runners with a 3dmodels install, which take the `step` branch. Fixed
    #    with per-ref expectations.)
    # --- two more undeclared reds, found 2026-07-26 by the macOS smoke lane ---
    # The audit above could not have seen these: they only run when the
    # affected-set is the WHOLE suite, which a `.github/**` diff is the usual
    # way to trigger. Both reproduce standalone on clean main@439fd0c2 in ~6 s.
    #   SR-588 — solar_charger parent-project ERC total 141 > the 76 ratchet.
    #   42 of the 141 are same_local_global_label, a class the 2026-06-10
    #   measurement that set 76 doesn't account for at all: 42 nets carry BOTH
    #   a (label "N") and a (global_label "N"). That's the lead, and it's most
    #   of the 65-violation overshoot — so this is a fix candidate, NOT a
    #   re-baseline candidate.
    #   (2026-07-29, SR-588 fix landed: Stage A/C repair labels now match the
    #   net's label kind, so the dual-label class is ZERO — measured 141 -> 79
    #   (same_local_global_label 42->0, label_multiple_wires 13->0, pin_to_pin
    #   43->32). Still 3 over the 76 ratchet on OTHER classes (label_dangling
    #   9, multiple_net_names 10, isolated_pin_label 15), so it stays declared;
    #   the remaining gap is the SR-157/SR-581 net-routing family, not labels.)
    #   (2026-08-05: BOTH un-deselected — and the "not labels" read above was
    #   wrong. Re-measured on main@e89eb16f: total 79, of which 24 ARE the
    #   label family (isolated_pin_label 15 + label_dangling 9). Cause, and it
    #   is one line: SR-545 promotes every sheet-local net to `global` on a
    #   multi-sheet design, INCLUDING 1-pin auto-named `Net-(RefN-PadN)` nets.
    #   build_sch demotes those to a `(no_connect …)` marker — but that rule
    #   lives only in the plain-`label` branch of the strategy dispatch, so a
    #   promoted net takes the `global` branch instead and gets a global_label
    #   on a single pin, which is the literal definition of
    #   isolated_pin_label. Same family as SR-706: "global" changes the label
    #   KIND, and every rule keyed on the other kind silently stops applying.
    #   solar_charger's spec has 28 such nets. Skipping the promotion for them
    #   (hierarchy.py, gated on use_trace_solver to match the demotion it
    #   feeds) measures 79 -> 57: isolated_pin_label 15->4, label_dangling
    #   9->7, multiple_net_names 10->5 (half those merges were between the
    #   spurious 1-pin labels), pin_not_driven 2->0. Both assertions now pass
    #   with the 76 / 10 thresholds UNMOVED — no re-baseline.)
    #   (Also un-deselected: isolated_pin_label 15 -> 4 vs the target of 10.)
    # (test_authoring_hierarchical::test_flat_spec_unchanged un-deselected
    #  2026-07-19 — this entry's own exit condition ("remove when the phase_4b_2
    #  golden is re-baselined") is now met. The drift was the SR-316 footprint stamp
    #  (0e8880b9, already on main) legitimately adding two hidden
    #  `(property "Footprint" "kicad_mcp:R_0603" …)` blocks to R1/R2 that the
    #  committed example predates; the diff is purely additive and carries no
    #  geometry change, so the golden was regenerated rather than the feature
    #  suppressed. Whole file 23/23 green.)
    # --- power-glyph lever controls whose premise the BASE descent outgrew ------
    # All three below are pre-existing on clean origin/main@ac4c5428 (verified in
    # an isolated worktree: same 6-red set, same assertion text, byte-identical),
    # and are NOT introduced by any of the eight PRs in the SR-409 unbreak-CI
    # integration. They are the same failure CLASS SR-406 already re-anchored for
    # test_rescue_body_overlap: these are *control* assertions demanding that a
    # fixture still carry the defect its opt-in lever exists to clear, and the
    # DEFAULT-ON pipeline (SR-126(c) pierce-clear + the SR-245/SR-247 serializer rework)
    # got good enough to clear it first. The lever then has nothing to do, so the
    # control trips — an improvement wearing a red hat, not a regression.
    #
    # ((1)+(2) un-deselected 2026-08-03 — SR-824 DONE. They shared ONE cause: the
    #  two-sided-power toy's residual own-pierce count fell to base=0, so
    #  `assert base_p > 0` tripped and — the same fact seen twice — the lever no
    #  longer perturbed the emit, tripping the `on != off` fires-check.
    #
    #  This entry prescribed "re-anchor the toy (harder ring geometry)". That was
    #  measured and DOES NOT WORK. On main@2b723947 the toy's four structural
    #  pierces are all cleared by the default-ON glyph_pierce_refine
    #  (glyph_pierce_refine=False -> p=4; default -> p=0), and BOTH harder
    #  variants tried — a second decap pair crowding the lateral glyphs, and a
    #  four-sided power ring — leave a residual the default refine misses AND the
    #  lever cannot clear either (base p=1 -> lever p=1 on both). A synthetic
    #  re-anchor would have swapped one dead control for a differently dead one.
    #
    #  The corpus already had live controls. Measured on the three fixtures this
    #  ledger records the rescue composing the lever on:
    #      debug_header_cortex10   base (0,1,0,4) p=1 -> lever (0,0,0,3) p=0  LIVE
    #      tps25810                base (1,2,3,1) p=2 -> lever (1,0,3,1) p=0  live
    #      indicator_not_anchored  base (0,0,0,9) p=0 -> lever (0,0,0,9) p=0  dead
    #  The control moved to debug_header_cortex10 (lethal-free both frames; the
    #  lever takes pierce 1->0 and HARD 1->0). tps25810 corroborates but carries a
    #  standing LETHAL, so it is not enshrined. A real corpus fixture is a stronger
    #  anchor than a synthetic toy — it is a sheet users receive.
    #
    #  Neither assertion was weakened. The toy keeps the no-leak byte-identity
    #  half and gains test_toy_still_carries_its_structural_pierces, so "the toy
    #  generates no pierces at all" can never again read as "the lever works".
    #  ERC-clean is now parametrized over both. Suite: 6 passed, 36 s.)
    # ((3) four_sided_chip destack un-deselected 2026-07-20 — the measured call
    #  this entry asked for was made. The move is lex (1,0,2,8)->(0,2,1,2):
    #  clears the LETHAL rail-to-rail short and 6 cosmetics, raises HARD 0->2.
    #  Trading a LETHAL for 2 HARDs is exactly what the 2026-06-29 user decision
    #  sanctioned ("a HARD rise BOUGHT by the lethal drop is allowed"), which the
    #  module docstring records and the sibling mcu_quad test (c) has always
    #  asserted lexicographically. The flat `HARD must not rise` in this test was
    #  the outlier, not the product behaviour, so the assertion was aligned with
    #  (c) rather than the fixture weakened — a HARD rise with NO lethal drop
    #  still fails. Whole file 6/6 green. Re-confirmed PASS on current main HEAD
    #  2026-07-24 — the branch's "still red" note was stale.)
    # ((4) refine[bq25622_charger] entry removed 2026-07-24 — PR SR-422 (SR-177)
    #  re-anchored that param as test_refine_never_regresses_placement_saturated_
    #  fixture[bq25622_charger]; the old node id no longer collects (dead) on
    #  current main HEAD, so the deselect matched nothing. SR-440/SR-382 re-verify.)
    # --- pre-existing test_emit_golden_fast staleness (declared 2026-07-21) -------
    # (bus_with_third_consumer / indicator_not_anchored / level_shifter /
    #  opamp_difference un-deselected 2026-07-24 — all four PASS on current main
    #  HEAD (re-run on tests/test_golden_harness.py). The 2026-07-21 declaration
    #  predated PR SR-423's re-baselines and this branch's opamp_difference regen;
    #  only bjt_current_mirror still carries real geometry drift and stays
    #  deselected (above). SR-440/SR-382 conflict-resolution re-verification.
    #  RE-MEASURED 2026-07-29 on main@7d546f1b, all five params of the SR-440 set in
    #  one run: 4 passed, 1 failed — the four above are still green (this block is
    #  DEAD, kept only as the ledger trail) and bjt_current_mirror is still the
    #  only red. Its cause is now bisected and split out to SR-692; SR-440 closes on
    #  that verification, the regen it was filed for is SR-692's to do.)
    # --- SR-627 pin-coordinate uniqueness: three DECLARED reds, two CAUSES -------
    # The new geometry guard (tests/test_pin_coordinate_uniqueness.py) asserts no
    # coordinate carries pins of more than one net. It is red on exactly three
    # corpus fixtures, and they are deliberately listed separately because they
    # do NOT share a cause — collapsing them into one line is the specific
    # mistake SR-627 was filed about (the old comment here read "netlist != spec
    # partition on vendor/uncommitted-baseline fixtures", which conflated a
    # genuine mis-wiring with two malformed fixtures).
    #
    # (a) SPEC defect — SR-582, NOT an emit bug. parse_spec accepts a pad declared
    #     on two nets, and the emitter then faithfully renders one pad on both:
    #       tps546c23  U1.29 declared on both VIN and AVIN
    #       tps546c25  R4.2  declared on both GOSNS and GND
    #     Fix is in the spec layer + these two fixture specs; no emitter change
    #     can help. Exit condition: SR-582 lands a parse_spec refusal and the two
    #     specs pick one net per pad.
    # (tps546c23 un-deselected 2026-07-30 — PASSES now. SR-582 had already fixed its
    #  spec defect (U1.29 on VIN+AVIN); what kept it red was the residual
    #  VOUT/GND-group fuse SR-658 removes — the un-guarded _translate_cap
    #  power-glyph drag, see the netlist block above.)
    # (tps546c25 un-deselected 2026-07-30 — the SR-658 entry above left it in place
    #  as "not re-measured here, still SR-582's to clear". Now re-measured on main
    #  2316a872 and it PASSES: SR-582 fixed R4.2, which had been declared on both
    #  GOSNS and GND, and nothing else was fusing it. Its exit condition was
    #  already met; the entry was outliving its red.)
    # (b) EMIT defect — SR-627 proper. ltm4644 is a FOUR-unit symbol (quad
    #     regulator, one unit per channel). _assign_extra_units draws the extra
    #     units COINCIDENT with the primary and catalog.pin_local is unit-blind,
    #     so units that reuse the same local pin coordinates by design collapse
    #     onto one placement: 14 coordinate groups, 0 of them within a single
    #     unit, fusing GND + VIN1-4 + VOUT1-4 into one 72-pin node. Exit
    #     condition: units get their own placements and pin_local becomes
    #     unit-aware.
    #     UN-DESELECTED 2026-07-30 — that exit condition is met (SR-658): colliding
    #     units now get separate placements via `geometry.unit_world_offsets`, and
    #     `pin_world_position` applies the per-unit offset. This diagnosis was
    #     correct and complete; it named the fix before the fix existed.
    # --- legibility floor: THREE reds, declared 2026-08-01, ALL CLEARED by SR-786 ---
    # These hid for weeks because `tests/test_legibility_floor.py` is
    # @pytest.mark.slow AND was in NO gate-train tier — the canonical train never
    # ran it. SR-786 fixes both halves: the train gets a `floor` group (own process,
    # with the registry group's `-m "slow or not slow"` override, because the
    # default addopts otherwise collect ZERO of its 66 tests), and the three reds
    # are resolved. Measured on main@e89eb16f, 3 failed / 63 passed, 7m43s serial.
    #
    #   (1) no_regression[lmr33630] — the LETHAL inter_net_wire_crossing was a
    #       stale-FRAME artifact, exactly as SR-305's own correction predicted. The
    #       baseline baked combo `{}`; the selector ships
    #       {connection_aware_orient, pin_anchor}. Measured both: `{}` -> (1,0,0)
    #       one inter_net_wire_crossing; ship frame -> (0,0,1) one
    #       divider_as_floaters == the held baseline EXACTLY. Nothing was blessed
    #       — SR-305's held baseline is MET once the floor scores the emit the user
    #       actually receives (which is what the module docstring says it gates).
    #       Fix = re-frame the baseline entry's `combo`, counts untouched.
    #   (2) ratchet[crystal_load_caps]  (0,1,0) -> (0,0,0), frame already correct.
    #   (3) ratchet[tps546c25]  (2,5,0) -> (0,1,1). Also re-framed (baked `{}` vs
    #       shipped {decap_anchor}); at the stale frame it measures (1,1,1), so
    #       re-recording there would have enshrined a LETHAL wire_over_pin_stub
    #       the shipped artifact does not carry.
    #   All three are ratchet-DOWN-or-held in every tier; renders eyeballed under
    #   kicad_mcp/renders/schematic/2026-08-05/786-floor-rerecord/.
    #
    # RESOLVED (SR-878, 2026-08-19): the frame can no longer drift — the floor now
    # DERIVES each fixture's combo from `<fx>.combo.json` at test time and the
    # baseline stores counts only; the full 33-fixture re-record was measured
    # from the gate at the shipped frame (22 entries were mis-framed by then).
    #
    # The 2026-08-15 no_regression[lmr33630] entry (SR-961) came off the ledger in
    # the same sweep: its exit condition ("re-record from this gate inside SR-878's
    # sweep") was OVERTAKEN on main — the post-SR-845 collateral it declared
    # ({crossing 1, wtopb 2}, arrived with 1940f49a / PR SR-911) is GONE at the
    # shipped frame ({connection_aware_orient, pin_anchor}), which measures
    # {divider_as_floaters: 1} == the held baseline exactly, so the gate is green
    # with NO re-record and nothing blessed. (SR-877's diag-frame residual is
    # separate and still open — the floor's ship-frame gate never saw it.)

    # --- the selection-golden gate: 4 reds this ledger never covered (SR-941) ---
    #
    # Epic SR-815 drove this file 50 -> 6 while tracking only two of the three
    # gates that read the per-fixture goldens. The third —
    # `test_selection_golden_slow` (emit_AUTO() == <fx>.canon.sch) — had NO
    # entry of any kind, so "6 declared entries" was really 6 declared plus 4
    # undeclared. Corpus sweep on clean main@2c7d05c9 (2026-08-09, 3 h 28 m):
    # 4 failed / 96 passed, none of the four in this file.
    #
    # RE-MEASURED cold, one process per fixture, on main@e614bad8 — i.e. after
    # SR-911/SR-921 landed SR-710 criterion-2 fixes on lmr33630/tps59124, so these are
    # not the 08-09 numbers restated:
    #
    #   bjt_current_mirror    FAIL   3.3 s  combo STABLE, geometry differs
    #                                       -> SR-692. Same cause as its declared
    #                                       emit-gate entry above: the
    #                                       glue._run_once guard scores with a
    #                                       pin-text model that posits labels
    #                                       Device:Q_NPN never draws, and reverts
    #                                       a strict improvement. canon.sch
    #                                       already holds the good sheet.
    #   opamp_differentiator  FAIL   9.2 s  COMBO CHANGED {connection_aware_orient,
    #                                       port_labels} -> {port_labels}
    #                                       -> SR-897. The recorded orient is the
    #                                       fossil `_orient_trigger` can no
    #                                       longer reach; SR-919's rung was
    #                                       reverted (SR-924) because its blast
    #                                       radius was never censused.
    #   signal_chain_3block   FAIL  19.3 s  COMBO CHANGED {align_decaps,
    #                                       decap_anchor, decap_power_hop} ->
    #                                       {align_decaps, decap_power_hop}
    #                                       -> SR-923/SR-927. Identical shape to its
    #                                       declared registry red.
    #   tps59124              FAIL 2h11m   COMBO CHANGED {connection_aware_orient,
    #                                       coupled_mirror, pin_anchor,
    #                                       port_labels} -> {connection_aware_orient}
    #                                       — THREE levers dropped -> SR-927. ⚠ Not
    #                                       bisected here: SR-911/SR-921 both landed
    #                                       criterion-2 fixes on this fixture and
    #                                       SR-594/SR-916 moved the seed tie-break, so
    #                                       attribute before calling it drift.
    #                                       Its emit gate is GREEN at the recorded
    #                                       combo (see GOLDEN_GATE_GREEN), i.e.
    #                                       canon.sch is a sheet production no
    #                                       longer emits — SR-755's "green gate on a
    #                                       sheet nobody ships", restated.
    #                                       ⚠ COST: 2 h 11 m for this ONE fixture
    #                                       (the SR-801 N^3 auto-select on a 4-rail
    #                                       PMIC). Budget it; do not re-sweep it
    #                                       casually.
    #
    # RE-MEASURED AGAIN at main@2fb35a89, because SR-922 (the mcr lever's decline
    # judged on the final emit frame) merged between the run above and this one
    # and a lever-decision change can reorder the selector. All four are still
    # red and tps59124's combo shape is unchanged; the box was quieter, so the
    # timings are the honest floor rather than the loaded ones:
    #   bjt_current_mirror 1.2 s · opamp_differentiator 2.8 s ·
    #   signal_chain_3block 8.4 s · tps59124 1 h 03 m 50 s.
    # ⚠ That re-run is the point: SR-922 DID flip lmr33630 (see GOLDEN_GATE_GREEN)
    # and there is no way to know which fixtures moved without re-measuring.
    # Any verdict in this file older than the last selector-affecting merge is a
    # hypothesis, not a measurement.
    #
    # ⚠ Do NOT mirror this gate onto the registry lock or vice versa. They fail
    # INDEPENDENTLY and this ledger now carries one of each direction:
    # bjt_current_mirror is registry-GREEN (3.9 s pass, main@e614bad8) while red
    # here; lmr33630 and ltm4644 are declared registry reds measured GREEN here
    # (lmr33630's registry declaration since removed — its lock went green after
    # SR-922, making the fixture fully green with no grid rows; see SR-925 and the
    # STATIC_DESELECT un-declare note).
    # The full verdict grid is recorded in GOLDEN_GATE_GREEN below and asserted
    # by tests/test_ci_deselect_ledger.py::test_golden_gate_verdicts_are_reconciled,
    # so the next fixture that goes red on an unwatched gate cannot go undeclared.
    #
    # The FIXES stay on their own issues (SR-692 / SR-897 / SR-923+SR-927 / SR-925) —
    # every one is a selector-affecting product change needing reviewed
    # combo.json + canon.sch regens with renders. This block is only the honesty
    # half: an undeclared red makes every later measurement un-attributable,
    # which is SR-786 (a file in no tier) and SR-876/SR-904 (selectors matching zero
    # tests) restated on a third surface.
    #   (opamp_differentiator un-deselected here too, 2026-08-16 — SR-897's rung
    #    makes emit_auto() match the committed canon.sch again; measured 6.9 s.)
    #   (signal_chain_3block un-deselected here too, 2026-08-18 — SR-923's
    #    re-record makes the committed canon.sch the emit_auto() sheet again
    #    by construction: check_selection_golden wrote both files from the
    #    live selection in one pass.)
    #   (tps59124 un-deselected here too, 2026-08-23 — SR-920's adjudicated
    #    re-record, same one-pass check_selection_golden mechanics; see the
    #    STATIC_DESELECT un-declare note above for the three-signal evidence.)

    # --- the two nightly `remainder` HANGS: not red, NO VERDICT AT ALL (SR-1084) -
    #
    # These two are a different species from every entry above. They do not
    # fail: they never *return*. Both park inside `pytest_runtest_protocol` for
    # > 2 h and are still running when the shard's 180-min cap kills the job, so
    # they emit neither PASS nor FAIL — the tier's whole verdict dies with them.
    #
    #   tests/test_rescue_fb_divider.py::…_never_made_worse[adp5052]   -> gw0
    #   tests/test_golden_selection_invariant.py::…reproduces_emit_auto -> gw1
    #
    # MEASURED, not inferred (SR-810's comment 5384525468, three nights of logs
    # diffed dispatched-vs-reported xdist node ids):
    #
    #   08-22 run 32562442557 job 97006013454   95 collected, last `[ 94%]`
    #                                           @ T+59 m, cancelled at 180
    #   08-21 run 32464274664 job 96717461045   same shape
    #   08-20 run 32349804439 job 96366281530   same shape
    #
    # The SAME TWO node ids are the diff on all three nights. `remainder` has
    # been `cancelled` on 08-16..08-22 — SEVEN consecutive nights. Both tests
    # are `@pytest.mark.slow`, so `nightly.yml` (`not slow`) and PR CI never run
    # them: they have produced ZERO verdicts since 08-16.
    #
    # ⚠ THE SR-1072 WATCHDOG CANNOT SEE THIS. `KICAD_MCP_EXIT_WATCHDOG_S` arms
    # `faulthandler.dump_traceback_later` in `pytest_sessionfinish`
    # (kicad_mcp/tests/conftest.py:341-354). Two workers stuck INSIDE a test
    # means `sessionfinish` is never reached — not on those workers, not on the
    # master, which is correctly waiting for them — so the watchdog never arms
    # and `SR-810: exit watchdog armed` never prints. Re-scoping that instrument
    # to per-test is SR-810's lane, deliberately NOT touched here.
    #
    # ⚠ `--dist=loadfile` MULTIPLIES the damage: `loadfile` pins a file to one
    # worker, so the remaining parametrizations of test_rescue_fb_divider.py
    # queued behind gw0 and were never dispatched at all. One hung test costs a
    # whole file.
    #
    # NOT SR-816 (PR SR-1043 `990ae642` is an ancestor of the 08-22 sha `1b245b2b`
    # and the shape did not move), NOT SR-940's expensive set (`adp5052` is not one
    # of tps59124 / mcu_decoupling_congestion / tps7h4012 — and tps7h4012, which
    # IS, finished on the same gw0 in 37 min just before), and cost is implausible
    # for the ceiling test: its own docstring pins tps65263 as "the smallest
    # over-ceiling fixture (31 parts, ~1 min/emit)" for a body that is three
    # emits, i.e. ~40x over on three separate nights.
    #
    # ⚠ AND IT DOES NOT HANG STANDING ALONE. Measured at declaration time on
    # this box, ONE test, ONE process, no xdist:
    #
    #   $ timeout 300 pytest -m "" -q \
    #       tests/test_golden_selection_invariant.py::test_emit_fixed_above_the_ceiling_reproduces_emit_auto
    #   1 passed in 154.19s (0:02:34)
    #
    # at f1951b0a (main + SR-1012's PCB-only work; `990ae642` / SR-816's per-candidate
    # pricing IS an ancestor, so this is the post-SR-1043 cost). 154 s standalone
    # vs > 2 h under `-n 4 --dist=loadfile` on the 9-repo-shared runner is a
    # 47x gap, which makes the hang an ENVIRONMENT/CONCURRENCY interaction, not
    # an intrinsic cost of the test body. So do NOT root-cause SR-1084 by staring
    # at the assertions: reproduce it under xdist, on a loaded box, or not at
    # all. (The `[adp5052]` half was deliberately NOT probed the same way — the
    # point of this entry is that nobody has 2 h to spend finding out.)
    #
    # ⚠ THIS LEDGER ALONE DOES NOT UNBLOCK THE SHARD. `nightly-heavy.yml` runs
    # UNSCOPED (see its header: "Runs UNSCOPED (no ci_deselect)"), so the same
    # two node ids are ALSO deselected inline on its `slow-regression` step,
    # alongside the `test_perf_baseline` entry that set that precedent. Both
    # halves come off together when SR-1084 is fixed — de-declaring here while the
    # workflow still skips them would read as green without ever running them.
    #
    # ✅ UN-DECLARED 2026-09-13 (SR-1599). Both halves removed together — this
    # entry and the inline `--deselect` on nightly-heavy.yml's `slow-regression`
    # step — because the test body was re-measured and carries no unbounded
    # work at all.
    #
    # SR-1084 declared the two node ids together as "the two nightly `remainder`
    # HANGS". Only ONE of them had a runaway: PR SR-1520 root-caused
    # `test_rescue_fb_divider.py::…[adp5052]` as a SR-708 CEILING BYPASS — it
    # called `select_lever_combo_registry` directly, so an over-ceiling fixture
    # got the full O(N²) sweep. Nothing in SR-1520 touched this half, which was
    # left deselected pointing at a CLOSED exit issue.
    #
    # Re-measured on current main (this box, load ~34 with 8 concurrent pytest
    # runs — i.e. a PESSIMISTIC arm, not a quiet one):
    #
    #   $ pytest -m "" -q tests/test_golden_selection_invariant.py::…emit_auto
    #   1 passed in 298.86s
    #
    # and broken down, which is the part that settles it:
    #
    #   select_combo   0.00 s  -> {}     # short-circuits ABOVE the ceiling (SR-826)
    #   emit_fixed   137.13 s
    #   emit_auto    121.15 s
    #   TOTAL        258.28 s            identical=True
    #
    # `select_combo` returns `{}` in zero time for an over-ceiling fixture —
    # `golden.select_combo` mirrors the SR-708 gate, so there is no sweep here to
    # run away. The body is two ordinary emits of a 31-part fixture, exactly
    # what the test's own docstring claims ("~1 min/emit"), and 258 s under heavy
    # contention is consistent with the 154 s this entry recorded at declaration
    # time on a quieter box.
    #
    # So the >2 h was the ENVIRONMENT, as this entry always said ("a 47x gap …
    # makes the hang an ENVIRONMENT/CONCURRENCY interaction, not an intrinsic
    # cost of the test body"), and the environment was a co-scheduled runaway on
    # a 9-repo-shared box. That runaway is now either fixed (SR-1520, the
    # `[adp5052]` half) or still deselected (the `[tps65263]` half, the THIRD
    # hang below), so it cannot starve this shard either way.
    #
    # ⚠ NOT confirmed by a completed `remainder` shard. SR-1599's exit asks for a
    # dispatched nightly-heavy showing both reporting; that lane runs for hours
    # and takes the whole box, and the box was already carrying 8 concurrent
    # pytest runs. If the next heavy night shows this parking again, re-declare
    # it HERE AND INLINE together and point the entry at SR-1599, not SR-1084.

    # --- the THIRD `remainder` hang: same test, a DIFFERENT parameter -------
    #
    # The entry above was written parameter-scoped because three nights of
    # dispatched-vs-reported node-id diffs named `[adp5052]` and nothing else.
    # That was the right reading of the evidence available then, and it is now
    # falsified: the pathology follows the TEST, not that parameter.
    #
    # This one was not found by diffing node ids. It was NAMED, by the per-test
    # watchdog `KICAD_MCP_TEST_WATCHDOG_S` that SR-810 added for exactly this —
    # "the watchdog names the NEXT one instead of letting it cost another seven
    # silent nights", as nightly-heavy.yml puts it. Its `FIRED` lines, read
    # across four consecutive `remainder` jobs:
    #
    #   09-03 run 33756376905 job 100651677333  [tps65263] >3600s, no verdict
    #   09-02 run 33630823759 job 100249526414  (shard consumed before it ran)
    #   09-01 run 33511741673 job  99868833407  [tps65263] >3600s, no verdict
    #   08-31 run 33411046341 job  99550396538  [tps65263] >3600s, no verdict
    #
    # Three of four nights — the same bar `[adp5052]` was declared on. All four
    # jobs ended `cancelled` at exactly 180 min.
    #
    # ⚠ WHY ONE HUNG PARAMETER COSTS SO MUCH MORE THAN ONE TEST. `--dist=
    # loadfile` makes a FILE the scheduling atom, so every parametrization of
    # test_rescue_fb_divider.py is pinned to the worker that is already stuck.
    # Reconstructed per-worker from the 09-03 log (97 results, 4 workers):
    # gw0 spent the ENTIRE 180-min cap inside that one file and returned
    # exactly ONE verdict — `test_tps7h4012_reaches_zero_through_the_rescue`
    # (since SR-3133 / SR-3138 `test_tps7h4012_rescue_adds_fb_divider`;
    # the same selection + ladder walk, 760 s alone on a quiet box 2026-12-01),
    # 70.1 worker-min, itself over the 3600 s watchdog — before parking in
    # `[tps65263]` for the remaining ~105 min.
    #
    # NOT the openEMS overlap (SR-1375): that removed
    # `test_antenna_gate.py` (83.3 worker-min, and the ONLY row that fired the
    # watchdog on all four nights) plus test_openems_744 (32.9) from this tier,
    # which is 116.2 of the 461.9 worker-min the shard managed on 09-03 — real,
    # already landed, and NOT sufficient: it frees worker-minutes, and this row
    # does not consume worker-minutes, it consumes a worker.
    #
    # DELIBERATELY NOT DESELECTED, though it also fires the watchdog:
    # test_golden_selection_invariant.py::…reproduces_emit_auto
    # [mcu_decoupling_congestion] (09-03, 09-02, 08-31). That fixture is in
    # SR-940's measured 25-51 min-per-test set and it RETURNS. Slow is not stuck,
    # and the ledger should not absorb a cost issue.
    #
    # EXIT: unchanged and shared with the entry above — root-cause the hang and
    # remove every half together. If a fourth node id appears, the parameter-
    # scoped reading is dead twice over and the whole test should go.

    # --- SR-1300 (found as item 3 of SR-1287) -----------------------------------
    # DECLARED, not hidden: the adp5052 genuine build really does drill holes
    # under the fab floor, and SR-1255/SR-1256's `hole_to_hole` rule is right to say
    # so. This entry exists only so the PR `test` job stops being red for a
    # defect that belongs to another lane — every PR opened against main
    # inherits it. SR-1287's other two reds are FIXED in the same commit as this
    # entry, so this is the last of the three.
    #
    # ⚠ SR-1287 reported this as a 2.4 um miss (`actual 0.4971` vs `min 0.4995`).
    # That was the FIRST of four violations. Dumping all four with geometry:
    #
    #   Via [PVIN1] (152.95, 97.31)-(153.22, 96.56)  d=0.7971  h2h 0.4971
    #   Via [GND]   (148.00, 99.56)-(148.75, 99.81)  d=0.7906  h2h 0.4906
    #   Via [GND]   (148.75, 99.81)-(149.00, 99.56)  d=0.3536  h2h 0.0536  <--
    #
    # Every pair is a DIAGONAL neighbour: the generators space vias on a
    # rectangular grid and check the AXIS pitch, while the DRC constraint is on
    # Euclidean centre-to-centre distance, so a grid legal along x and along y is
    # illegal on the diagonal by construction. And the third row is two 0.3 mm
    # drills 0.3536 mm apart -- 0.0536 mm of laminate where the floor is 0.5, ~9x
    # under, annuli overlapping. That is a scrapped panel, not a tolerance miss.
    #
    # These are `generate_inner_links` / `generate_wide_net_vias` vias, NOT the
    # thermal via field: `thermal_via_pitch_mm` (SR-1255) derives 0.8 mm correctly
    # and those two generators never route through it.
    #
    # EXIT: SR-1300 — give both generators the fab-derived pitch as a RADIAL
    # minimum, confirm the two passes de-duplicate against each other (the
    # 0.25/0.25 pair looks like they do not), and add a gate that asserts radial
    # separation over every drilled pair on a built board so the class cannot
    # come back per-generator. Then delete this entry.
    #
    # ✅ RESOLVED 2026-09-04 (SR-1387). SR-1300 is CLOSED — the generators got the
    # fab-derived radial minimum — and the entry outlived its defect. MEASURED
    # on main: `test_genuine_build_drc_clean` PASSES (509 s, 1 run). Entry
    # removed; the block above stays as the trail, per the SR-1310 precedent.

    # --- SR-1310 — RESOLVED, entry kept only as the trail -----------------------
    # Both gates now RUN and pass; the node ids below are gone. Recorded here
    # because the diagnosis is reusable and SR-1320 explicitly points at it.
    #
    # STALE GATE CALIBRATION, not a regression and NOT SR-1300's. Bisected to
    # `50120170` (SR-1230, PR SR-1266), both arms measured either side:
    #
    #   0a3c879e   RECIPE 70.3481 nH / 8.1937 mm2   BASELINE 120.5454 / 30.4312
    #   50120170   RECIPE 70.3481 nH / 8.1937 mm2   BASELINE  73.0172 /  7.2312
    #
    # The RECIPE arm is byte-identical. SR-1230 ("an un-annotated spec snaps its
    # bypass caps instead of packing a grid") improved the BASELINE by 39 % on
    # inductance and 76 % on area, so "recipe beats an un-annotated baseline by
    # >= 18 %" fell to 3.7 % with nothing degrading.
    #
    # FIX: both floors are now ABSOLUTE on the recipe arm (<= 73.9 nH,
    # <= 8.61 mm2 — the measured values plus 5 %), which is what "the cluster did
    # not loosen" actually means and is immune to the baseline improving. The
    # DIRECTION vs baseline is still asserted. A percentage-of-baseline floor is
    # the wrong instrument for a placement guard; that is the transferable half.
    #
    # 🚨 The other half was a PRODUCT finding, not a CI one, and is SR-1319: the
    # generic snapper packs a TIGHTER input loop than the hand-written tps25810
    # recipe (7.2312 vs 8.1937 mm2, ~13 %). Rather than deselect that gate, the
    # test PINS the inversion — when the recipe wins it fails, and says so.

    # --- SR-1320 --------------------------------------------------------------
    # UNDECLARED main reds, found by control while adjudicating PR SR-1305.
    # `origin/main @ 00f8eb2b`, clean worktree, no branch applied:
    #
    #   FAILED test_force_path_return_vias::test_one_call_force_loop_is_drc_clean_and_beats_baseline
    #   FAILED test_recipe_grader::test_anti_goodhart_recipe_beats_baseline
    #   FAILED test_split_cap_roles_by_value::test_library_recipes_do_not_opt_in
    #   3 failed, 2 passed in 1612.34s
    #
    # They are already blocking VERIFIED work: PR SR-1278 is red for two of these
    # plus SR-1310's pair, with nothing of its own failing.
    #
    # ⚠ Two are "beats baseline" RATIO gates — the same shape as SR-1310, which
    # turned out to be stale CALIBRATION, not regression: SR-1230 (`50120170`,
    # PR SR-1266) left the recipe arm byte-identical and improved the BASELINE by
    # 39 % inductance / 76 % area, so the ratio collapsed with nothing
    # degrading. Measure BOTH arms either side of the mover before diagnosing,
    # and start the bisect at SR-1230 — it made un-annotated builds much better,
    # which collapses any "recipe beats an un-annotated baseline" gate.
    #
    # `test_library_recipes_do_not_opt_in` is a different shape; own look.
    #
    # EXIT: SR-1320 — bisect each (the SR-1310 pair ran ~71 s per commit, so this is
    # cheap), decide regression vs calibration on the two-arm measurement, then
    # delete these.
    #
    # ✅ TWO OF THE THREE RESOLVED 2026-09-04 (SR-1387), and the note above called
    # it: both "beats baseline" RATIO gates were stale CALIBRATION, not
    # regression. MEASURED on main, repeated because a ratio gate sitting near
    # its threshold can pass once by luck:
    #
    #   test_anti_goodhart_recipe_beats_baseline   PASS 4/4  53.5/55.8/70.7/70.6 s
    #   test_one_call_force_loop_...beats_baseline PASS 3/3  179.4/200.0/178.7 s
    #
    # `test_library_recipes_do_not_opt_in` — flagged above as "a different
    # shape; own look" — still FAILED, so it stayed. The prediction held on all
    # three.
    #
    # ✅ THE THIRD RESOLVED 2026-09-06 (SR-1436), and it was neither regression
    # nor calibration: the assertion "no library recipe opts into
    # split_cap_roles_by_value" was a SNAPSHOT of the state when SR-1226 landed,
    # and could only ever be true once. Two recipes have since been ADDED with
    # the flag already set — `tps62130` (c121a237, SR-1232, justified in the
    # commit with placement_mean 0.820) and `tlv757p` (5908cc2f, SR-1312, no
    # recorded rationale). The guard fired correctly; its premise expired. It
    # is now `test_only_the_declared_library_recipes_opt_in`, an allow-list, so
    # a THIRD enrolment still fails. Entry deleted; the tlv757p
    # recipe-correctness question stays open on SR-1436.

    # ✅ SR-1522 RESOLVED 2026-10-04 — three tps546c23 placement gates had been
    # red since SR-1463 corrected the LQFN-40_RVF land (0.6 mm) and the board
    # re-basined. The re-snaps now take the closest FEASIBLE seat instead of
    # the one seat their single search direction offered: input caps search
    # both outward normals of a corner VIN pin and slide the row along the edge
    # (C1 6.24 → 2.77 mm; 8/8 nuisance members < 5.0, was 4/8), and pull-ups
    # fall back to per-part seats when the whole stack has no window. Reserving
    # the corridor BEFORE legalize/refine was tried first and dropped, because
    # it regressed lmr33630 / tps546c25 / lt8640. The R8 and boot-cap keep-out
    # gates were numbers fitted to one basin, so they now assert the property:
    # R8 at its closest clear seat, and the C5 BOOT/SW hop not walled by the
    # keep-out (with a placer-independent control for the clip). Entries
    # deleted.

    # (SR-2470 / SR-2481 — tps546c25's registry + selection rows, declared
    #  2026-11-08 when the SR-126 guard, judging against {} as rescued, refused
    #  its recorded pick for a fallback worse under the ink lens (HARD 5 -> 7,
    #  judge prefers the recorded sheet both orders). DELETED 2026-11-09: SR-2481
    #  makes the guard's fallback no worse than the pick on the ink lens, and
    #  both rows pass again (1:34 on the PR head).)

    # The four root-caused nightly-heavy reds of 10-29 (SR-2293) came off with
    # their fixes: SR-2277 bbox, SR-2287 return_path, SR-2292 744 meander, SR-2291
    # solar-hier (budget, not a deselect). Entries deleted.

    # (SR-3634 / SR-3638 declared 2026-12-12 — two reds on main that block every
    #  PR's fast suite, reproduced on clean origin/main c6e26b2a8 (KiCad 10.0.0).
    #  Main's own fast-suite runs had been cancelled by back-to-back merges, so
    #  neither was caught when it landed. Entries deleted with their fixes,
#  SR-3634 in PR SR-3648 and SR-3638 in PR SR-3649.)
]

# Quarantine for tests that are intermittent rather than deterministically red.
# Kept separate from STATIC_DESELECT so a flake is easy to re-enable / run
# serially once its intermittency is chased down.
#
# (test_solar_rerun_gerber_content_stable_modulo_timestamps un-deselected
#  2026-08-05 — SR-873 MEASURED it instead of re-asserting the old guess. The
#  entry read "front-copper (F_Cu.gtl) intermittently drifts when KiCad's export
#  races the loaded box"; the race framing was wrong. Rate is 7/20 export pairs
#  on an idle box, always and only F_Cu.gtl, and EVERY differing line falls
#  inside a G36…G37 filled-region block (624 in / 0 out on the sampled pair).
#  Cause is `kicad-cli --check-zones`, which refills the pours at plot time:
#  KiCad's filler is not bit-reproducible, so back-to-back exports of the same
#  unchanged board pick different pour vertices. Dropping --check-zones is 0/5 —
#  but it is load-bearing (a board whose zones were never materialised in an
#  editor would ship bare copper), so the fix is in the test: compare everything
#  OUTSIDE the region blocks byte-for-byte, plus assert the pour block COUNT is
#  stable and non-zero. Nothing is muted — a lost pour, a moved track, a changed
#  aperture all still fail.)
#
# (SR-871 — test_openems_region.py::test_region_crop_resizes_cavity_to_closed_form
#  was a candidate here and is deliberately NOT listed. A deselect applies at
#  whatever head runs, so quarantining it in the same commit as its fix would
#  hide the only evidence the fix works. The flake window is a ~0.9 s band of
#  solve duration reachable only on an IDLE box — i.e. exactly the nightly, and
#  never a loaded dev box, where 34 repeats never entered it. Deselecting would
#  mean never learning. If it flakes post-fix, that is a new finding: file it.)
FLAKY_DESELECT: list[str] = []

# --- the golden-gate verdict grid (SR-941) -------------------------------------
# Three gates read the SAME two per-fixture artifacts — `<fx>.canon.sch` and
# `<fx>.combo.json` — through three different frames, and they fail
# INDEPENDENTLY:
#
#   emit_fast   emit_fixed(recorded combo) == canon   (fast tier, every PR)
#   selection   emit_auto()                == canon   (@slow, nightly-heavy)
#   registry    production pick            == recorded combo   (@slow)
#
# Declaring one says nothing about the other two, which is exactly how SR-941's
# four selection-golden reds sat undeclared through an epic that took this file
# from 50 entries to 6. So every fixture named anywhere above owes a verdict on
# all three gates: a STATIC_DESELECT entry (declared red) or a row here
# (measured green, with the measurement). Enforced by
# tests/test_ci_deselect_ledger.py::test_golden_gate_verdicts_are_reconciled.
GOLDEN_GATES = {
    "emit_fast": "tests/test_golden_harness.py::test_emit_golden_fast[{fx}]",
    "selection": "tests/test_golden_harness.py::test_selection_golden_slow[{fx}]",
    "registry": "tests/test_sch_gd_registry.py::test_registry_selects_recorded_combo[{fx}]",
}

# (gate, fixture) -> the measurement that says it is green. Keep the sha: a
# verdict without the head it was taken at is the stale-ledger failure mode this
# file has paid for twice.
GOLDEN_GATE_GREEN: dict[tuple[str, str], str] = {
    # (bjt_current_mirror's row deleted 2026-08-14 with its two declarations —
    #  SR-692 landed and the fixture is green on all three gates, so a verdict row
    #  here would be dead bookkeeping. test_golden_gate_green_entries_are_live
    #  caught this omission on the very change that retired the entries, which is
    #  the reconciliation guard working as intended.)
    # One `test_emit_golden_fast` run over all six ledger-named fixtures,
    # main@e614bad8: 1 failed (bjt_current_mirror, declared above) / 5 passed /
    # 94 deselected, 54 m 27 s wall on a box at load ~50. The five below are
    # that run's passes. They are declared red on the registry lock and/or the
    # selection gate and GREEN here, which is the expected shape: a pick that
    # drifted from its recorded combo leaves emit_fixed(recorded) == canon
    # untouched. That is SR-742's lesson stated as a ledger invariant — the fast
    # gate cannot see selection drift, so its green is not evidence for the
    # other two gates.
    # (signal_chain_3block's row DELETED 2026-08-18 — SR-923 closed by the
    #  reviewed combo+canon re-record; the fixture is fully green on all three
    #  gates, so the reconciliation contract wants no verdict row. The
    #  adjudication record lives on the STATIC_DESELECT un-declare note.)
    # (tps59124's emit_fast row DELETED 2026-08-19 — SR-954's placement fix
    #  moved the emit under its STALE recorded combo, so the gate went red and
    #  was DECLARED alongside its registry + selection entries (one root
    #  cause: the un-adjudicated drift). 2026-08-23: the SR-920 adjudication ran
    #  and ALL THREE declarations came off with the reviewed re-record — the
    #  fixture is fully green on all three gates, so the reconciliation
    #  contract wants no rows here. Evidence on the STATIC_DESELECT un-declare
    #  note and on SR-920.)
    # (lmr33630's three rows DELETED 2026-08-13 — SR-925 closed and its stale
    #  registry declaration removed above, so the fixture is fully green and the
    #  reconciliation contract wants no verdicts here. The measurement history —
    #  three selection states in five days, the SR-922 flip, netlist-GREEN at the
    #  re-adopted pick — lives on the un-declare note in STATIC_DESELECT and on
    #  SR-925. The floor red it surfaced is SR-961, a non-golden gate.)
    # (ltm4644's two rows DELETED 2026-08-18 — SR-863 closed by exactly the move
    #  its own "selection" row predicted: "re-recording combo.json alone clears
    #  it." The byte-compare was re-run at abe502bd before the re-record
    #  (emit_fixed under BOTH combos sha add8532be4eb04a5) and the registry
    #  lock re-measured GREEN post-regen (5 m 05 s). History lives on the
    #  STATIC_DESELECT un-declare note above and on SR-863.)
    # (tps546c25's emit_fast note DELETED 2026-11-09 with its SR-2470 rows: SR-2481
    #  cleared them, so the fixture is fully green.)
}


def _missing_golden_fixtures() -> list[str]:
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    # SR-620: resolve the goldens dir from the golden module, NOT from CWD. This
    # used to be ``Path("tests/goldens/sch_gd_emit")``, which silently matched
    # nothing whenever the process was not sitting in ``kicad_mcp/`` — every
    # fixture then read as "golden missing" and the whole corpus got deselected,
    # with no error and a green run. It only surfaced because the ledger's own
    # duplicate-id check tripped when a co-scheduled xdist test chdir'd (438
    # node ids emitted instead of 63). gh.GOLDEN_DIR is anchored on
    # ``Path(__file__).resolve()``, so it is CWD-independent.
    have = {p.name.split(".canon")[0] for p in gh.GOLDEN_DIR.glob("*.canon.sch")}
    return [fx for fx in gh.list_fixtures() if fx not in have]


# --- KiCad-version drift ------------------------------------------------------
# Red under KiCad 10.0.8 (the release the KiCad PPA ships, which the hosted
# runners install), green under the 10.0.0 that the self-hosted gate pins.
# Measured 2026-12-10: the same ids fail on private main in a clean
# ubuntu:24.04 + PPA container and pass on the 10.0.0 box. Emitted only when
# kicad-cli reports a version other than KICAD_PINNED, so the pinned gate still
# runs them. Each one is a real finding against current KiCad; remove its entry
# when it is fixed.
KICAD_PINNED = "10.0.0"
KICAD_DRIFT_DESELECT: dict[str, str] = {
    "tests/test_antenna_keepout_stale_fill_3224.py::test_asset_tag_saved_board_is_drc_clean_without_a_refill":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_bga_layers_routed_2995.py::test_a_routed_lfbga100_closes_every_field_net_on_the_two_layers_estimated":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_bga_layers_routed_3014.py::test_every_bga216_signal_leaves_the_field_on_two_layers":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_bga_layers_routed_3014.py::test_the_best_two_layer_board_is_one_off_field_leg_short":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_check_placement_1892.py::test_agent_board_is_legal_under_kicad_drc":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_check_placement_1892.py::test_drc_agrees_and_is_not_repeated":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_corpus_reference_drc.py::test_reference_board_matches_its_declared_drc_state[lt8640s/good_placement]":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_golden_harness.py::test_emit_golden_fast[tl431_shunt_ref]":
        "stock kicad-symbols TL431DBZ gained a polyline",
    "tests/test_golden_harness.py::test_selection_golden_slow[tl431_shunt_ref]":
        "stock kicad-symbols TL431DBZ gained a polyline",
    "tests/test_kicad_builtin_derived_3093.py::test_kicad_loads_it_and_draws_the_same":
        "kicad-cli sym export svg on a derived library",
    "tests/test_mask_openings_3150.py::test_the_openings_are_the_apertures_of_kicads_own_mask_gerber":
        "KiCad's mask gerber apertures differ",
    "tests/test_openems_3396_counterpoise_inset.py::test_the_emitted_board_is_drc_clean_stored_and_refilled[bare]":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_openems_3396_counterpoise_inset.py::test_the_emitted_board_is_drc_clean_stored_and_refilled[lumped_match]":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_openems_3396_counterpoise_inset.py::test_the_pre_fix_emission_is_the_control":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_outline_fit_1899.py::test_rp2040_min_64_by_36_has_no_pre_routing_drc_error":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_pin_order_1917.py::test_build_project_reports_the_arrangement_and_is_drc_clean":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_planted_defects_2542.py::test_manifest_drc_matches_a_remeasure[daq_node-signal_on_plane__4_tracks]":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_planted_defects_2542.py::test_manifest_drc_matches_a_remeasure[rp2040_min-power_narrowed__one_net]":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
    "tests/test_rail_value_slot_2387.py::test_no_rail_name_touches_other_text_or_a_no_connect[flasher_astable]":
        "sch export svg text extents",
    "tests/test_rename_power_net_2659.py::test_custom_rail_and_ground_round_trip":
        "netlist pin count 60 vs 61",
    "tests/test_usb_c_16p_land_3051.py::test_a_board_with_real_usb_nets_has_no_short[16P]":
        "new DRC verdict (hole_clearance / items_not_allowed / remeasure)",
}


def kicad_cli_version() -> str | None:
    try:
        out = subprocess.run(["kicad-cli", "version"], capture_output=True,
                             text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() or None


def kicad_drift_applies() -> bool:
    v = kicad_cli_version()
    return v is not None and v != KICAD_PINNED


def emitted_node_ids(drift: bool | None = None) -> list[str]:
    """Every node id this ledger actually emits a ``--deselect`` for.

    The static + flaky entries verbatim, plus the dynamic golden-gap ids
    (``<test>[<fixture>]`` for each fixture whose baseline is not committed).
    ``main`` prints these; the staleness gate below proves each one still binds.
    """
    nodes = list(STATIC_DESELECT) + list(FLAKY_DESELECT)
    if kicad_drift_applies() if drift is None else drift:
        nodes += [n for n in KICAD_DRIFT_DESELECT if n not in nodes]
    for fx in _missing_golden_fixtures():
        nodes.extend(f"{t}[{fx}]" for t in GOLDEN_GAP_TESTS)
    return nodes


# --- staleness gate (SR-1116) ---------------------------------------------------
# ``pytest --deselect <nodeid>`` naming an id that does NOT collect is a SILENT
# no-op: no error, no warning, no non-zero exit. So a rename, a deleted test, or
# a changed parametrization id turns a live declaration into dead weight — and,
# worse, quietly re-enables a test the ledger believes is muted. SR-1086's two
# entries exist to stop the nightly ``remainder`` shard hanging; if ``[adp5052]``
# is ever renamed the deselect evaporates and the shard silently starts hanging
# again, which is exactly the no-verdict failure SR-1084 was filed for.
#
# The old self-test only checked that each entry's FILE existed, which cannot see
# any of that. This proves the whole id resolves, by collecting it.
#
# Cost: ONE ``pytest --collect-only`` over just the files the ledger names (5-7
# files today, ~540 node ids), ~1.5-2.5 s wall. It is proportional to the LEDGER,
# not to the suite — collecting all of ``tests/`` would be ~40x that — and it
# executes nothing.

_COLLECT_TIMEOUT_S = 300

# A nested pytest must not inherit the outer run's flags. `PYTEST_ADDOPTS` is the
# dangerous one: a gate-train / CI parent that exports `--deselect …` there would
# make the very entries under test collect as "missing" and the gate would report
# the ledger stale against itself. `-p no:cacheprovider` keeps it from writing a
# cache dir into the tree.
_ENV_STRIP = ("PYTEST_ADDOPTS", "PYTEST_CURRENT_TEST", "PYTEST_XDIST_WORKER",
              "PYTEST_XDIST_WORKER_COUNT", "PYTEST_XDIST_TESTRUNUID")

_ERR_RE = re.compile(r"ERROR collecting (\S+)")
_ERR_BANNER_RE = re.compile(r"^=+ ERRORS =+$")


def package_dir() -> Path:
    """``kicad_mcp/`` — pytest's rootdir, so collected ids read ``tests/…``."""
    return Path(__file__).resolve().parents[1] / "kicad_mcp"


def collect_node_ids(
    files: list[str], *, python: str | None = None, timeout: int = _COLLECT_TIMEOUT_S,
) -> tuple[set[str], dict[str, str], str]:
    """Collect ``files``; return ``(node ids, {file: error}, diagnostic tail)``.

    ``-m ""`` is mandatory, not cosmetic: ``addopts`` carries
    ``-m 'not … and not slow …'``, marker filtering happens DURING collection,
    and several ledger entries are ``@slow``. Without it every slow entry reads
    as stale. A CLI ``-m`` replaces the one in ``addopts``.

    ``--continue-on-collection-errors`` is what separates the two failure modes:
    without it one un-importable file interrupts the whole collection and every
    other entry would be misreported as stale. With it we get the collected set
    AND the per-file errors from one pass.
    """
    files = sorted(set(files))
    # A path pytest cannot find makes it exit 4 having collected NOTHING, which
    # would mark every OTHER ledger file unprovable too. Hold those back and
    # report them precisely (test_every_entry_points_at_a_file_that_exists is the
    # dedicated gate for this case).
    root = package_dir()
    gone = {f: "file does not exist" for f in files if not (root / f).exists()}
    files = [f for f in files if f not in gone]
    if not files:
        return set(), gone, "\n".join(f"{f}: {why}" for f, why in gone.items())
    env = {k: v for k, v in os.environ.items() if k not in _ENV_STRIP}
    cmd = [
        python or sys.executable, "-m", "pytest", "--collect-only", "-q",
        "-m", "", "--continue-on-collection-errors",
        "-p", "no:cacheprovider", "-p", "no:randomly", "-p", "no:xdist",
        *files,
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=package_dir(), env=env, capture_output=True, text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:  # pragma: no cover - hang path
        # .stdout/.stderr come back as BYTES here even with text=True.
        def _dec(b: object) -> str:
            return b.decode("utf-8", "replace") if isinstance(b, bytes) else str(b or "")
        raise RuntimeError(
            f"collection of {files} timed out after {timeout}s — a ledger-named "
            f"file hangs at IMPORT time:\n{_dec(exc.stdout)}\n{_dec(exc.stderr)}"
        ) from exc
    out = proc.stdout + proc.stderr
    if "No module named pytest" in out:
        raise RuntimeError(
            f"{python or sys.executable} cannot import pytest, so nothing can be "
            f"collected and every entry would read as stale. Run this with the "
            f"project venv: kicad_mcp/.venv/bin/python .github/ci_deselect.py --verify")
    collected = {
        line.strip() for line in proc.stdout.splitlines()
        if "::" in line and line.startswith("tests/")
    }
    # Keep only the diagnostic tail. The full ``--collect-only`` listing is ~540
    # lines of node ids; pasting that into an assertion message buries the one
    # traceback the reader needs.
    lines = out.splitlines()
    start = next((i for i, ln in enumerate(lines) if _ERR_BANNER_RE.match(ln)), None)
    if start is None:
        tail = "\n".join(lines[-40:]) if proc.returncode not in (0, 5) else ""
    else:
        tail = "\n".join(lines[start:])
    errors: dict[str, str] = dict(gone)
    if gone:
        tail = "\n".join(f"{f}: {why}" for f, why in gone.items()) + ("\n" + tail if tail else "")
    for path in _ERR_RE.findall(out):
        errors[path] = tail
    # Belt and braces: a file that yielded nothing on a non-zero run is unusable
    # evidence even if pytest phrased the failure some other way.
    if proc.returncode not in (0, 5):
        for f in files:
            if f not in errors and not any(n.startswith(f + "::") for n in collected):
                errors[f] = tail
    return collected, errors, tail


def verify(python: str | None = None) -> dict[str, object]:
    """Prove every ledger entry still resolves to a collectable node id.

    Returns a report dict. ``stale`` is the finding that matters: an entry whose
    id is not in the collected set, i.e. a ``--deselect`` that does nothing.
    ``errored_files`` is kept SEPARATE — an un-importable file means we could not
    prove anything about its entries, which is a different (and equally loud)
    problem from a stale id, and calling it "stale" would send the next reader
    off to delete a live declaration.
    """
    nodes = emitted_node_ids(drift=True)   # bind whatever the local KiCad is
    # The bare templates are checked too. They are how the dynamic golden-gap ids
    # and the SR-941 verdict grid are BUILT, so a rename there breaks every id they
    # generate — including on a checkout where no fixture is currently missing a
    # baseline and the expanded set is empty.
    templates = sorted(
        set(GOLDEN_GAP_TESTS) | {t.split("[", 1)[0] for t in GOLDEN_GATES.values()}
    )
    files = [n.split("::", 1)[0] for n in nodes] + [t.split("::", 1)[0] for t in templates]
    started = time.monotonic()
    collected, errors, error_report = collect_node_ids(files, python=python)
    wall = time.monotonic() - started

    stale = [n for n in nodes if n not in collected and n.split("::", 1)[0] not in errors]
    # A stale id is almost always a rename or a re-parametrization, so the useful
    # thing to print is the near-misses from the SAME file — not 541 lines of raw
    # collection output, which buries the finding it is supposed to deliver.
    near: dict[str, list[str]] = {}
    for nid in stale:
        same_file = [c for c in collected if c.startswith(nid.split("::", 1)[0] + "::")]
        near[nid] = difflib.get_close_matches(nid, same_file, n=3, cutoff=0.5)
    parametrized = {n.split("[", 1)[0] for n in collected if "[" in n}
    unparametrized = [
        t for t in templates
        if t not in parametrized and t.split("::", 1)[0] not in errors
    ]
    return {
        "checked": len(nodes),
        "templates": len(templates),
        "collected": len(collected),
        "stale": stale,
        "near_misses": near,
        "unparametrized_templates": unparametrized,
        "errored_files": sorted(errors),
        "error_report": error_report,
        "wall_s": round(wall, 2),
    }


def main(argv: list[str] | None = None) -> int:
    # Default to NO args, not to sys.argv: `main()` is also called in-process by
    # tests/test_ci_deselect_ledger.py, where sys.argv is the OUTER pytest's
    # command line and would be read as garbage flags. __main__ passes sys.argv.
    argv = list(argv or ())
    if argv and argv != ["--verify"]:
        sys.stderr.write(f"usage: {Path(__file__).name} [--verify]\n")
        return 2
    if argv == ["--verify"]:
        report = verify()
        print(
            f"checked {report['checked']} node ids + {report['templates']} templates "
            f"against {report['collected']} collected ids in {report['wall_s']}s"
        )
        ok = True
        for key, label in (
            ("stale", "STALE (deselect is a silent no-op — delete or fix the entry)"),
            ("unparametrized_templates", "TEMPLATE no longer parametrized"),
            ("errored_files", "FILE failed to collect (entries unprovable)"),
        ):
            if report[key]:
                ok = False
                print(f"{label}:")
                for item in report[key]:  # type: ignore[union-attr]
                    print(f"  {item}")
                    for hint in report["near_misses"].get(item, ()):  # type: ignore[union-attr]
                        print(f"      did you mean: {hint}")
        if not ok:
            if report["errored_files"]:
                print(report["error_report"])
            return 1
        print("every ledger entry still binds")
        return 0
    nodes = emitted_node_ids()
    sys.stdout.write(" ".join(f"--deselect {n}" for n in nodes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
