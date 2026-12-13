# Next-session kickoff — SR-188: post-lane-A residue, kit pierce mass is the prize

Written 2026-07-17/18 after the lane-A arc closed. Supersedes
`sch_gd_188_next_session_kickoff_2026-07-17.md` (its step 1 + lanes A and D
are DONE). Work from a fresh worktree off `main`; `SilkRoute-280` (branch
deleted on origin) has a warm venv if you'd rather reuse it.

## 0. What landed since the 07-17 kickoff

- **Step 1 — SCORECARD re-baseline: PR SR-294 MERGED.** Main post-SR-287, all 6
  boards: paper A4/A4/A4/A2/A1/A0, off-sheet 0 corpus-wide, kit ERC 0, all
  netlist-exact. Post-SR-287 stack census: interf_u 0, kit 0, tigard 4.
- **Lane A — SR-280 destack lever + rescue enrollment: PR SR-299 MERGED
  `3e4ecb7c`.** `power_glyph_destack` (objective `((stack, pierce), cost)`),
  kind-honest + violation-identity descent gate, final-frame guard measured at
  the TRUE shipping lens (`paper="auto"`) with the per-tier ratchet in destack
  mode. The class clears on EVERY carrier: four_sided production
  (1,4,2,7)→(0,0,1,3); mcu_quad (4,0,0,3)→(0,6,0,2) — it was NEVER
  placement-saturated, the old A4-lens/flat-hard-cap guard was reverting the
  descent's wins; tigard [4,26,80,255]→[0,29,71,226] with ALL rescue adoption
  gates passing (`_override_holds` TRUE, production hard 12→7). Four measured
  guard traps are documented in
  `design/sch_gd_280_power_glyph_destack_2026-07-17.md`.
- **Lane D — SR-277 CLOSED by a sibling session (PR SR-296):** dangling-label
  gate (fuse gate's dual), default ON. Drop lane D.
- SR-267 symbol-cache race root-caused; provisioning fix merged (PR SR-300).

## 1. Ranked lanes

**A. Kit pierce re-measure under the auto-lens guard — run this FIRST
(likely zero new code).** Kit ships ×50 `wire_through_own_power_body` (the
dominant held-out HARD; SR-200/SR-247 family). The `power_glyph_avoid_pierce`
rescue rung has existed for days, but until `3e4ecb7c` its emit guard
serialized the probe at hardcoded A4 — and kit is an **A0** board, so every
guard verdict drowned in `*_outside_sheet` crop noise (this exact mechanism
blocked tigard's destack win; measured). One kit probe answers whether the
existing rungs now clear a chunk of the 50 for free:
`_run_once(spec)` bare + `rescue_levers(spec, {}, base)` directly
(`scratchpad/tigard_final_probe.py` on the SR-299 branch history is the
template — measure at `paper="auto"`, NEVER A4). Budget: kit bare ≈ 80 min +
ladder ≈ hours contended; background it and work lane B meanwhile.

**B. SR-245/SR-247 — S0 outward-justify enrollment blockers.** Live on held-out:
`wire_over_pin_stub` interf_u ×2 / kit ×5 (in the fresh scorecard). SR-245 =
make the EXP-4 slide guard score `detect_wire_over_pin_stub=True` under the
lever. Same geometry family and same guard patterns as lane A (kind-honest
slot, identity set, shipping-lens measurement) — reuse them. Unblocks the
SR-192 S0 default-ON flip.

**C. SR-280 close-out decisions (small, partly user-shaped).**
  1. *Ledger lens:* `KNOWN_OVERLAP_CARRIERS` measures the recorded-combo
     faithful emit, which never sees the rescue — so mcu_quad ×4 /
     four_sided ×1 formally stand and the `OVERLAY_SHORT_KINDS` fold-in
     stays blocked even though the lever clears both. Either enroll the
     lever into those fixtures' recorded combos or move the ledger to the
     production entry. Get maintainer sign-off on which lens the ledger
     owns before coding.
  2. *Classifier honesty:* with `detect_glyph_pierce` ON,
     `boundary_score._classify_pair`'s wire×power branch files a FOREIGN
     wire through a glyph body as HARD `wire_through_own_power_body` (the
     kind says "own"!), masking LETHAL `wire_over_power_glyph` from
     diagnose. Splitting foreign out = corpus-wide re-measure (floor
     baselines, kit's pierce counts partly reclassify to lethal overlays);
     `_nudge_pierced_hosts` relies on the lumping today. Own slice, full
     33-floor sweep + held-out re-measure.

**D. LoPT ≈401 residue (research-first).** kit 227 / interf_u 98 / tigard 58
/ sonde_u 18. Where do interf_u's surviving 98 live? (Its 62-pin /
351-pinfunction parts — probably unique-net pin columns where
outward-justify has no lane.) Diagnose before proposing a lever.

**E. sonde_u 74LS125 funnel.** 8 of its 9 lethals = ONE pin-field crossing
pile (unchanged across three scorecards). Toy = quad buffer with 8 fan-in
nets; diagnose WHY the router funnels before proposing anything.

**F. SR-217 refine-guard default-ON.** Byte-proof over the full 33-fixture
floor set + the selection-path cost decision (final-emit-only likely).

**G. Wrap polish.** Row heights unbalanced (tigard/kit renders are
left-heavy; kit picked A0 where a height-balanced A1 might fit). Placer-aware
second pass: sort blocks by height before wrapping or balance rows. Consider
enrolling off-sheet into the selection lex (floor-sweep gated).

## 2. Gotchas that will bite (all measured this arc)

- **`scripts/pcb_to_spec.py validate` defaults `entry=single` = bare
  `_run_once` — NO selection, NO rescue.** The SCORECARD lens can never show
  rescue rungs; production evidence needs `--entry auto` or a direct
  `rescue_levers` probe. Don't burn an hour "confirming" a rung does nothing.
- **Serialize probes at `paper="auto"`, never A4**, for any board bigger
  than A4 (interf_u/tigard/kit) — A4 crops and floods the tiers with
  `*_outside_sheet`. Same for eyeball emits.
- Rescue-ladder cost at 92+ parts ≈ hours (each rung candidate is a full
  `_run_once` with lever descents). Fine for one-shot production builds;
  do a cost pass before enrolling more rungs.
- The floor has 3 pre-existing slow-tier reds on main
  (`no_regression[lmr33630]`, `ratchet[lt3045]`, `ratchet[tps59124]`) — not
  deselected, red-for-red at base; don't rediscover them.
- Check `git branch --show-current` and `git status` before editing a shared
  worktree — three sessions collided on worktrees/branches this arc.
- Train invocation: `PYTEST=$PWD/.venv/bin/pytest
  scripts/sch_gd_gate_train.sh fast` (tier POSITIONAL); back-to-back beats
  interleaved with CI-runner test jobs.
