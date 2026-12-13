# Kickoff — early-issue (SR-83+) sweep, next session

**Provenance.** 2026-07-20 sweep reviewed the early open issues (SR-83 on up),
closed the genuinely-complete ones, shipped one fix, and drove two more to
*decision-ready* (they turned out subtler than their issue text). This kickoff
records that state and ranks what's left so the next session starts from
measured ground, not the (now-known-stale) issue prose.

Session memory: `project_early_issue_sweep_20260720`. Box was under concurrent
sessions — **all work below was done in isolated `git worktree add … origin/main`
checkouts; PR CI is authoritative.**

---

## Done this session (don't re-derive)

**Closed as verified-complete:**
- **SR-83** — all 17 children (SR-84–100) closed incl. SR-91, SR-95.
- **SR-104** — all children (SR-105–113) closed; `series_vref` was deferred.
- **SR-191** — held-out generalization harness IS shipped: `scripts/pcb_to_spec.py
  validate|corpus` runs the full path (`run_on_spec`→`kicad-cli sch erc`→netlist
  compare→`render_schematic`→`diagnose` per-tier), committed baseline
  `tests/datasets/held_out/SCORECARD.md`, findings fed to SR-192/SR-200/SR-247/SR-280.
  *(Caveat: baseline may have used `--entry single`, not `auto` — the flag exists;
  a re-baseline under `--entry auto` is a trivial optional follow-up.)*
- **SR-194** — SUPERSEDED. greenfield merged to main; `.github/ci_deselect.py`
  coherent (`test_registry_selects_recorded_combo` now covered). Residual re-filed
  as **SR-382** (ledger audit) + **SR-421** (27 emit goldens red on clean main).

**Shipped:**
- **SR-177** → **PR SR-422** (open, mergeable). The honest-cost regression is gone
  (`power_glyph_refine` no longer raises cost on bq25622: was 45→58, now
  ≈16.45→16.42). Re-baselined: bq25622 moved from the strict-win parametrize to
  the never-regress guard; `dual_ldo`/`four_sided` keep real wins. Test-only, no
  goldens, 5 pass. **→ merge this first.**

---

## Ranked lanes for next session

### Lane A — SR-180 wire_through_body: needs a DESIGN DECISION, then implement (HIGH value, blocked on a ruling)

The detector genuinely undercounts (adp5052 U1 `wire_through_body` = 0; 3
body-traversing pin-terminating wires are demoted to `structural_pin_label`).
Root cause is exact — `boundary_score.py:2210`:
```python
if max(x1 - x0, y1 - y0) > _PASSIVE_BODY_MAX_DIM_MM:  # 7.0mm
    return True   # large body + ANY pin-touch endpoint → unconditional exempt
```
No interior-traversal test.

**The blocker is not code, it's a contradiction.** SR-180's proposed rule ("exempt
only the wire's own pin-stub span; flag anything crossing the body interior
beyond it") is *geometrically identical* to the case `test_boundary_score.py:1125`
(`test_wire_from_bodys_pin_crossing_its_own_body_is_cosmetic`) deliberately keeps
COSMETIC — the BQ25622 "U3.3 → straight across the full body → R1.0" wire, "the
IC's own wiring, the user accepts it". You cannot flag adp5052's pin-12/28/45
wires without flagging BQ25622's. **George must rule:** is a pin-wire crossing its
own IC body a defect or acceptable?

- **If defect:** implement the interior-run test at :2210 (flag when the wire's
  in-bbox run exceeds its own pin-stub span), FLIP the :1125 test, and **re-baseline
  the corpus HARD floor** — every big IC with a pin-wire across its body newly
  flags, so this is a broad golden + `legibility_floor_baseline.json` churn.
  Budget a full gate train. Reference branch: `fix/180-wire-through-body-pin`.
- **If acceptable:** close SR-180 as working-as-intended, note the honest floor
  undercount is a *deliberate* exemption.

### Lane B — SR-200 / SR-247: unblock the legibility-guard enrollment (HIGH value, one class in the way)

SR-200's mechanism is **already built** — the opt-in `legibility_guard` /
`_diag_lex_final` SECONDARY gate (`registry.py:687`, default OFF to keep goldens
byte-identical). It rejects a folded combo strictly worse than `{}` under the
full diagnose lex. What's left is **default-ON enrollment**, which is exactly the
**SR-247** lane: the S0 outward-justify flip raises 3 HARD `wire_through_own_power_body`
on dense vendor switchers (max38641/tps546c23/tps65263) that `glyph_pierce_refine`
can't clear. Solve SR-247's pierce class (re-place the pierced glyph off its own
body when the label-justify shift perturbs it, scoped under the lever) → then
enroll `legibility_guard` default-ON → SR-200 + SR-247 both close. See
`SilkRoute-247` worktree (`feat/245-247-s0-blockers-rebased`) — work may already
be in flight there; coordinate before duplicating.

### Lane C — SR-421 / SR-382: the emit-golden red set (MEDIUM, unblocks clean sch_gd CI)

SR-421 measures 27 emit goldens red on clean `main` (adp5052/ams1117/bq25622/
tps546c23/tlv70033 + others); SR-382 audits the `ci_deselect` ledger (11 verified
reds, 9 stale deselects, 1 order-dependent test). This is the "is this red mine
or ambient?" tax on every sch_gd PR (the pain SR-194 named, now precisely scoped).
Triage: which reds are *provably cosmetic* drift (re-baseline, like the SR-421
branch already did for 3) vs real regressions (fix). Land the ledger cleanup so
GREEN means green.

### Lane D — SR-128 opamp_difference decap: only if the label-placer gets attention anyway (LOW — cosmetic)

Confirmed a **measured lateral move**: the vertical-Cvn reorientation
(`decoupler_snap.py`, branch `fix/128-opamp-diff-decap`) clears the named Cvn↔Rf
value-label collision but fragments the V− net → the emit stamps 3 `V-` labels
(2 coincident from `wire_label` with no port↔wire dedup + 1 `port_label` on U1's
own `V-` pin-name text) → lex regresses (0,0,4,7)→(0,0,5,6). A clean win needs
`port_label`↔`wire_label` coordination (dedup + own-net pin-text slide), a
corpus-wide change in the legibility-emit subsystem. **Fold into Lane B/C work if
that subsystem is opened anyway; not worth a standalone PR for a ship-clean cosmetic.**

### Lane E — PCB residuals SR-118 / SR-120 (MEDIUM, FR-gated, needs the box free)

- **SR-118** tps65263 last-2 (VOUT1 F.Cu stub + VOUT3 microvia layer mismatch) —
  "low-ROI tail", target FR ≤1. Hard last-mm problem, success not guaranteed.
- **SR-120** lt7826 external-FET controller — acceptance is LIGHT (record the real
  FR baseline ×3 + evaluate the high-confidence levers with per-lever FR deltas).
  **Most-achievable PCB lane.** Start here if doing FR work.

⚠ **FR discipline:** `pgrep -af 'freerouting|fr_bench'` first (never concurrent);
`FREEROUTING_JAVA=jdk25`; sample ×3; judge by FR, never KRT/eyeball+DRC alone.

---

## Standing traps (carry in)

- **Shared box.** Multiple sessions churn goldens + run gate trains here; one even
  reverted an in-progress edit in the main worktree this session. Work in isolated
  worktrees off `origin/main`; PR CI is authoritative; don't run a local full train
  while others are active (flock queues them).
- **PYTHONPATH DOES override the editable finder** in a fresh worktree here (contra
  an older note) — `PYTHONPATH=$PWD ~/SilkRoute/kicad_mcp/.venv/bin/python`
  runs the worktree's code. No venv copy needed for read/test.
- **Don't trust issue prose as ground truth** — SR-128, SR-180, SR-191, SR-194 all diverged
  from their text on measurement. Render + score before believing a fix helps
  (`render_and_eyeball`, `dont_trust_lex_tuple_alone`).
- Any sch_gd emit/selection change ⇒ regen goldens (`SCH_GD_UPDATE_GOLDENS=1`) and
  run `kicad_mcp/scripts/sch_gd_gate_train.sh` (or let PR CI run it).

**Suggested order:** merge SR-422 → Lane A ruling (cheap, unblocks the biggest
correctness win) → Lane B (SR-247→SR-200 enrollment) → Lane C ledger → Lane E SR-120.
