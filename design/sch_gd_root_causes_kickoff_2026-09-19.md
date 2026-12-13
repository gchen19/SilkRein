# sch_gd root causes (epic SR-1640) — kickoff, 2026-09-19

Successor to `design/sch_gd_vlm_kickoff_2026-09-12.md` for the "why is the output still
miserable" arc. Between 2026-09-14 and 2026-09-17 one session reviewed the writer, filed
epic **SR-1640** with six root-cause children, and then built and **measured** five of the
lanes. Every lane ended as a DRAFT PR with a verdict on its issue. Nothing is merged.

The review itself is `design/sch_gd_root_causes_review_2026-09-14.md`. The per-fixture
census files every table below cites are committed under
`design/data/sch_gd_root_causes_2026-09/` (the session scratchpad they came from is gone).

Base for all five branches was `origin/main` @ `7bb620d6`. **Refreshed 2026-09-26: all six
PRs are now rebased, GREEN and still unmerged.** Main is `7509d983`. Every lex number in §1
and §2 predates SR-1659/SR-1660/SR-1679/SR-1689/SR-1694/SR-1701/SR-1429/SR-1692, so treat them as the
verdict's evidence at the time, not as today's corpus.

---

## 0. Read this before anything else

| # | what | state (verified 2026-09-26) |
|---|---|---|
| SR-1640 | epic | OPEN, carries one verdict comment per lane |
| SR-1651 ERC | draft PR **SR-1653** @ `69c2b1b4` | **GREEN, incl. a FULL gate train** (main 1071 / floor 66 / legacy 220 / scaffold 250 / registry 109). Merge this one first. |
| SR-1705 ruler | draft PR **SR-1707** @ `9bbb5f39` | GREEN; fast train red only on the 3 values it then re-recorded. Filed 09-21 out of SR-1651. |
| SR-1636 router | draft PR **SR-1641** @ `fc0fe0e6` | GREEN (all CI + smoke tier); one commit, maze code moved to `maze_router.py` |
| SR-1637 catalog | draft PR **SR-1650** @ `529d55ba` | GREEN (all CI + smoke tier) |
| SR-1638 pipeline | draft PR **SR-1652** @ `b2990d3d` | GREEN (all CI + smoke tier); restacked on `fc0fe0e6` + `529d55ba` |
| SR-1634 objective | draft PR **SR-1654** @ `0d17994f` | GREEN (smoke tier); **wants a full train** — it touches the selector and only SR-1653 has had one |
| SR-1635 placement | — | **still not started**; the biggest unowned cause |
| SR-1639 hand references | — | CLOSED 2026-09-20 by SR-1700 (ca07041b): 45 % of the hand refs' LETHALs were the ruler, not the drawing |

**Merge order** (avoids rework): **SR-1653 → SR-1707** (rebase onto it; both touch tps25810 +
tps61235) **→ SR-1641 → SR-1650 → SR-1652** (rebase to drop its 4 stacked commits); SR-1654 anywhere.
SR-1653 is 5 behind main, the rest 11.

**🚨 Task zero — RESOLVED 2026-09-21/23.** All five drafts were red; all five are green now.
What it actually was, and the reusable lessons:

* **`lint`** was the CI **ruff** ratchet ("Ratchet (this branch may not ADD findings)"), never
  mypy: SR-1654 +3, SR-1653 +3, SR-1650 +23, SR-1641 +25, SR-1652 ≈ +40 plus `NEW RULE PERF402`. All
  fixed in code, never with `--update`. **`gh run view --log` returns nothing from this box;
  `gh api repos/{owner}/{repo}/actions/jobs/<job-id>/logs` does.**
* **`test`/`smoke` on SR-1641 / SR-1650 / SR-1652** was inherited from main at CI time (both goldens
  moved by SR-1659); the rebase cleared it, as predicted.
* **The size ratchet** (SR-1677, `FUNCTION_TOLERANCE = 0`) blocked the four lanes that added
  lines inside `_run_once`. Each moved its additions into a module-level helper, and every one
  of them came out with `_run_once` **shorter** than main. The ratchet did its job.
* **SR-1653's reds were two real defects**, not just the golden regen — see §2.

Do not trust any lex number below without re-measuring after a rebase — the scorer moves in
hours (`SR-1547`/`SR-1552` re-priced the corpus mid-arc).

---

## 1. The corrected baseline

Corpus = 101 routine fixtures at their recorded `*.combo.json`, production lens, on `7bb620d6`.

| measure | value | file |
|---|---|---|
| production lex L/H/S/C | **16 / 41 / 479–494 / 535–541** | `census.jsonl`, `ab_census.jsonl` |
| fixtures with an ERC **error**, golden serializer | **9** | `erc_ship_census.jsonl` |
| fixtures with an ERC **error**, ship serializer (`gd_bridge`) | **5** | same |
| ICs drawn as `Connector_Generic` strips | 48 of 120 `U` refs, 41 fixtures | review §2D |
| hand references under the production ruler | 162 L / 108 H over 42 refs — **superseded by SR-1700** (`tests/goldens/hand_reference_scores.json`) | review §2F |
| auto-select cost vs bare emit | lmr33630 3.3 s → 161 s | review §3b |

The 09-08 kickoff's "0 lethal / 4 hard" predates the `SR-1547`/`SR-1552` re-pricing. A GREEN
gate train today is byte-identity to goldens the scorer itself rejects.

---

## 2. What each lane built, and its verdict

All switches default OFF; every branch keeps the default path byte-identical unless stated.

### SR-1636 router → **REJECTED as a standalone step** (PR SR-1641)
`routing.MazeRouter` (grid A* on 1.27 mm over bodies, strict pin-stub bands, own-IC bodies,
foreign tracks; pin-escape legs) + `hop_pairs_mst`; `router_strategy="maze"`,
`wire_mst_order=True`; `maze_router=` hook in the three hygiene reroute passes.
Census (`ab_census5.jsonl`): lethal 16 → 39, 17 better / 24 worse, wire 13 697 → 13 683 mm.
Real-symbol fixtures ≈ neutral (8 → 10); strip-IC fixtures 8 → 29.

### SR-1637 catalog → **symbol CONFIRMED, default flip REJECTED** (PR SR-1650)
`sch_gd/ic_symbol_synth.py`: four-side `.kicad_sym` block per strip IC, sided from net
names, hidden `no_connect` pins, via `spec["_lib_symbols"]`; lever `synth_ic_symbols`.
Stock KiCad matches only 6 of 41 strip values. ERC and netlist parity on four fixtures;
renders are datasheet-style. Census (`synth_census.jsonl`, `synth_reselect.jsonl`, 41
fixtures): lex 7/26/94 → 42/64/601 at recorded combos → 26/42/579 after re-selection
(12 222 s); 2–4 floating pins.

### SR-1638 pipeline → **contract CONFIRMED** (PR SR-1652, carries SR-1636 + SR-1637 underneath)
`sch_gd/wire_stage.py` (`pin_attachment_census`, `connectivity_preserved`) ORed into
`refine_for_legibility`'s nudge gate; `MazeRouter.is_clean` + `wire_cleanup._stage_dirty`
so hygiene judges a route by the router that drew it. Census (`stage_census.jsonl`): synth
arm ERC 2 → 0 at unchanged lex; maze arm reaches the sheet (timer_555 377 → 321 mm, lethal
1 → 0) but stays 42 lethal vs 16. **Did not split `_run_once`.** An exit-time
`_repair_floating_pins` was tried and reverted (moved 3 goldens, fixed nothing).

### SR-1651 ERC → **CONFIRMED** (PR SR-1653)
(1) final "flag needs a name" pass — a net whose only named item is a `PWR_FLAG` gets a
coincident local label; (2) `classify_pwr_flag_nets` flags input-only nets;
(3) `golden._serialize` passes `driven_power_nets` (ship parity); (4) second gate in
`test_corpus_erc.py`: every error-severity kind, 101 fixtures at recorded combo, empty
`_KNOWN_RED`. Census (`erc_fix_census.jsonl`): ERC-error fixtures 9 → 0 (golden) / 5 → 0
(ship); lex 16/41/479/535 → 14/51/509/546; **18 goldens move**.

**LANDED STATE 2026-09-23 (PR SR-1653 @ `69c2b1b4`, FULL GATE TRAIN GREEN).** The 09-16 verdict
was right about the fix and wrong about its cost. Three things changed:

1. **The naming label's PLACEMENT was the real source of the HARDs, not the ruler.** Anchoring
   it at the flag on a vertical power pin put its text beside the pin line (+2 SOFT
   `label_over_pin_text` per op-amp) — and the scorer's 2.54 mm connection pad means ANY label
   anchored at a V+/V- tip scores that, whatever its rotation. The pass now runs after
   `_horizontalize_net_labels` (which was undoing its rot 90/270) and picks the anchor by least
   overlap over the net's pins and wire ends; it lands on the decoupling cap's pin. With that,
   the 6 op-amp HARDs vanish **without** SR-1707. `_place_flags` never moves PWR_FLAG-lib symbols,
   so "run after it" was not the answer.
2. **A repair label that NAMES a net silences the lever that would have DRAWN it.**
   `_dropped_port_nets` is the `port_labels` trigger and counts a net recovered once any label
   names it; the repair named exactly the V+/V- the port tier would have recovered, so on
   `opamp_buffer`, `opamp_differentiator` and `transimpedance_amp` the lever was never evaluated
   and the pick lost `port_labels`. Measured WORSE in every case (differentiator gained a HARD
   `label_inside_body`, V_IN through Cin; buffer +1 soft +9 mm; transimpedance +16.5 mm at equal
   lex). Fix: `Geometry.flag_named_nets` records what the repair named, `_dropped_port_nets`
   subtracts it. **Only the `@slow` registry tier saw this** — the emits at the RECORDED combo
   were byte-identical to main, so smoke and fast were green while production would have shipped
   three degraded sheets.
3. **Goldens: 11 `.canon.sch` + 1 `.combo.json`**, not 18. opamp_sallen_key's dropped
   `connection_aware_orient` is byte-identical under both combos (the SR-742/SR-863 fossil class),
   so it must be re-recorded through the SELECTION path, not the emit path. Four
   soft/cosmetic floors were re-recorded, user-approved as an ERC error cleared for +1 graze:
   opamp_noninverting (4,4), opamp_sallen_key (4,5), push_pull_output (0,2),
   window_comparator (9,0). Leftovers ⇒ **SR-1710**.

### SR-1705 ruler (spun out of SR-1651) → **CONFIRMED** (draft PR SR-1707)
The 6 `power_glyph_on_own_net_label` HARDs were a **measurement** bug: the scorer priced the
flag's 3.03 × 3.04 mm keep-out box as ink, while `kicad-cli sch export svg` shows **0.000 mm²
shared ink** (0.069 mm edge-to-edge gap) — the drawn stem is a 0.15 mm line.
`sch/pwr_flag_glyph_ink.py` prices the stem strip + diamond KiCad actually draws, but only while
the label reads ACROSS the pin axis (main's opamp_difference draws its "-" inside the diamond, a
lost character the area fraction reads as 35 %). Census: 5 fixtures move on main, 18 on SR-1653's
base, LETHAL unchanged bar one double-count. It re-records 4 values that got BETTER
(tps25810, tps61235, opamp_inverter hand-gold, instrumentation_amp de-listed as a carrier).
After SR-1653's placement fix the two are independent — SR-1707 stands on its own merits.

### SR-1634 objective → **preference CONFIRMED, guard REJECTED** (PR SR-1654)
`sch_gd/objective.py` (`wire_quality`: length + 2.54 mm per bend) as tuple slot [7].
`WIRE_GUARD_ALL` blocked a lethal-fixing lever (lmr33630 lethal 0 → 1). `WIRE_PREFER`
(post-fold re-rank inside the chosen's L/H/S/overlay/crossing floor, ≥ 15 % gain, judged on
the ship frame): 16 fixtures (`obj_ab4.jsonl`), 4 picks change, lethal 2 → 0, HARD 15 → 17,
wire 2313 → 2099 mm, bends 91 → 78. `obj_space.jsonl` is the proof the objective was the
blocker: lt3045 `{decap_anchor}` 121 mm vs chosen 174 mm at equal L/H/S and fewer cosmetics,
rejected on honest area.

**Overlap with SR-1679, MEASURED 2026-09-21 (rebased tree, `golden.select_combo`, 16 fixtures).**
SR-1679 (24e4ad27) now judges the pick and each rescue rung on the ship frame — the same frame
`WIRE_PREFER` uses — but it makes **none** of the 4 changes on its own. `WIRE_PREFER` still
moves the same 4 picks (lt3045, regulator_with_fb_and_indicator, ldo_3v3_board,
i2c_pullup_pair): serialized lex 0/1/70/73 → 0/1/67/73, wire 2550 → 2283 mm (−10.5 %), bends
90 → 76. Recorded combos have drifted on main since `obj_ab4` (sallen_key, debug_header), so
re-measure against shipped metrics, never against that file's base.

---

## 3. Next steps, in order

**Refreshed 2026-09-26.** Steps 1 and 2 are done; the merge is what is left.

1. ~~Get the five drafts green~~ — done 2026-09-21/23 (§0). All six PRs are green and rebased.
2. ~~Land SR-1653~~ — **ready, not merged.** It is the only lane with a FULL gate train
   (registry 109 passed, 8 h 04 m). 11 goldens + 1 combo regenerated from the gate; 4 floors
   re-recorded. The ruler question it was blocked on became SR-1705 / PR SR-1707 and turned out to
   be independent of it.
3. **MERGE, in this order:** SR-1653 → SR-1707 (rebase onto it) → SR-1641 → SR-1650 → SR-1652 (rebase to
   drop its 4 stacked commits); SR-1654 anywhere. **Run a full train on SR-1654 before it lands** —
   it changes the selector and has only had smoke, and SR-1651 proved that class of bug is
   invisible below the registry tier.
4. **Net-level exit check for the SR-1638 contract.** Neither the pin census nor the union-find
   repair sees a pin whose wire leads to a component whose only named item is a standalone flag
   (opamp_noninverting U1.3, lm2662 C2.1 under maze). The invariant is: every spec net's pins in
   ONE component that carries a rail glyph or a label. With SR-1653 landed, kicad-cli ERC is the
   oracle for it — and SR-1651's `flag_named_nets` is the precedent for how a repair declares what
   it did.
5. **Re-measure SR-1636 and SR-1637 on top of SR-1653, with ERC as a census column.** Both were
   evaluated through a harness that did not match the ship path. SR-1652's restack has not had its
   census re-run either (the ERC 2 → 0 and timer_555 lethal numbers are from the old base).
6. **SR-1635 placement — orientation is the biggest unowned cause, and still nobody's.** Measured:
   `orient.choose_orientations` only rotates 2-pin parts (timer_555's J1 faces away from U1 with
   `connection_aware_orient=True` in its combo); on 14 small fixtures no lever candidate ever
   exceeds the wire guard, i.e. small-sheet loops are orientation, not lever choice. Multi-pin
   mirror/rotate as a placement variable is the lane.
7. **SR-1634 next slice:** crossings + a regularity term in the same "preference inside the floor,
   ship-frame judged" shape; then move the preference INTO the fold as a lever-level improvement.
   Flipping `WIRE_PREFER` re-records 4 combos (lt3045, regulator_with_fb_and_indicator,
   ldo_3v3_board, i2c_pullup_pair).
8. **Open spin-offs:** **SR-1710** (the +1 graze SR-1651's label leaves on 4 fixtures, plus the
   op-amp V± flags sitting on the pin tips — pre-existing), **SR-1711** (`@slow`
   `test_known_carriers_still_carry[led_single_source]`, RED on main, no `ci_deselect` entry,
   likely SR-1429). The `_run_once` split (SR-604's glue half) is still untouched, though every lane
   above now leaves it shorter than main.

---

## 4. How to reproduce a census

Every census is "emit at the recorded combo, score, ERC":

```python
from kicad_mcp.authoring.sch_gd.verification.golden import GOLDEN_DIR, load_spec, emit_fixed
from kicad_mcp.schematic_inspect import score_schematic_report
combo = json.loads((GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
txt = emit_fixed(fx, {**combo, **arm})        # arm = {} | {"router_strategy": "maze", "wire_mst_order": True} | {"synth_ic_symbols": True}
# write txt to <fx>.kicad_sch  — NOT .canon.sch: kicad-cli refuses the extension
rep = score_schematic_report(path, lens="production", spec=load_spec(fx))   # rep["lex"], rep["violations"]
# kicad-cli sch erc --severity-error --format json -o <fx>.erc.json <fx>.kicad_sch
```

`design/data/sch_gd_root_causes_2026-09/ab_metrics.py` is the wire-length / crossing /
duplicate counter used on the serialized text. Interpreter on this box:
`~/SilkRoute/kicad_mcp/.venv/bin/python` (`python` is not on PATH).
~6–18 min per 101-fixture arm. A selection arm is 40–160 s per fixture.

---

## 5. Traps this arc paid for

1. **The `.canon.sch` goldens are UUID-scrubbed** (`<UUID>` ×124). Scoring one reads
   (0,0,0,0) on every sheet — every item collapses to one id. Re-emit, never score a canon.
2. **The golden harness was not the ship path.** `golden._serialize` omitted
   `driven_power_nets`; `gd_bridge` passes it. Four "power shorts" were harness-only. Fixed
   in SR-1653 — until it lands, measure ERC through `serialize(..., driven_power_nets=
   res.driven_power_nets)`.
3. **Wire length does not discriminate monotone routes.** Any staircase between two pins
   has the same Manhattan length; timer_555 read 377.2 mm in both arms while the segments
   differed. Count bends and crossings, or diff the segments.
4. **A downstream actor silently reverts an upstream improvement.** `reroute_dirty_hops`,
   `resolve_wire_crossings`, `resolve_pin_text_grazes` re-solve hops with the `_candidates`
   fan using their own dirty predicate. Trace with a wrapper on every `wire_cleanup`
   function before believing a router change did nothing.
5. **Gating hygiene on connectivity ships worse sheets.** Hygiene legitimately collapses a
   3-pin net and `_repair_floating_pins` (glue ~3979) re-attaches it; the guard belongs only
   where nothing downstream repairs. An endpoint-only census also calls a pin on a straight
   run bare — KiCad bonds it; count interior contact.
6. **A pin with a wire on its tip can still be `pin_not_connected`** — when that wire's
   component has no rail glyph and no label. A `PWR_FLAG` does not name a net.
7. **A label at a pin tip without outward `justify` grows into the body** (SR-192: horizontal
   labels take direction from justify, not rotation).
8. **Candidate frame ≠ ship frame, for wire too.** lm2662 `{connection_aware_orient}`:
   150 mm in the candidate frame, 279 mm shipped. Nominate on the candidate frame, judge on
   the ship frame.
9. **`select_lever_combo_registry` ≠ the recorded combo** on 7/10 mid-size fixtures —
   deterministic, not flaky: the golden path adds `rescue_levers` after selection. An
   objective A/B must use `golden.select_combo` or compare against shipped metrics.
10. **Dropping hidden `no_connect` pins for STOCK symbols moves `series_vref`**
    (`Reference_Voltage:ADR420ARMZ` hides NC 1/3/7/8 and gets phantom markers today).
    Scoped to `kicad_mcp_synth:` in SR-1650; the stock case wants its own adjudicated regen.
11. **`pkill -f <pattern>` matches your own shell** (exit 144). Use `TaskStop` on the
    background task id.
12. **`gh` intermittently fails** ("error connecting to api.github.com"); retry, and confirm
    the comment landed before moving on.
13. **A repair that satisfies a checker can masquerade as the feature a lever looks for**
    (SR-1651). `_dropped_port_nets` counts a net recovered once ANY label names it, so the
    ERC-repair label switched `port_labels` off and three op-amps silently lost their combo.
    When you add a repair, ask which TRIGGER reads the same evidence, and have the repair
    record what it did (`Geometry.flag_named_nets`).
14. **Smoke and fast tiers cannot see a selection change** (SR-1651, again). The emits at the
    RECORDED combo were byte-identical to main, so every emit gate was green while production
    would have shipped three worse sheets. Only the `@slow` registry tier caught it. Budget for
    it: registry alone ran 7 h 22 m red and 8 h 04 m green, and it stalls 2+ h on single fixtures
    (tps546c23 1 643 s, tps61088 879 s are the visible ones).
15. **Regenerate goldens AFTER the final rebase, never before.** SR-1429 landed mid-arc and moved
    one label 1.27 mm on exactly 1 of 101 fixtures (tps25810), which read as a gate-train red on
    a regen that was otherwise correct.
16. **The scorer's keep-out box is not ink** (SR-1705). It priced a PWR_FLAG's 3.03 mm bbox as
    drawn, where the SVG shows a 0.15 mm stem and 0.000 mm² of shared ink. When a verdict looks
    wrong, measure `kicad-cli sch export svg`, not the scorer's own estimate.
17. **A relative gate fails on good news, and a carrier list is a relative gate.** SR-1705 improved
    two floors and un-carried instrumentation_amp, whose soft floor had gone stale at (12,6)
    while the carrier skip hid it; SR-1711 is the same shape on main.

---

## 6. Session hygiene at handoff

* **2026-09-26:** every lane's worktree still exists under `.claude/worktrees/`
  (`1634-objective`, `1636-router`, `1637-catalog`, `1638-pipeline`, `1651-erc`, `1705-ruler`,
  `1673-kickoff`). Remove each when its PR merges. Note SR-1616 now requires new worktrees under
  `~/SilkRoute-worktrees/`; these predate it, and `.claude/worktrees/` is the tolerated
  exception for Claude Code's own.
* `1638-pipeline` is a RESTACK: `fc0fe0e6` (SR-1636) + SR-1637's three commits cherry-picked +
  its own SR-1638 commit. When SR-1641 and SR-1650 merge, rebase SR-1652 and drop the four.
  Its pre-restack state is kept locally as `backup/1638-pre-restack-6028da36`.
* All claims are released. The goldens regenerated in this arc are SR-1653's 11 `.canon.sch` +
  opamp_sallen_key's `.combo.json`, all from the gate recorder, none by hand.
