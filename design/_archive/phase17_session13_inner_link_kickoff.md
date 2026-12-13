# Phase 17 session 13 kickoff — close the BQ refusal set with `inner_link`

**Status: kickoff (design only), written 2026-06-10.** Dedicated session.
Session 12's inner-island package went 4 measure-fix cycles and was REVERTED
(every variant Pareto-worse than the floors) — the classic cascade. This
kickoff exists so session 13 starts from the four *verified mechanisms*
instead of re-deriving them, and so the first hour is spent verifying the
one assumption that sank session 12 (probe fill semantics) rather than
building on it again.

**Branch context:** `phase17-datasheet-fidelity-exps` (pushed; HEAD
`41e9670`-era). Read first:
- `design/phase17_freerouting_closure_plan_2026-06-10.md` — ALL measured
  results: the 10 residual diagnostics, the dead-ends table, the package
  post-mortem with the four mechanisms, and the `inner_link` sketch.
- `.claude/skills/freerouting/SKILL.md` — verification + what's dead.
- Floors (committed, honest, jar-independent): BQ fidelity ≤7,
  ground-truth ≤7, hot-loop ≤9, 6-layer ≤5, TPS61235 ≤2, TPS25810 0.

---

## 0. Mission (one line)

> Drive the BQ routed capstones from 7/7/9/5 unconnected to **≤2/≤2/≤2/≤2**
> (the BTST-class tail) with **0 DRC errors**, via deterministic
> `inner_link` copper — never by another zone/island variant — holding every
> existing gate (side fidelity 93.75/92.86/100 %, proximity, hot-loop L,
> DRC, byte-identity for recipe-less builds).

## 1. What the refusal set actually is (don't re-derive)

The invariant residue is U1's **WQFN-HR inner-row pads** + corner necks:
pads 9 (SYS), 15 (GND), 16 (SW), 17 (PMID), 18 (VBUS) — 0.2 × 1.0 mm pads
at 0.4 mm pitch whose inner ends open toward the package centroid. Verified
facts (closure plan doc has the numbers):

- **No track can attach**: corridor = pitch − pad width = 0.2 mm <
  width + 2·clearance at ANY profile (HDI 0.09 measured: refusals barely
  move, DRC errors explode to 26).
- **No zone fill can attach**: neighbour pads' clearance voids isolate the
  pad's own fill blob; `island_removal_mode 0` then deletes it.
- **No standard via can sit beside the row**: lateral gap = 0.4 − 0.3
  (via r) − 0.1 (pad half) = **0.0 mm exactly**, at every position along
  the pad. Only past the row (centre ≥ pad_end + 0.15 + 0.3) is open — and
  there the via no longer overlaps its pad.
- **The one geometrically-alive attach** is the composite: a pad-width
  (≤0.2 mm) stub straight out the pad's free end through its own corridor
  (measured DRC-legal), ending AT a via past the row. Stub terminates at
  the via — the fixed-copper rule holds, Freerouting never touches it.
- SDA (pad 12) and VPULL (R1↔R2) are **congestion**, not geometry:
  `rel_anchor_gap_mm=1.0` closed them (7→5).
- Also remember: GND/SW/islands are Specctra **plane nets — FR never routes
  them**; `stamp_fixed` post-import works only since the name-form fix;
  pre-stamped board copper is the reliable path; build-flag stamps are
  sequential (each generator's DRC probe sees the previous stamps), explicit
  capstone generators are NOT (they probe blind — a session-12 trap).

## 2. The work, sequenced (ratchet at every step)

### L0 — VERIFY the probe-fill semantics before building anything

Session 12's killer assumption: "kicad-cli DRC fills zones inside our
strategic-via DRC probes" was *inferred* from the field starving 3→0 under
grown islands — never verified directly. One scratch experiment
(`scratch/s13_probe_fill_20260610…py`, ~15 min):

1. Take a built BQ board (zones present, **unfilled** as emitted). Stamp a
   GND via inside a foreign island's outline-but-not-near-its-pads. Run
   `cli.drc` on the probe copy. Does a zone clearance violation fire?
2. Repeat after `cli.refill_zones(probe)`.
3. Conclude one of: (a) DRC auto-fills → every existing strategic filter has
   been fill-aware all along and the field starvation came from the
   *outline* (rule-area?) — find the real mechanism; (b) DRC checks unfilled
   zones as no-copper → our probes are fill-BLIND, and session 12's
   composite failures may have been probe artefacts — re-test the composite
   on a refilled probe before redesigning anything.

**Everything below is gated on L0's answer.** If (b), the very first fix is
`refill_zones(probe)` inside `_drc_filter_return_vias` /
`_rescue…` / spine / stub probes — then RE-MEASURE the session-12 composite
as-is; it may simply work on honest probes.

### L1 — the `inner_link` generator (no zones, three pieces of copper)

`generate_inner_links(bound, circuit, pcb_path, *, cli)` for designated
nets (new `WideNet.inner_link: true` recipe field — keep `inner_layer`
untouched; the two must not interact):

1. **Via at the IC pad** — ladder: pad centre → inner-end shifts → the
   stub+via composite (geometry above), each probed ONE AT A TIME against
   board + previously placed links (joint stamping of nearby candidates
   mutually collides and drops everything — measured).
2. **Via at the nearest companion pad** on the net (0805/1206 pads host
   0.6/0.3 vias trivially).
3. **A stamped wide In2.Cu track** between the two via centres (width from
   the recipe, default 0.5). In2 is pad-free — the probe should be clean
   almost always; if not, drop the link and report (never force).

Wire as `inner_links=True` build flag stamped sequentially AFTER
return/thermal (so its probes see them) — session-12's stub-carrying
plumbing (`stub_wires_out`) is in git history at the reverted commits if
needed (`git show 41e9670^ -- …/hot_loop.py` has the composite code to
salvage; it was reverted for instability, not wrongness).

Recipe fills: `bq25622_golden` + `bq25622` get `inner_link: true` for
PMID/SYS/VBUS (and SW if pad-16 isn't already served by its In2 plane via
the same ladder). GND pad 15 goes through the thermal-field GND-pad ladder
(also in the reverted commit) — same probe discipline.

Ratchet: after each net's link lands, re-route + DRC — accept only
monotone-or-equal unconnected counts and 0 errors. **Timebox: if two
consecutive cycles are not monotone improvements, STOP, document, revert to
floors** (session-12 rule, now explicit).

### L2 — the congestion pair (independent, cheap)

`rel_anchor_gap_mm=1.0` closed SDA + one SYS item for free (7→5, 0 err).
A/B it against the ratchets that matter: side fidelity (≥0.93/0.92/1.0),
proximity-or-floor counts, hot-loop L, board outline. If all hold, adopt
1.0 as the golden-recipe placer default (it's a placement knob, not a fab
knob). If any ratchet regresses, keep 0.5 and let inner_link carry the
session.

### L3 — t6 keep-out reshape (independent, small)

Removing `ko_L1_VOUT` measured t6 2→1 (the keep-out walls L1's VIN escape —
FR treats keep-outs as all-net walls). Production fix: clip the emitted
switcher keep-out so it does not cover the inductor's NON-victim pads'
escape corridors (the emitter already clips it off the IC courtyard —
extend the same idea to the anchored inductor). The remaining VOUT
fill-split is **package-bound on the RWL0009A** (margin / keep-out /
via-in-pad all refuted) — t6's honest target is **≤1**, not 0.

### L4 — floors, gates, docs

Tighten the five capstone floors to the new measurements; full freerouting
gate + the default suites + t6/t25 regressions; 600 dpi render eyeball;
update the closure plan; memory. Then **open the PR to main** — the branch
carries sessions 11+12 (side fidelity + stamp fix + honest floors) and is
overdue for review regardless of how far L1 gets.

## 3. What NOT to do (all measured dead — do not re-test)

Jar pinning (flat) · clearance/HDI tightening (errors explode) · escape
stubs alone (worse, both variants) · re-route iteration (ROUTE FAIL) ·
island margin growth (shifts the near-touch threshold + starves the field)
· F.Cu power islands (fill can't reach the pads; zone-gap DRC errors
unfixable by knobs — needs outline clipping, deliberately out of scope) ·
joint DRC-stamping of mutually-near via candidates.

## 4. Key files

| what | where |
|---|---|
| measured results + post-mortem | `design/phase17_freerouting_closure_plan_2026-06-10.md` |
| strategic generators + DRC filters | `kicad_mcp/authoring/recipes/hot_loop.py` |
| reverted composite/rescue code to salvage | `git log --oneline` around `41e9670` (pkg commits were never made — see `scratch/s12_pkg*_20260610/` boards + the closure doc's cycle table) |
| build-flag stamp seams | `kicad_mcp/authoring/__init__.py` (`_stamp_recipe_*`) |
| capstone floors | `tests/test_bq25622_genuine.py`, `tests/test_strategic_copper_generalizes.py` |
| recipe schema (add `inner_link`) | `kicad_mcp/authoring/recipes/{schema,binder,compiler}.py` |
| pad geometry numbers | closure plan §"residual-set diagnostics" + `_ic_pad_geometry` |

## 5. Environment

`FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java`,
`KICAD_BUNDLED_PYTHON=~/.local/opt/AppDir/bin/python3.11`. Default jar
(plugin 2.2.4) is fine — jar choice is measured flat. `/usr/bin/java` is
broken in this shell. Each build+route+DRC cycle ≈ 3-5 min; budget ~6
cycles for L1 and hold the timebox.

## 6. Risks / honest boundaries

- **The cascade is the headline risk, again.** Session 12 burned 4 cycles
  patching interacting zone/fill/probe layers. The defences are now
  explicit: L0 before building; one lever per measurement; sequential
  stamps only; the two-non-monotone-cycles STOP rule.
- The composite stub+via landed in only 1 of 3 session-12 cycles — if L0
  says probes were fill-blind, re-test it FIRST on honest probes; if L0
  says probes were already fill-aware, the composite's instability is
  unexplained and L1 must start with a single-pad micro-experiment (pad 17
  only, no other changes) before generalizing.
- BTST (C8 backside, B.Cu↔F.Cu) surfaced as an item in one island run —
  the backside boot cap's return needs layer-aware thinking that is NOT
  this session (long-standing deferral). It caps how low the floors can go
  (~1-2 on some configs); assert no-regression, don't chase it.
- Don't touch the side-fidelity packer, the recipes' side hints, or the
  island emitters — green, ratcheted, and not in the causal path.
