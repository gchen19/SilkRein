# Monthly drift check, 2026-10-30 (SR-2301)

The first run of the drift check in `.claude/skills/judge-schematic/SKILL.md`. The 101 `sch_gd_emit`
goldens are rendered at three commits, the sheets whose drawings differ are paired, and they are judged
blind with the per-PR check: Opus 5.5, both orders (image and mirror), seeded sides, 8 pixel-identical
controls per comparison, sealed key.

| tag | commit | what |
|---|---|---|
| `now` | 43d069a5 | `origin/main` at run time |
| `m1` | d053bdbe | last `main` commit before 2026-09-30 |
| `r6` | 0ef4f617 | the base round 6 (SR-2229) ran on |

## Result

| comparison | sheets changed in git | changed in pixels | now wins | TIE | old wins | control false prefs |
|---|---|---|---|---|---|---|
| now vs m1 (a month) | 100 | 86 | **63** | 17 | 6 | 0 / 8 |
| now vs r6 (since round 6) | 100 | 29 | 5 | 11 | **13** | 0 / 8 |

262 ballots, **$2.99**, 0 failures. Disagreement between the two orders counts as a TIE.

**The month is a large net gain.** The winning reasons are the finish-layer defects round 6 named:
value text sitting on a capacitor's lead (`100nF` on the ground wire: por_rc, ams1117, rc_lowpass,
t_filter, mcu_reset_pullup, transimpedance_amp, …), a PWR_FLAG drawn on top of its power arrow
(boot_strap_pullup, vref_caps, debug_header_updi3), net labels struck through by pin stubs
(tps546c23, i2c_bidir_ports, bias_string, mosfet_gate_drive), and stray junction dots (mcu_dec_bank).

**Since round 6 it is a regression, from one commit.** Every one of the 29 sheets that look different
traces to ab46b738 (SR-2230, PR SR-2237), and 12 of the 13 losses are that commit alone (three sheets also
carry SR-2015 commits). The loss reason is the same on all of them: the power symbol's net name
(`+3V3`, `+5V`, `VCC`, `VDD`) is now drawn centred over the arrow, and the arrowhead runs through the text.
Before, it sat beside the arrow. Confirmed by eye at the rendering resolution on series_vref and
usb_front_end_micro. Five of the month comparison's six losses are the same defect, so the month's
63–6 is net of it. Filed as **SR-2310**. The gates did not stop it: SR-2230 re-recorded these goldens
and merged green.

The 72 other golden diffs since round 6 don't change a pixel (coordinates of text KiCad does not draw
differently, field order, and the like). The pixel filter is what keeps a drift check cheap: judging
those would have bought 72 guaranteed TIEs.

## What a verdict can and cannot show

Opus alone, one pass. This is the per-PR instrument, not the three-judge round gate: it resolves about
±3 pairs in 44, so 63–6 is far outside the noise, and 13–5 on 29 is a one-sided sign test p ≈ 0.05. That
is borderline on its own; with one shared, visible cause behind 12 of the 13 losses, it is better
treated as a defect than as noise. A verdict is a legibility preference between two drawings of the same
fixture; the two tallies do not add (m1 already contains r6's change).

## Second human anchor (engineer's ballot, 2026-10-30)

20 of these pairs plus 2 identical controls, neutral ids, picked to separate judge from human (9
Opus-unstable, 3 Opus-TIE, 4 old preferred, 4 now preferred). Ballot, kit and per-pair table:
`judging/drift_2026-10-30/anchor_human/` (`harness/anchor_drift.py` prints it). Opus's vote is the
shared letter when both orders agree, TIE when they don't.

| category | agree | tie-move | flip | n |
|---|---|---|---|---|
| Opus unstable (→ TIE) | 6 | 3 | 0 | 9 |
| Opus TIE both orders | 3 | 0 | 0 | 3 |
| Opus preferred the older drawing | 1 | 2 | 1 | 4 |
| Opus preferred today's | 1 | 1 | 2 | 4 |
| **all** | **11** | **6** | **3** | 20 |

Controls: 0/2 false preferences. Batch 1 (SR-2139, round-4 pairs) had Opus at 8 / 11 / 1.

- **The "disagreement = TIE" rule holds up.** On the 12 pairs Opus didn't resolve, the engineer called TIE on
  9 and never picked a side Opus had picked in both orders.
- **The engineer only weakly confirms SR-2310.** On the 8 kit pairs from the round-6 comparison (every
  change there is SR-2230's power-name placement), the engineer called 6 TIE, preferred round 6 on 1 (flasher_astable, "VCC label is not
  overlapping") and today's on 1 (bus_with_third_consumer). Reason, four times over: "+3V3 label on left or top
  does not matter so long as there is no body overlap". Opus penalises text crossed by its own arrow; the
  engineer penalises text over a *body* or a *foreign wire*. SR-2310 is a real defect, but Opus weights it more
  heavily than this reader does.
- **Where Opus preferred today's drawing, the engineer agreed on 1 of 4** and preferred the month-old one on
  por_rc and t_filter. SR-2230 / the month moved capacitor values off their lead wires; the engineer prefers the
  value *close to its part*, even touching the lead ("the labels and values should be closer to the
  component"). On those two pairs, at least, the month's 63–6 credits Opus's criterion rather than this reader's.
  n = 4 is too few to re-rate the tally, but enough to read every value-placement win with that caveat.
- **What the engineer looks at that the prompt does not rank:** label and value proximity to the owning part;
  net labels used where a direct wire would show intent (adp5052, lmr33630, usb_front_end_micro); wires laid
  over a capacitor or symbol body (lm2662, tps25810, lmr33630); a motif not used (the LED in
  indicator_not_anchored). "Both are awful" appears on 7 pairs, a reminder that a pairwise verdict cannot
  say how good the better drawing is.

## Reproduce

Ballots, keys and reports: `judging/drift_2026-10-30/{m1,r6}/`; `pixel_filter.json` lists the
pixel-identical sheets; `run_judges.sh` is the submit/collect loop (idempotent). Pair images are under
the scratch dir it names and can be rebuilt with `render_sheets.py` → `compose_pairs.py --seed 2301
--controls 8` from the three commits' goldens.
