# sch_gd SR-1548 step 1 — the two-judge VLM baseline of the selector's picks (2026-09-14)

**Why this exists.** SR-1548 flips the ink-overlap ruler into the selector's frame. Its own
record says the naive flip "moved picks to worse sheets", and its acceptance calls for
per-pick adjudication on renders. This baseline is the "before" for that adjudication:
every corpus fixture's recorded pick vs `{}` (and vs the hand reference), judged blind by
two independent judges on today's `main` (`c313a117`). After the flip, `sheet --prev` carries
every judgment whose two sheets are byte-identical, so only the picks that moved need a
judge.

Ledger: `kicad_mcp/tests/goldens/audit_selector_vlm/baseline.jsonl` (143 rows, both
judgments, lex under `production` + `eyeball`, no local paths).

## Method (`scripts/audit_selector_vlm.py`, extended here)

- `sheet` over all 101 fixtures with a recorded combo: 142 emits + 42 hand references,
  rendered cropped at 150 dpi. 1264 s cold; with the emit and render cache a re-score takes
  seconds.
- **Two judge slots.** `vlm` sees each pair in the recorded (coin-flip) order. `vlm_b`
  sees the same two panels **mirrored**. Answers are stored in the recorded order, so a
  position bias shows up as disagreement instead of agreeing by accident.
- **Blind views.** Exported images are `views_<slot>/<key>.png`. The render path names the
  fixture and `pick_vs_empty`, which would tell the judge a pick is on the page. The SR-1554
  first pass exported those names; the leak is fixed here.
- **Consensus.** Agreeing judges give the shared preference at the lower confidence;
  disagreeing ones give `contested`. Reports read the consensus with `--judges vlm,vlm_b`.
- **Judges.** 12 blind general-purpose agents, 6 batches per slot. No API key on this box.
- A hand reference that doesn't parse drops only its own comparison. Before this fix, the
  broken `tps56a37/good_placement.kicad_sch` (SR-1625) threw away that fixture's pick-vs-`{}`
  row.

## The judges

| | value |
|---|---|
| comparisons both judged | 113 (30 more are byte-identical, never judged) |
| agreement | **0.805** |
| agreement excluding ties | **0.904** |
| opposite verdicts (pick vs other) | 9 |
| LEFT rate as each judge saw it | A 0.553 · B 0.418 |

- 0.904 excluding ties is above SR-1553's crop-level inter-judge ceiling (0.86). Whole-sheet
  preference is easier to agree on than per-overlap tiers.
- The two judges lean opposite ways on position (55% vs 42% LEFT), so mirrored consensus
  cancels the bias.
- 18 of the 19 contested rows have at least one **low-confidence** answer, which means the
  judges disagree where they say they are unsure.

## Result — consensus (both judges), `production` lens

| comparison | rows | pick | tie | other | identical | contested | pick wins | pick wins or ties | ruler agrees |
|---|---|---|---|---|---|---|---|---|---|
| pick vs `{}` | 101 | **38** | 4 | **10** | 30 | 19 | 0.731 | 0.808 | **0.519** |
| pick vs hand | 42 | 15 | 2 | **22** | 0 | 3 | 0.385 | 0.436 | 0.615 |

Under the `eyeball` lens the only change is "ruler agrees" on pick vs `{}`: **0.558**.
Blind spots at confidence >= medium: **21** production, **16** eyeball.

## What it says for SR-1548

1. **The selector mostly helps.** Where the pick and `{}` differ and the judges agree, the
   pick wins 38 to 10.
2. **The ruler barely predicts which sheet reads better.** On the 52 agreed pick-vs-`{}`
   rows it matches the judges 52% of the time (56% eyeball), close to a coin toss. This
   whole-sheet number is the one SR-1548 should raise, alongside `calibrate_scorer`'s
   per-overlap selector floor.
3. **The 10 fixtures where the judges prefer `{}`** are the list the flip must not grow,
   and should shrink:

   | fixture | confidence | ruler prefers | pick lex (prod) | `{}` lex | judge A's reason |
   |---|---|---|---|---|---|
   | signal_bus_crossing | **high** | pick | (0,0,0,6) | (3,0,0,0) | crossing wires, text over wires (**SR-1626**) |
   | bjt_current_mirror | medium | `{}` | (0,0,0,3) | (0,0,0,2) | part value over transistor body |
   | i2c_bidir_ports | medium | `{}` | (0,0,0,6) | (0,0,0,5) | SDA/INT labels over resistor bodies |
   | t_filter | medium | pick | (0,0,0,2) | (0,0,0,3) | L2 value over C1 value |
   | mcu_dec_bank | low | `{}` | (0,0,8,6) | (0,0,8,5) | C3 value next to C4, crowded DEC labels |
   | mosfet_high_side_switch | low | `{}` | (0,0,0,5) | (0,0,0,2) | DRAIN over RL, 1k over the wire |
   | opamp_sallen_key | low | tie | (0,0,4,4) | (0,0,4,4) | 100nF over Cvp |
   | push_pull_output | low | tie | (0,0,0,1) | (0,0,0,1) | Q2 label on the OUT junction |
   | qspi_flash_quad | low | pick | (0,0,17,1) | (0,0,18,5) | cap values over cap bodies |
   | tps7h4012 | low | pick | (0,0,3,19) | (1,0,3,19) | bottom R/C cluster overlaps |

   Four of them (bjt_current_mirror, i2c_bidir_ports, mcu_dec_bank,
   mosfet_high_side_switch) are picks the ruler **also** rates worse than `{}`. They are
   SR-126's cosmetic-margin cases, and the judges agree with the ruler there.
4. **Hand references still beat the selector 22 to 15.** The recurring reasons (value text
   over a body or over the subsystem title, text outside the frame, detached values) are
   SR-1626 item 3.

## Findings filed

- **SR-1626**: signal_bus_crossing's clean `{}` is priced 3 LETHAL. led_single_source's `{}`
  draws a lookalike short (the PA0 wire ends on the +3V3 junction; the netlist is correct,
  checked with `kicad-cli`) and scores better. Plus the opamp-family hand-reference pattern.
- **SR-1605** (max38641) **confirmed** by the second judge.
- **SR-1625**: `tps56a37/good_placement.kicad_sch` doesn't load in KiCad (one extra `)`,
  since 2026-06-16). Every hand-reference consumer skips it silently.

## How SR-1548's flip uses this

```bash
cd kicad_mcp
# after the flip + re-selection (combo goldens re-recorded on the branch):
python scripts/audit_selector_vlm.py sheet --out <dir> --prev tests/goldens/audit_selector_vlm/baseline.jsonl
python scripts/audit_selector_vlm.py judge <dir>/audit.jsonl --export               # moved picks only
python scripts/audit_selector_vlm.py judge <dir>/audit.jsonl --export --slot vlm_b
#   ... two blind judges ...  then --ingest each slot
python scripts/audit_selector_vlm.py report <dir>/audit.jsonl --judges vlm,vlm_b --lens production,eyeball
```

Accept the flip on the fixtures whose pick moved only if the consensus prefers the new pick
over `{}` at least as often as the baseline's 0.731, and no row flips from pick to `{}` at
confidence >= medium without an adjudication note.

⚠ Caveats: agent judges, not people; 150 dpi, so dense sheets are downscaled in the
judge's view; 19 contested rows carry no verdict. Treat single low-confidence consensus rows
as noise.
