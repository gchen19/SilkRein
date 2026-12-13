# SR-3598 — defect-kind salience ballot (SR-3584 part B): pre-registration (2026-12-11)

> **If you are the engineer who will vote: stop here.** This file, `pairs.json` and `sealed/` say which
> drawing is which and what was changed. Open the ballot page first:
> `~/silkroute-eval-data/sch_ballot3_3598/kit/ballot/index.html`.

Written and committed before any answer exists. Nothing here is a result. The judge comparison was run
before the vote and is sealed outside the repo (see "Judge comparison"); no verdict of it is cited here.

## Why

Two human ballots say the judge and the rulers reward things a reader does not see. On SR-3281 the human
went 35 / 1 / 0 for head, and every reason named the crystal convention. On SR-3432, label-clearance
nudges from SR-2387 / SR-2310, the human went 0 / 36 / 0 (all TIE, "they're all the same") while the
judge picked head 26 times. The tier map that prices defects in sch_gd (`legibility_floor.KIND_TIER`,
with `LEGIBILITY_KINDS` the floor-ratcheted subset) was set by intuition. This ballot measures, **per
defect kind**, whether a human reader notices one instance of it on an otherwise clean sheet, so the
map can be set from data.

## The pairs (43)

Each defect pair is one clean shipped sheet against the same sheet with **exactly one** injected
defect. The clean side is the committed golden (`golden.emit_fixed` under the fixture's recorded combo;
`search.py` refuses unless its canonical form equals `kicad_mcp/tests/goldens/sch_gd_emit/<fixture>.canon.sch`).

**Base sheets (10).** None carries a LETHAL or HARD violation under `corpus_render.diagnose`.
Nine are searched for every kind: `common_source_amp` (discrete MOSFET stage), `opamp_sallen_key`
(op-amp filter), `mcu_quad_decoupling` (MCU + decoupling), `crystal_load_caps` (MCU + crystal),
`debug_header_cortex10` (SWD header), `usb_front_end_c` (USB-C + ESD + MCU), `ldo_3v3_board` (LDO +
headers), `flasher_astable` (two-transistor astable), `i2c_bidir_ports` (I2C pull-ups). The tenth,
`debug_header_bdm26` (BDM-26 header), is searched for `label_over_label` only: once same-text covers are
skipped (below), `usb_front_end_c` has no `label_over_label` candidate left, and the kind needs a third sheet.

**Kinds (13 × 3 instances on 3 different sheets = 39) + 4 controls.**

| ballot kind | floor tier (KIND_TIER) | in floor | diagnose tier | sheets | changed_frac |
|---|---|---|---|---|---|
| `inter_net_wire_crossing` | lethal | yes | lethal | opamp_sallen_key, crystal_load_caps, flasher_astable | 0.0151–0.0447 |
| `wire_on_body` | lethal | no | lethal | mcu_quad_decoupling, i2c_bidir_ports, ldo_3v3_board | 0.0059–0.0175 |
| `power_glyph_on_body` | lethal | no | lethal | common_source_amp, usb_front_end_c, debug_header_cortex10 | 0.0035–0.0053 |
| `inter_net_power_symbol_overlap` | lethal | yes | lethal | debug_header_cortex10, mcu_quad_decoupling, ldo_3v3_board | 0.0035–0.0111 |
| `wire_through_own_power_body` | hard | yes | hard | i2c_bidir_ports, opamp_sallen_key, crystal_load_caps | 0.0101–0.0344 |
| `label_over_label` | hard | yes | hard | debug_header_bdm26, i2c_bidir_ports, mcu_quad_decoupling | 0.0030–0.0078 |
| `label_inside_body` | hard | no | hard | usb_front_end_c, debug_header_cortex10, ldo_3v3_board | 0.0038–0.0053 |
| `label_over_annotation` | hard | yes | soft | common_source_amp, flasher_astable, usb_front_end_c | 0.0036–0.0091 |
| `annotation_over_foreign_body` | hard | yes | hard | common_source_amp, opamp_sallen_key, crystal_load_caps | 0.0089–0.0119 |
| `label_over_pin_text` | soft | yes | hard/soft | flasher_astable, usb_front_end_c, ldo_3v3_board | 0.0042–0.0087 |
| `annotation_over_annotation` | soft | no | soft | common_source_amp, mcu_quad_decoupling, crystal_load_caps | 0.0043–0.0406 |
| `unconnected_wire_endpoint` | untiered | no | hard | debug_header_cortex10, opamp_sallen_key, i2c_bidir_ports | 0.0031–0.0043 |
| `wire_detour` | untiered | no | soft | flasher_astable, usb_front_end_c, opamp_sallen_key | 0.0082–0.0250 |

"floor tier" is `KIND_TIER`'s tier (in floor = in `LEGIBILITY_KINDS`). "diagnose tier" is what the eyeball
lens actually reported on the injected sheets; where the two differ (`label_over_annotation`: KIND_TIER
hard, diagnose soft; `label_over_pin_text`: KIND_TIER soft, diagnose hard on `flasher_astable`) both are
reported. `changed_frac` is the SR-3584 salience measure (below).

**How a defect is injected.** `inject.py` edits a copy of the clean `.kicad_sch` text with ops recorded in
`pairs.json` (`reroute` a wire, `add_label` of an existing net name on that net's wire, `move_field` a
Reference/Value, `rotate_power` a glyph about its pin, `add_power` a rail glyph). Generators propose,
the scorer decides: a candidate is kept only when `diagnose` reports the intended kind as **new** and
**no other new violation at soft or above** — with one tolerated companion, `wire_crosses_annotation_band`
(SOFT; KIND_TIER's own note records it as benign, SR-1802), which a rerouted wire picks up when it passes a
caption. `select_pairs.py pick` draws 3 sheets per kind (least-used sheets first, ties and the candidate
within a sheet seeded `"3598:defect-kind-salience"`), re-verifies each, and records per pair:

- **connectivity:** kicad-cli's netlist of the injected sheet equals the clean one's (net name → pin set)
  on all 39. No deliberate connectivity exception is on the ballot. Note: `power_glyph_on_body` is a rail
  glyph whose pin touches nothing (it adds no connection, it only reads as one), so ERC would report an
  unconnected power pin there; the netlist is unchanged.
- **scorer:** `scorer_kind`, `scorer_tier`, and every new violation (`scorer_new`, cosmetic ones included).
- **salience:** `changed_frac`, `changed_ink`, `regions`, `largest`, `below_floor`.
- **eyeball:** every injected render was looked at (clean / defect crops + the whole sheet), the defect
  drawn where intended on all 39. The eyeball rejected an added label laid over an existing label of the
  **same text** (nRESET over nRESET, BOOT0 over BOOT0): it reads as one doubled word, not as two nets'
  labels on top of each other. The rule was made general (`select_pairs.same_text_cover`) and every such
  candidate is skipped, of any kind; a skipped draw takes the next candidate of the same sheet and kind,
  so the seeded stream does not move. The 12 skipped candidates are listed under `rejected` in
  `pairs.json`.

**Not on the ballot:** `wire_over_pin_stub` (KIND_TIER lethal). On every sheet each reroute that crosses
a foreign pin stub is also scored `wire_through_body` (the stubs here are 1.27–2.54 mm, so a wire across
one passes the body edge too); no candidate carries it alone. A motif drawn as scattered labels
(motif-off build) is not here either: it changes far more than one thing, and SR-3281 already measured
the crystal convention (35 / 1 / 0).

**Controls (4):** pixel-identical, the clean sheet on both sides, sheets drawn with the same seed.

**Salience.** Every defect pair scores **below** SR-3584's floor (`changed_frac` < 0.065; range in the
table). That floor was calibrated on two ballots of whole-sheet layout changes; a single local defect is
a small share of the sheet's ink by construction. Below-floor pairs are kept: whether a human sees them
is the question, and this ballot is also the first test of the floor on defects rather than on layout.

**Presentation.** `build_ballot.py` shuffles the order and tosses A/B with seed
`"3598:defect-kind-salience:key"`; the result is `sealed/key.json`, committed here (as SR-3281 / SR-3432
did). The page is ballot 2's: whole sheet per side at one shared scale, zoom/pan linked, the judge
prompt's three priorities and TIE rule verbatim. `leaks()` refuses a page or image name that names a
side, a kind or the source.

**One change of instruction from ballots 1–2: judge at normal viewing.** The page says to read the
whole sheet at the fitted view, not to search for differences at full zoom, and to answer Tie when no
difference was noticed at the fitted view (zooming to check something already noticed is allowed). Why:
on the SR-2301 drift anchor, where the reader was primed and zoomed in, 6 of 17 sub-floor pairs drew a
human pick; a reader told to hunt picks up sub-floor label fixes. The question here is what a reader
notices, not what a reader can find.

## What will be reported (`score_ballot.py`)

1. **Controls.** False preferences; the ballot is **valid** if at most 1 of 4 controls is preferred.
2. **Per kind** (n = 3): the human's clean / TIE / defect count and the **detection share = clean picks
   / 3**. A kind is **noticed** when the share is ≥ 2/3, **not noticed** when ≤ 1/3.
3. **Against the current tier** (pre-registered flags):
   - a kind whose current tier is **LETHAL or HARD** and whose detection share is **≤ 1/3** is flagged
     **"re-tier down"**;
   - a kind whose current tier is **SOFT, COSMETIC or untiered** and whose share is **≥ 2/3** is
     flagged **"re-tier up"**.
   The current tier is KIND_TIER's; a kind outside KIND_TIER (`unconnected_wire_endpoint`,
   `wire_detour`) is compared by its diagnose tier (HARD and SOFT respectively), and that is printed.
   A flag is a finding for the tier-map decision, not an automatic change; with n = 3 per kind a flag
   rests on 3 answers and will be reported as such.
4. **Salience vs detection, reported only:** every pair's `changed_frac` next to the human's answer,
   and the detection rate below and above the floor. No threshold is fitted on this ballot.
5. **Reasons** per kind, and time (reported only).
6. **Pooled:** the human's clean / TIE / defect over the 39 defect pairs. A defect side chosen as
   better is listed with its reason.

## Judge comparison (sealed)

`judge_sealed.py` ran the per-PR judge protocol (judge-schematic skill) on the same 39 defect pairs
before the vote: Opus (`claude-opus-5-5`), both orders (disagreement = TIE), compose_pairs.py's own 4
pixel-identical controls, `--no-salience-floor` so every pair is judged. Budget: $3 for the whole run, held as a rolling cap (each
of the four batch calls gets $3 minus what the earlier calls actually spent, and is refused if its worst
case does not fit); a ballot missing after one pass (refused, truncated) is not re-bought. Ballots, spend and verdicts are
under `~/silkroute-eval-data/sch_ballot3_3598/sealed/judge/`, outside the repo and outside the kit;
`score_ballot.py` reads `verdicts.json` only after the answers are in and prints, per kind, the judge's
clean / TIE / defect next to the human's, and human–judge agreement (reported only).

## How it will be read

- Kinds the human does not notice at normal viewing, whatever their tier, are the ones the rulers and
  the optimizer should stop paying for; kinds the human always notices are the ones that must not be
  traded away (SR-3584, "What would change in the algorithm").
- If the human notices kinds that are all below the SR-3584 floor, the floor is too coarse for defect
  pairs (it was calibrated on layout changes) and that is reported against SR-3584; it is not re-fitted here.
- If no kind is noticed, the result is "single local defects on clean sheets are not salient at normal
  viewing" — itself an answer to what the objective should spend on.

The answers file stays out of the repo (`~/silkroute-eval-data/sch_ballot3_3598/kit/answers/`).
