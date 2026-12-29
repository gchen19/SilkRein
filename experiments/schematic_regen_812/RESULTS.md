# Schematic-regeneration benchmark: results (#812)

Run on 2026-12-25 under [`PROTOCOL.md`](PROTOCOL.md). Pipeline: `sch_to_spec` -> `build_project`,
`main` at `46b7fda8`, unmodified. Nothing in the pipeline was fixed. Per-build numbers are in
`results.json`; every failure and its cause is in `causes.json`.

## Result

**With default settings the pipeline redrew 0 of 5 schematics.** All five were refused within
1.4 seconds because a footprint was missing or could not be found, although only a schematic was wanted.

With checks switched off, three of the five gave a sheet inside the 30-minute limit. All three are
electrically the same circuit with no new ERC error. **None is as clean as the original drawing.**

| | project | parts | default settings | checks off, as far as needed | same circuit | new ERC errors / warnings | overlaps, original -> redrawn | crossings |
|---|---|---|---|---|---|---|---|---|
| S | pu2clr/QN8066 | 10 | refused | sheet in 10 s (footprint check off) | yes | 0 / 0 | 0 -> 2 | 2 -> 2 |
| M1 | ZhiFun/FunHome | 17 | refused | sheet in 262 s (footprint check off) | yes | 0 / 8 | 0 -> 4 | 0 -> 0 |
| M2 | InzynierDomu/PhECMeter | 16 | refused | stopped at the 1,800 s limit | - | - | - | - |
| L | johnmgreenwell/demo-drivers | 47 | refused | refused with every check off | - | - | - | - |
| H | paeber/led-driver-starfish | 80, 3 sheets | refused | sheet in 490-501 s (every check off) | yes | 0 / 34 | 2 -> 29 | 23 -> 1 |

- Overlaps are the sum of the five overlap kinds of the protocol. Ten of the 35 on the redrawn sheets
  are boxes whose ink meets nowhere, or only in a dot where the two marks connect (cause 7).
- H lost 22 of its 23 wire crossings, and its three sheets became one flat A1 sheet.
- Each build ran twice. Outcomes, specs and scores were identical, and delivered sheets matched byte
  for byte.
- The verdict is the default-settings column. The runs with checks off only show what comes next.

**What lies behind the first refusal.** The footprint check hides the later ones:
- M2: a second bad footprint, then the time limit.
- L: 42 parts without a footprint, then four unnumbered pins.
- H: seven parts whose footprint does not resolve, then a shield pin with no pad, then a wire drawn across pins.

**M2 outside the benchmark.** Without a time limit it finishes in 2,164 s: same circuit, 0 new
errors, 9 new warnings, overlaps 3 -> 10, crossings 5 -> 0. With a 600 s build budget it finishes in
598 s: same circuit, 0 new errors, 8 new warnings, overlaps 3 -> 14. So four of the five can be drawn
given time and with checks off. L cannot, at any setting.

## The scorer, and why to believe it

`scorer.py` uses KiCad's own netlist and ERC plus its own geometry, and shares no code with the
pipeline. It was frozen by SHA-256 before the pipeline was run on any benchmark project, and the hash
was unchanged at the end. (It was frozen again later, see below.)

- 209 of 209 seeded cases gave the required answer: errors were caught, harmless changes stayed silent.
- A separate reviewer attacked it before the freeze and found 13 defects. Eleven were repaired; the
  other two lie outside the protocol and are listed in `scorer.py` as things it cannot see. The proof
  was then run on a new random seed.
- Each of the five originals scored zero against itself, twice.

Known limits:
- Only one of the 12 hosts for the seeded errors was hierarchical, and two were KiCad 6 files. Buses,
  sheet files used more than once and stacked pin numbers such as `[1-3]` are covered by unit tests
  only.
- The 209 cases leave out seven sites where KiCad's own output did not confirm the expected answer: one
  where moving the sheet changed KiCad's ERC, three net renames, and one each of N2, X2 and E2. They
  were scored separately and no wrong answer was found.
- A dangling label that is renamed counts as one new and one fixed error. Known, not repaired.
- **Known before the freeze, its effect measured only afterwards, not repaired:** overlaps are judged on
  boxes, as the protocol says, so an empty corner of a symbol counts. Leaving out the ten pairs of
  cause 7 gives S 0, M1 1 and H 24 instead of 2, 4 and 29. M1 and H still fail. S would have no overlap
  left and would then count as clean as its original. (A strict ink test would also drop F080, two
  labels 0.05 mm apart, and give H 23.)
- It does not see two names that end up side by side and read as one word.

## Causes

Counting each pair of identical runs once, there were 87 single failures: 10 combinations of project
and setting without a sheet, 42 new ERC warnings, and all 35 overlaps on the three redrawn sheets (the
originals had 2, both in H). They were grouped into causes, and separate agents then tried to refute
each one by changing only the suspected cause in a scratch copy. Refuters who proposed a new cause did not judge it; four more
agents did, in a second round.

| failures | count |
|---|---|
| with a cause that held up | 69 |
| cause real, but its share of the blame is not settled | 13 |
| no surviving explanation | 5 |

Several confirmed causes are joint: two things are needed, and removing either clears the failure.

### Why no sheet comes out

**1. The footprint check refuses the schematic too. Confirmed; a design choice.** (5 failures)
`strict_footprints=True` stops the build while the spec is read (`spec_parse.py:778`, `:783`;
`library_footprint.py:321`). The field is empty on 9 of 10 parts in S, 1 of 16 in M2 and 42 of 47 in L;
the name does not resolve for 1 part in M1, 7 in H and 1 in M2. Turning off this one option removes the
refusal in all five, and is enough for a sheet on S and M1. The drawing does not need the footprint:
M1's sheet is byte-identical when the real one is supplied. `strict_footprints=False` is the documented
setting for schematic-only work.

**2. M2 is too slow, because two costs multiply. Confirmed as joint causes; blame shared with the
harness.** (2)
After its rescue steps the search tries 16 part shifts, each as two whole-sheet builds, and keeps none
(`open_lanes.py:573`). Each build also spends about 30 CPU s placing power symbols
(`power_glyph_refine.py:186`). Skipping the 16 trials gives the same bytes in 846 s. Keeping them
and making the power-symbol step cheaper (two speed-ups together) gives the same bytes in 1,283 s. The
pipeline documents that it has no default time limit, and `run.py` passed no budget.

**3. L has four unnumbered pins, and the reader loses their names. Confirmed; blame shared.** (2)
U8's pins have no number in the original, which KiCad reports as an error. KiCad's netlist still names
each pin, but `sch_to_spec.py:102` keeps only reference and number, so four nets claim one pin and
`spec_parse.py:613` refuses. Numbering the pins, or reading the names, gives a correct sheet.
**The reader does not warn.** It returns `ok: true`, `exact: true` and no warnings, while its own detail
counts 3 shorts and 3 opens. Exchanging clock and data at U8 gives the identical spec. The refusal that
follows is what prevents a wrong schematic.

**4. H's shield pin is S1, the installed footprint calls it SH. Confirmed, but not sufficient; a design
choice.** (1, together with 4b) The author's own board has pads named S1; every USB-C footprint in the
installed KiCad library uses SH. `pad_binding_gate.py:53` refuses the mismatch. A `pin_map` gets past
it but also renames the pin in the schematic, which is then not equivalent.

**4b. A late repair draws a wire across pins on H. Confirmed; a pipeline defect.**
With cause 4 out of the way, H is refused for a wire on pins that the pipeline itself has just drawn.
Moving a wire off J1's body (`member_body_repair.py:240-248`) puts it across the connector's pins. Three
things have to coincide: the router protects only the first 2.54 mm of a pin and these are 5.08 mm long
(`maze_router.py:327`); the repair's score does not count wires on pins (`glue_stages_hygiene.py:401`);
and the pass that clears pins has already run. Changing any one of them delivers H.

### Why the sheets are less clean

**5. One global label per net, the others local. Confirmed; a design choice.** (42 warnings)
`one_global_label.py:808` does this so that schematic and board agree on net names. The delivered
project file silences the rule, so a user does not see these warnings. The existing option
`single_sheet_global_labels="follow"` gives no warnings. On M1 it costs nothing: no name conflicts, same
overlaps. On H 12 name conflicts remain (56 by default) and overlaps rise from 29 to 31.

**7. Boxes overlap; the ink meets at most where the two marks connect. Confirmed; blame shared with the
scoring rule.** (10) Nine of the ten are power flags. The pipeline puts all nine on another mark's
anchor: seven through `flags.py:69` and `pwr_flag_unstack.py:298`, and two probably through
`glue_stages_hygiene.py:996` (read, not traced). The tenth, F062, is a label beside the empty corner of a
round transistor symbol. On 47 hand-finished reference sheets, 90 of 101 flags stand alone. Moving
seven of the pipeline's nine removed their seven failures at no cost. The flag placement was found by the
refuter; no second agent has checked that half.

**9. Leftover sheet names turn H's ground into 48 labels. Confirmed as one of two joint causes; a
pipeline defect.** (3) The sheet is drawn flat, but the spec still names sheets, so ground counts as
crossing between them (`wire_label.py:123`). The three overlaps also need the power-symbol placer not
to see labels: its map holds bodies, pins and titles only (`glue_stages_wire.py:199-202`), unless the
option `power_avoid_wires` is on, which is not the default. Fixing either clears them.

**6A. The horizontal pass cannot choose a side. Confirmed; a pipeline defect.** (2)
It compares rotation 0 with 180, which give the same outline (`wire_label.py:303`). A real left/right
choice removes both failures, but with that change alone the sheet's total rises from 29 to 30.

**10. M1's DHT11 label on a resistor. Confirmed; a design choice.** (1)
The pipeline sees the overlap but calls anything under 0.5 mm² cosmetic (`boundary_score_model.py:422`),
so two passes that would repair it never start. The visible harm is small.

**8B, in part. J90's body is missing from the hop router's obstacles.** (1) This lets
the one wire run through a connector (F061). Adding the body removes it, by turning that net into labels.
The late repair then lets the wire stand, because it ignores runs of up to 5.08 mm inside a body
(`member_body_repair.py:46`); removing that allowance also clears F061, but the total rises to 30. The
wider claim was refuted, see below.

### Not settled

Two gaps are real, and closing either one removes its failures. For all four failures of 6B and at least
four of the eight of 8A, a different change removes them too. H is the only sheet with these failures, so
it cannot decide between them. For two of 8A (F071, F074) no second cause was found; they are counted
here because the verdict was given for the group.

**8A. No wire-drawing step on a flat sheet knows where label text is.** (8 failures;
`glue_stages_wire.py:491`, `glue_stages_hygiene.py:62-63`) Reserving every label's final box clears
all eight, and the total falls from 29 to 23. Part of that gain is nine more nets drawn as labels
instead of wires. For four of the eight, a later step also turned the text onto a wire that
had been clear.

**6B. The last label flip does not count labels crossed by foreign wires.** (4 failures;
`struck_label_flip.py:158`) Counting them takes the total from 29 to 25. But `label_uncross.py:324`,
the pass meant to repair this, has no pose to offer these labels; giving it some takes the total to 21.

F069 is in the same position, between 6A and `label_uncross`.

### Refuted

- **6. "The side a label reads to is never properly checked."** Offered for 11 failures. Two separate
  faults explain some of them (6A, 6B). For five, the other side is taken as well, so a check would not
  have helped: F059, F060, F063, F077, F080. These five have no surviving explanation.
- **8. "Gaps in the hop router's obstacle list (label text and the net's own connector) are the whole
  cause of ten failures."** The gaps exist (8A, 8B), but filling them in that router alone leaves two of
  the ten. Unrelated changes alone removed up to six of them,
  so "it went away" proves little on H.
- **8B. "The hop router leaves out the bodies of a net's own parts"**, as the cause of five failures.
  It holds for F061 only; it helps to trigger two others.
- **8C. "Labels made after routing cannot be reserved for."** They can: a guess of one label at each pin
  of the net removes all three failures.

## Issues, and a second look on newer code

| cause | issue |
|---|---|
| 1 footprint check | #909 |
| 2 M2 too slow | #910 |
| 3 unnumbered pins | #911 |
| 4 shield pin S1 or SH | #912 |
| 4b wire across pins | #913 |
| 5 one global label per net | #159, already open; measurements added there |
| 6A horizontal pass | #914 |
| 7 power flags on another mark | #915 |
| 9 leftover sheet names | #916 |
| 10 label on a small resistor | #917 |

Before these were filed, S, M1, L and H were built once more on `main` at `bad76ec1`, 135 commits later.
Every outcome and every count was the same; the sheets of M1 and H were byte-identical. S was laid out a
little differently, with the same two overlaps. M2 was not built again. This is not part of the benchmark
result.

## Seen on the way, not tested as causes

- The build's tool text says a footprint refusal names every bad part. It names at most the first, and for
  a name that does not resolve no part at all.
- `KICAD_FOOTPRINT_DIR` takes one directory. Two are ignored without a message.
- Seven of H's net names contain a slash. KiCad's parity check still reports them as different on the
  schematic and the board (`LED Driver/PWM1` against `LED Driver{slash}PWM1`): 14 of H's 56 name
  conflicts. The other 42 are ground, renamed by cause 9.
- With U8's pins numbered and the footprint check off, L does build, in 544 s: same circuit as an
  original numbered the same way, 0 new errors, 33 new warnings, overlaps 14 -> 34, crossings 0 -> 1.

## Limits

- **Five projects show which failures exist, not how often they occur.** 65 of the 87 failures come from
  H, and most drawing causes were seen only there.
- M2 is an autosave copy that its author committed, and L has a symbol KiCad calls faulty. Both met the
  selection rules, which were fixed first, so they stayed.
- The experiments used prototypes to show causes. They are not tested fixes, and their totals come from
  one to three sheets.
- The refuters were separate agents, but of the same model family. Some read earlier evidence
  before their own runs had finished, and some briefly ran more processes than allowed. Wall times vary
  with machine load; identical bytes and CPU seconds are the stronger evidence.
- The two M2 runs outside the benchmark were made by the benchmark's author. A refuter repeated the one
  without a time limit and got the same bytes, in 2,882 s on a loaded machine. The 600 s run was not
  repeated.
- **Locked data:** while grouping failures, a file search opened one footprint file of a TEST project of
  `hier_corpus_157`, and a text search printed summary rows of that corpus's `results.md`, TEST projects
  included. Neither was used here.

## Frozen again on 2026-12-29 (#1032)

The protocol says a scorer defect is reported, not repaired. This one was repaired on purpose, because it
makes a **new** run wrong and leaves these results as they are.

- **Defect.** KiCad 10.0.1 gives the places in its ERC report in hundredths of the millimetres it names.
  10.0.9 gives true millimetres. The scorer always multiplied by 100, so on 10.0.9 every item lay 100
  times too far out. Where power symbols share one reference and have no uuids of their own, the distance
  decides which symbol is meant, so the comparison could show errors that are not there.
- **Repair.** `erc_unit` in `scorer.py` measures the unit from the sheet: it takes the one that puts the
  items beside what is drawn there. When neither does, the ERC is "not checked". KiCad's version number is
  not used, because the release that changed the unit was not looked up.
- **Evidence.** All 116 reports in this repository that have places and lie beside their sheet are read
  right: 104 of 10.0.0 and 7 of 10.0.1 in hundredths, 5 of 10.0.9 in millimetres.
- **These results.** On a report in hundredths the new scorer does the same arithmetic as the old one, and
  on four pairs of sheets from the repository both gave the same ERC comparison, places included. The
  issue records that the 26 full builds, scored again on 10.0.9 with the old scorer, gave the same
  `results.json` byte for byte. They were **not** scored with the new one: the full builds are not in the
  repository, and `test_data/builds.json` holds counts only, no places.
- **Proof, repeated only in part.** On KiCad 10.0.9 with the new random seed 1032, 185 of 185 seeded cases
  gave the required answer, in every class, and the three stand-ins fared as they should. This used the 4
  hosts that are in the repository. The 8 hosts that `seeds.py fetch` downloads were left out, so the full
  proof of section 4 has **not** been repeated for this version.
- `scorer.lock.json` keeps the first freeze and its proof under `earlier`.

## Run it again

From the repository root, with KiCad 10 installed. `corpus.py` fetches the projects named in
`manifest.json`; `run.py` refuses a scorer whose hash differs from `scorer.lock.json`, and an output
folder that already holds one of its builds. Each script's docstring gives its arguments.

`test_data/builds.json` holds the 26 builds behind these results, reduced by `reduce_builds.py` to the
counts, stages, times and refusals that `collect.py` reads; `test_harness.py` checks that they still give
`results.json`. The redrawn circuits are not in it: `corpus.py` and `run.py` make them again.

Four faults of the harness were corrected after these results. A build whose process died was left out
of `results.json`. A second run into the same folder could read back the first one's files. A scorer that
ran out of time ended the run and left a delivered build without a score. A refusal by `sch_to_spec` was
listed without its reason. None affected the results here: all 26 builds have their record, every
delivered one has its score, and collecting them again with the corrected script gives the same
`results.json`.
