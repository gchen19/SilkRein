# SR-280 — power_glyph_destack: cross-net glyph de-stack lever + rescue enrollment

2026-07-16/17 session, branch `feat/280-power-glyph-destack` (worktree
`~/SilkRoute`). Lane A of the SR-188 kickoff
(`design/sch_gd_188_next_session_kickoff_2026-07-17.md`).

## What ships

1. **`refine_power_glyphs(avoid_inter_net_stack=True)`** — the last-actor
   descent's objective grows to `((stack, pierce), honest_cost)` where `stack`
   counts `inter_net_power_symbol_overlap` off the descent's own `sc_safe`
   (`detect_overlay_short`). Componentwise gate: neither counter may ever rise.
2. **`_run_once(power_glyph_destack=True)`** — glue flag; shares the S1
   final-serialized-frame guard (extended, below). Default OFF ⇒ byte-identical
   (asserted: default == explicit False on both debt fixtures).
3. **Rescue enrollment** — `inter_net_power_symbol_overlap` joins
   `LEGIBILITY_KINDS` (`KIND_TIER: lethal`); new FIRST rescue rung
   `({inter_net_power_symbol_overlap}, power_glyph_destack)`. Floor baseline
   gains the measured counts on the two known carriers (four_sided_chip 1,
   mcu_quad_decoupling 4; all other 31 fixtures measured 0).

## The two traps (both measured on four_sided_chip, both now regression-pinned)

- **Count-level lethal gates launder identity swaps.** The stack kind is
  itself LETHAL under `detect_overlay_short`, so `lethal <= baseline` let the
  descent clear the stack by parking a glyph's stub across a foreign pin
  (`wire_through_foreign_pin`, 1-for-1). Fix 1: subtract the objective's own
  kind from the gate lex (kind-honest). Fix 2: the in-memory baseline carried a
  `wire_over_power_glyph` that serialize's `relocate_crossing_stubs` FIXES at
  emit — a count gate (1 ≤ 1) then accepts a *different* crossing serialize
  can't fix. The gate now also requires the non-objective lethal violation
  IDENTITY set (kind + items) to be a subset of the baseline's.
- **`detect_glyph_pierce` masks foreign-wire overlays from diagnose.** With
  the pierce detector ON, the classifier files a FOREIGN wire through a glyph
  body as HARD `wire_through_own_power_body` (boundary_score `_classify_pair`,
  wire×power branch — pierce is checked before the overlay-short branch and
  does not net-discriminate). The diagnose lens therefore cannot see the
  LETHAL `wire_over_power_glyph` that `_serialized_visual`/`_override_holds`
  veto. The emit guard now additionally measures the faithful visual-short
  lens (overlay_short WITHOUT glyph_pierce) and reverts on any rise.
  **Residue:** this classifier shadowing is arguably a detector bug — the kind
  says "own" but swallows foreign wires (`_nudge_pierced_hosts` relies on
  that today). Splitting foreign pierces into their own (lethal?) kind is a
  corpus-wide re-measure; deliberately NOT done here.

## Guard evolution (two more measured traps, at held-out scale)

- **A4-lens crop noise.** `_emit_obj_lex` inherited S1's hardcoded
  `paper="A4"`; on tigard (an A1 board) the diagnose tiers drown in
  `*_outside_sheet` churn — the descent cleared all 4 stacks in-memory yet the
  guard read "hard 238→248" (off-sheet noise) and reverted. The guard now
  serializes its probe at `paper="auto"` (the true shipping lens, SR-287);
  auto resolves A4 whenever content fits ⇒ byte-identical verdicts on every
  fits-A4 board.
- **Flat hard-cap vs the tier ratchet.** At the honest lens tigard's descent
  trades 4 LETHAL stacks for +3 HARD — (4,26,80)→(0,29,71) — which the
  per-tier lexicographic philosophy explicitly endorses (a rise bought by a
  higher-tier drop; user decision 2026-06-29) but the S1-inherited "hard may
  never rise" rule reverted. In destack mode the guard now requires the RAW
  emitted (lethal, hard, soft) tuple to be lexicographically no worse (plus
  kind-honest no-other-lethal, objective componentwise, faithful visual-short
  no-rise). Pierce-only mode keeps shipped S1 semantics exactly (its
  objective is itself HARD-tier).

## Measured results

| fixture | base (diag lex / stack) | lever (diag lex / stack) |
|---|---|---|
| four_sided_chip (combo `port_labels`) | (1,4,2,7) / 1 | **(0,3,1,4) / 0** — one pierce also clears |
| mcu_quad_decoupling | (4,0,0,3) / 4 | **(0,6,0,2) / 0** — 4 lethals bought for +6 HARD under the tier ratchet |
| tigard (held-out, bare) | (4,26,80,255) / 4 | **(0,29,71,226) / 0** — rescue adoption gates ALL pass: tier (4,18,58)→(0,23,57) strict drop, `_override_holds` TRUE (production slex hard 12→7, overlay 3→2), netlist preserved |

**Correction:** mcu_quad_decoupling was misread (here and in the debt ledger
comment) as placement-saturated — the descent always had the stack-clearing
moves; the old A4-lens + flat hard-cap guard was reverting them. The ledger's
"needs a placement-spread fix, not a pick" claim is falsified by this lever.

End-to-end production path (select + rescue) on four_sided_chip: ladder chains
`power_glyph_destack` → `power_glyph_avoid_pierce`, shipped diag lex
**(1,4,2,7) → (0,0,1,3)**, stack 0, pierces 0.

## Gates run

- New `tests/test_power_glyph_destack.py` (5 tests: kind-honest clear incl.
  faithful visual-short no-rise, byte-identity, saturated wholesale-revert,
  rescue e2e) — green.
- test_power_glyph_avoid_pierce / test_power_glyph_refine / test_legibility_tier
  / test_legibility_rescue / debt-ledger canary — green (20 passed).
- Full 33-fixture legibility floor (`-m ""`): 63 passed, 3 reds
  (`no_regression[lmr33630]`, `ratchet[lt3045]`, `ratchet[tps59124]`)
  **verified red-for-red on pristine origin/main** (not in ci_deselect; they
  are slow-marked so the fast tier never sees them).
- Golden harness: 17/17 byte-identical (21 fails = pre-existing missing-canon).
- Gate train fast + held-out tigard (×4 stacks expected → 0): see PR.

## Follow-ups / residue

- The debt ledger (`KNOWN_OVERLAP_CARRIERS`) measures the recorded-combo
  faithful emit, which never sees the rescue — so mcu_quad's ×4 formally
  stands and the `OVERLAY_SHORT_KINDS` fold-in stays blocked, even though the
  lever now clears both carriers. Retiring the debt = deciding where the
  ledger's lens sits vs the rescue (or enrolling the lever into those
  fixtures' combos) — a deliberate follow-up, not done here.
- Foreign-wire glyph pierce vs `wire_over_power_glyph` classifier shadowing
  (above) — candidate detector-honesty slice.
- Held-out `validate` `entry=single` (the SCORECARD lens) is a bare
  `_run_once` — it can never show rescue rungs; production evidence needs
  `--entry auto` or direct rescue probes.
- Rescue-ladder cost at 92-part scale ≈ hours (each rung candidate is a full
  `_run_once` with lever descents) — fine for one-shot production builds,
  worth a cost pass before enrolling more rungs.
- kit re-measure post-enrollment (kit ships 0 stacks post-SR-287, but the
  avoid_pierce rung under the auto-lens guard may now clear some of its ×50
  pierce HARDs — the same A4-crop noise plausibly blocked it there; kit is an
  A0 board).
