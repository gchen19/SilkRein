# A gate train for the rules engine: re-evaluation and draft scoreboard (2026-12-27)

Question from the owner: the schematic path is moving from the motif solver (`sch_gd`) to the rules engine (`rule_layout`).
What should happen to the `sch_gd` gate train?

Measured on `main` at `89567455` with KiCad 10.0.9. Tools and rows: [`experiments/rules_train/`](../experiments/rules_train/README.md).
**The definition in section 4 is a draft. No train or product file was changed; the one CI change is the fix of section 3.**

## 1. Answer

1. **The old train cannot see the rules engine.** None of its 18 test files goes through `build_project` or mentions
   `rule_layout`, and no code it runs reaches that package. #808 changed 37 `rule_layout` modules, ran the full train twice and got the
   same counts both times.
2. **The more urgent hole is on pull requests.** A small change to `rule_layout/` can merge with 2 of the engine's 35 test files run
   (section 3). That is a small change to a CI script.
3. **Choose the train by path** (section 2). "Old train for `sch_gd` only" is not quite right: the two engines share about 57 modules.
4. **A scoreboard for the new engine works.** 149 real circuits in about 15 minutes on 4 cores, the same bytes when run again. It notices an engine
   broken on purpose.
5. **Where the engine stands by the draft definition:** 103 of 149 sheets usable (69 %), 32 for a person to look at, 9 not usable, 4 handed
   back to the old engine, 1 not measurable. The original authors' drawings get 52 % by the same ruler.
6. **A new fault turned up.** Listing the same circuit's parts in another order changes the drawing on 31 of 48 circuits.

## 2. Which train for which change

| change under `silkrein/schematic/authoring/` or its build stage | old train | rules train |
|---|---|---|
| `sch_gd/` | yes | no, except the ten modules below |
| `rule_layout/`, `part_identity/`, `sch/rule_bridge.py`, `rule_sheet_stage.py`, `sheet_layout.py` | no | yes |
| the rest of `sch/`, `lockfile.py`, and ten `sch_gd` modules the rules engine uses | yes | yes |
| the build stage both share: `project_builder*`, `build_checks`, `caption_stage`, `circuit_erc`, `emit_scans`, `open_supplies`, `no_connect_gate` | as today | yes |
| the graders: `owner_rules.py`, the #812 scorer | as today | measure the baseline again, on unchanged drawings |

The ten: `_util`, `build_deadline`, `bypass_bank`, `ic_symbol_synth`, `layer1_geometry/wire_hygiene`, `scorecard`, `search_stops`,
`serialize_emit`, `serialize_frame`, `work_bound`. They have to move out before `sch_gd` can be deleted. The list comes from reading the code, not
from a trace of a running build. Of 37 commits that touched `rule_layout` since 2026-12-13, 36 touched neither `sch/` nor `sch_gd/`: none of those
needed the hour of the old train.

**When `sch_gd` is retired**, nearly all of its train goes with it. Worth keeping: `test_1742_symbol_field_justify.py`, about ten tests in
the scorecard and scaffold files that check the checkers on hand-drawn sheets, and the passive footprint check in `test_golden_harness.py`. The
*properties* the old train holds (same output every time, input order does not matter, netlist right, nothing fatal) need new tests on the
new engine, not ported ones. `sch_gd` still draws every sheet above 15 parts, every sheet of a hierarchy and every fallback, and no written
decision retires it. #13 is the open issue where that decision would go.

## 3. The hole on pull requests

`.github/ci_pr_scope.py` runs the full suite when the schematic emitter changes. Its pattern lists `sch_gd/`, `sch/` and
`project_builder`, but not `rule_layout/`, `part_identity/`, `rule_sheet_stage.py` or `sheet_layout.py`. Those changes go through import
matching, and most tests import the package, not the module that changed. Replaying it on merged pull requests:

| pull request | of the engine's 35 test files, run before the merge |
|---|---|
| #881, #934 | 2 |
| #932, #975 | 31, 33 |
| #808 | 35 |
| #771 | the full suite |

So big changes are covered and small ones are not. One module at a time it is worse: of the 44 test files that name the engine, the
matching finds 2 for the median module of `rule_layout/`. The full suite runs after the merge.

Two ways to close it: add the paths to the pattern (the full suite, about 11.5 runner-hours), or always select the engine's own tests
for them (the 35 files take 10.5 minutes on 4 cores, all green today). **The owner took the second; it is #1007**, and it selects every test file that
names the engine or checks that the engine drew the sheet.

The independent rule checker has a similar gap: its own 179 tests run in no CI lane (4 seconds, all green today).

## 4. DRAFT: what "usable" means

For the owner to mark up. The code is the block at the top of `report.py`; a changed definition regrades old rows without a new run.

| | a usable sheet | why |
|---|---|---|
| must | the netlist is the circuit's; no ERC error that the author's own drawing does not have | electrical |
| must | drawn by the rules engine, not handed to the old one | otherwise the sheet says nothing about this engine |
| must | O1 chip is a box, O3 op-amp feedback does not cross, O5 feedback wired, O17 crystal wired, O18 ground and supply symbols, O19 input filter wired | the owner's rules. Of the 12 sheets the owner turned down in #645, 10 had feedback, crystal, filter or ground wrong; of the 10 accepted, none |
| must | no wire on top of another net's wire | reads as a connection |
| limit | at most 2 overlaps of text and symbols | the 10 accepted sheets had 0 to 2 |
| limit | crossings, by joined pins J: usable up to max(3, J/10); not usable above max(3, J/4); a person looks at what lies between | **mostly a guess**, below |
| look | a wire over a symbol body | the counter mistakes the arrows of an LED for its body, so it cannot fail a sheet yet |
| report | O2, O4, O6, O7, O8, O9, O11 to O14, O16, O20 | the owner accepted sheets that miss O4, O6 or O16; the others were not tested that way |

**This list is not the one the build uses.** The build refuses a sheet, and hands it to the old engine, when the engine itself finds O1, O3, O4,
O5, O11 or O12 missed. Those sheets count as fallbacks here. But the file checker finds O4 missed on 7 sheets that shipped, 5 of them graded
usable by the draft. Should its O4 be a must too? The replay in section 6 speaks for it.

**Crossings can be bought with names.** An engine that joins more nets by label crosses less and passes, and most sheets the owner turned down in
#645 had named something that should be wired. The draft does not punish this. The scoreboard counts the nets joined by name on each sheet (394 here, 749 in the authors'
drawings), and `compare` prints the change beside the crossings.

J is the number of pins on nets with at least two pins. It is known before drawing and predicts crossings better than the part count.

**No evidence sets the crossing limit.** In the owner's only yes/no vote on whole sheets (#645, on the unmerged #647) all 10 accepted sheets had no
crossing, but so did 10 of the 12 rejected ones. What there is: the owner preferred a version with 0.22 crossings per pin to one with 0.59, let "wires up
to 3 crossings, names above that" stand for top pages, and decided in #966 that a plain crossing is not fatal. J/10 is only the upper quarter of
what human authors draw. The choice matters:

| limit | engine sheets over it (of 145) | human drawings over it (of 144) |
|---|---|---|
| 3 | 40 | 35 |
| 5 | 30 | 29 |
| max(3, J/10) | 36 | 32 |
| max(3, J/4) | 7 | 26 |

A vote on about 24 of the engine's own sheets, spread over size and crossings, "good enough to use, yes or no", would replace both guesses.

"Usable" here means that no known fault was found. Nothing measures composition, and most of the owner's remarks have been about that.

## 5. The scoreboard

One row per circuit, with the engine's drawing and the author's measured by the same programs:

```text
id, parts, joined_pins | drawn_by, why, cut_short, seconds, sha | netlist, erc_new
limits: crossings, wire_overlap, wire_body, wire_text, text_body, text_text, body_body
rules (read off the file): O1..O8, O16..O20     engine_rules (its own word): O1..O14     named_nets
human: limits, rules, named_nets
```

* **The path users get.** Sheets come from `build_project`, so captions, ERC and the choice of engine are included. A sheet the stage gives up is
  counted as a fallback and the old engine is not started. Today's `score.py` stops earlier and counts all four as drawn.
* **The engine does not grade itself.** Rules are read off the file by another program. On 8 sheet-and-rule pairs the engine says "met" and
  the file checker says "missed" (O2 four, O4 three, O7 one),
  and on 5 more it says that the rule does not apply or that it cannot tell. O9 and O11 to O14 have no second checker, so there the row has only the engine's word.
* **"Did not apply" is not "met".** The four states are never added up, and a rule that goes from met to n/a is reported.

### First baseline

| | all 149 | 3-9 parts | 10-15 parts | the authors' drawings |
|---|---|---|---|---|
| usable | 103 (69 %) | 58 (78 %) | 45 (60 %) | 75 (52 %) |
| look | 32 (21 %) | 13 (18 %) | 19 (25 %) | 13 (9 %) |
| not usable | 9 (6 %) | 2 (3 %) | 7 (9 %) | 54 (37 %) |
| not assessed | 1 | 0 | 1 | 3 |
| fallback | 4 (3 %) | 1 | 3 | |

* Not usable: too many crossings on 7 (`dev018` 66, `dev092` 40, `dev114` 28, `dev142` 19, `dev102` 18, `dev123` 16, `dev115` 10), one ERC
  error (`dev066`), one feedback pin joined to a supply symbol in place of a wire (`dev078`, which the engine itself does not report).
* Fallback: `dev026`, `dev083`, `dev084`, `dev129`.
* Crossings: 575 in all, against 1,273 in the authors' drawings. Overlaps of text and symbols: 7 against 346.
* O8 and O19 never applied, and O3, O5, O16 and O17 on nine sheets or fewer. **This corpus hardly tests those rules**; they need circuits
  written for them.
* The authors' column is a reference and not a target: many of these authors never meant to follow these rules.

### Does it notice a broken engine?

Twelve circuits, 200 crossings before:

| broken on purpose | crossings | sheets named as worse |
|---|---|---|
| the pass that swaps a tangle of wires for names is off | 483 | 2 (`dev010` 20 to 268, `dev146` 13 to 48) |
| a crossing costs the search nothing | 353 | 5, and a sixth as a small rise |

The circuits were picked partly because they are dense, so this shows that it can notice, not how small a fault it finds.

## 6. How much is chance

A run repeats exactly: all 145 sheets came out byte-identical in a second run, 142 of them under another hash seed as well. But a circuit is a set of parts and nets, and
the engine depends on how the set is written down:

| 48 circuits, seed 719 | same places | crossings differ | range | total |
|---|---|---|---|---|
| lists in another order (48) | 17 | 15 | -3 to +4 | 205 to 206 |
| signals with other names, supplies kept (32 have any) | 12 | 10 | -5 to +3 | 129 to 123 |

So on a dense sheet a few crossings more or less mean nothing. (Below 39 joined pins the order changed no count.) This decides how the
train may compare:

* **"Crossings may only go down, circuit by circuit" would fail good changes.** #932 was rightly merged with one sheet going from 14 to 19.
* `compare` lists a rise of up to 5 on a dense sheet apart, also when it tips the sheet to "not usable". It judges the sum against twice the
  chance spread of the sheets that changed: about 4 crossings for one sheet, 14 for ten.
* The fault itself deserves an issue. Reading the spec in one fixed order would make the drawing independent of the list order; a
  folded row of capacitors keeps the order of the spec on purpose, so that needs care. The old train has a test for this property; the new
  engine has none.

### Replayed on real work

The engine from just before #932 (`ab8bc3e9`) against today's `main`, which adds #932, #934, #974 and #975. The body of #932 lists by hand
what got worse, so it can check the scoreboard:

* 111 of 149 sheets are byte-identical. Crossings go from 589 to 575, the same drop of 14 that #932 reports.
* `compare` names every sheet that #932 lists for more crossings (082, 092, 104, 140, 142, 146) and the O2 newly missed on 128.
* It also finds one that none of the four mentions: on 079 the input capacitor of a regulator, wired between the connector and the regulator
  before, now stands 83 mm away with nothing to say what it serves (O4). I looked at both drawings and it is real. The engine does not
  report it, #932 calls the sheet "slightly worse", and its blind judge called it a tie.
* It names an O2 newly missed on 023 as well, which I did not look at.
* It does not see what #932 says of 143, wires that cross pin numbers: neither the #812 scorer nor the owner rules count that.
* Under the blocking rules of section 7 this change would have passed, 079 included, because O4 is not a must in the draft. With "a sheet that turns not usable" taken literally, 142 would have
  stopped it.

## 7. Proposed steps

1. **Now:** close the hole of section 3 (#1007, done on this branch), and reword the train rule in `CLAUDE.md` and `CONTRIBUTING.md` by path.
2. **Report only:** each pull request on a "rules train" path pastes `report.py compare`. #808, #881, #932 and #975 already drew these circuits before and
   after by hand; for a small fix such as #934 it is 15 minutes of new work.
3. **After the owner's vote:** make it block on a wrong netlist, a crash, a new fallback, a new ERC error, a must-rule newly missed, a sheet that turns
   not usable by more than a small rise in crossings, and a total that rises beyond chance. Everything else is named in the pull request and explained.
   The baseline is recorded again by the pull request that moves it, and each is also compared with the first one, so that small rises
   cannot add up unseen.
4. **Beside it:** planted faults for the file checker, one per rule, in the table #857 describes. Of 39 drawing faults we already have planted
   (`human_anchor_sch3_3598`), `owner_rules.py` sees 1; the #812 scorer sees 28.
5. **Later:** retire the motif tests once a decision on #13 says when.

## 8. Limits

* These 149 circuits have been used to improve the engine, so 69 % is not what a new circuit gets. The locked half is for that, once, with a
  written question.
* The corpus has single sheets of 3 to 15 parts. Rows need a sheet key before hierarchies and blocks (#766, #719) come in.
* `dev008` is left out (two pins of one part share a number, #911). `corpus.py fetch` stops there on today's `main`.
* The engine has a time limit. No sheet was cut short here; on a loaded machine one may be, and such a row does not count.
