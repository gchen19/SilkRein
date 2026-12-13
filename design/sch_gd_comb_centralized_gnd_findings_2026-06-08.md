# Comb planner — centralized-GND tooth model (P3, 2026-06-08)

P3 from `design/sch_gd_next_session_kickoff_2026-06-08.md` + the Slice D deferred step
(`sch_gd_comb_slice_d_findings_2026-06-08.md`): *"relax the same-side-GND requirement so a
tooth can claim the board's single GND pad, so the comb works on real single-GND QFNs
(bq25622's left-side caps)."*

## The gap (probed)
A comb tooth pairs an IC supply pin with a GND pin **on the same side** (`side_gnd = [g for
g in gnd_pins if g[3] == side]; if not side_gnd: continue`). bq25622's U1 has its **single
GND on the RIGHT (pad 15)**:

| side | supply pins | same-side GND? | result (before) |
|---|---|---|---|
| R | VBUS (18), PMID (17) | yes (pad 15) | 2 teeth (VBUS→C1/C2, PMID→C3) |
| L | REGN (2), SYS (9) | **no** | **SKIPPED** — caps C4/C5 never comb |

## What shipped — the GND-via-GLYPH tooth
Routing the left caps' GND rail to the lone right-side GND pin would **cross the IC body**
(a `wire_through_body`). So a GND-less-side tooth instead terminates its cap GND pad at a
**standalone GND power symbol** (the global GND net) — electrically identical (GND is one
net, PWR_FLAG-driven) and gold-faithful (a far cap carries a GND symbol, not a cross-body
rail). The supply rail still reaches the IC supply pin on the same side.

- `_comb_replace_decaps`: a side with empty `side_gnd` now forms `gnd_via_glyph` teeth
  (supply pad aligned to the supply pin, cap outboard, `gnd_pin=None`, `gnd_net=`the cap's
  GND net). Same-side-GND teeth are untouched.
- `_emit_comb_teeth`: a `gnd_via_glyph` tooth emits the **supply rail only** + chains the
  cap GND pads; the existing outboard GND glyph connects that chain to GND. No IC-gnd-pin
  rail, no `(ic, gnd_pin)` in `handled`.

**Result (planner):** bq25622 now forms **4 net-correct teeth** — VBUS→C1/C2, PMID→C3
(same-side GND pin 15), **SYS→C4, REGN→C5 (glyph-gnd)**. No supply pin skipped.

## Emit measurement — honest result
Forced the comb onto bq (`_run_once(comb_planner=True, use_bypass_rail=False)`, since bypass
owns it by default) and scored the serialized artifact:

| build | lex (lethal,HARD) | overlay | crossing |
|---|---|---|---|
| no comb (baseline) | (0,0) | 0 | 0 |
| **OLD comb** (right-side teeth only) | **(3,3)** | **3** | 0 |
| **centralized-GND comb** (4 teeth) | **(3,3)** | **3** | 0 |

The centralized-GND teeth add **ZERO new shorts** (3→3): the left glyph teeth emit clean.
The residual 3 overlay (1 `power_glyph_on_body` + 2 `wire_over_power_glyph`) is **pre-existing
comb-on-bq dirt** from the RIGHT-side teeth (VBUS/PMID) in bq's dense QFN — present *before*
this change, isolated by stashing it. This is exactly **why bq is BypassCapRail-owned**: the
comb does not emit clean on a dense QFN, so bypass_rail (gold-clean) owns it.

## Conclusion + boundary
- ✅ The centralized-GND model **closes the planner gap** — the comb now forms net-correct
  teeth for **all** supply pins of a single-GND multi-side QFN, not just the GND-pin's side.
  The glyph teeth emit clean (no new shorts).
- ⛔ It has **no clean corpus use case today**: bq (the only real dense QFN) is bypass-owned,
  and the comb-on-dense-QFN emit carries pre-existing overlay shorts regardless. So this is
  **groundwork** (default comb-off, corpus byte-identical — mcu/four_sided are multi-GND so
  they form no glyph teeth and are unchanged), unlocking the model for a future **sparse**
  single-GND QFN that genuinely needs the comb over bypass_rail.
- **Next** (still deferred, per Slice D): (#2) comb↔bypass_rail arbitration — decide per-IC
  which motif wins (today bypass unconditionally claims a right-edge cluster), and only then
  does the comb ever emit on a real IC; (#3) the dense-QFN comb emit itself (obstacle-aware
  glyph/rail placement to clear the 3 right-side overlay shorts) — or accept that bypass_rail
  is the right owner for dense QFNs and the comb's domain stays sparse single-column / radial.

## Files
- `glue.py`: `_comb_replace_decaps` glyph-gnd branch + `_emit_comb_teeth` `gnd_via_glyph`
  handling. `tests/test_comb.py`: `test_comb_centralized_gnd_*` (9 pass; mcu/four_sided
  byte-identical by construction — they have a GND per side so form no glyph teeth).
- Render: `renders/sch_gd_comb_centralized_gnd_20260608/bq25622_centralized_gnd_comb.pdf`
  — left side C4(SYS)/C5(REGN) each with a clean standalone GND symbol (the glyph teeth);
  right side VBUS/PMID carries the pre-existing dense-QFN crowding.
- Oracles (scratch): `comb_centralized_gnd_probe_20260608.py`, `comb_centralized_gnd_emit_20260608.py`.
