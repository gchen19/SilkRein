# Backtest of the rule-layout / agent hybrid on the open-schematics dev set (#719)

The question of #719: how far does the rule layout (#366) get on its own, what does its report say
about the sheets it does not get right, how much do facts from an agent (level 1) buy, how does
the search engine compare, and what do larger human sheets say about blocks. **No paid model runs,
no product code changes.** The owner has judged none of these sheets.

Code measured: the unmerged #366 branch `claude/zealous-clarke-q70fb7` at `c220f542`, run from a
detached checkout of it (`RULE_TREE`). This folder sits on a branch off `main` and carries only
scripts, numbers and ids. Corpus: `experiments/open_schematics_366` of that branch, **dev half
only** (150 circuits, 75 of 3-9 parts and 75 of 10-15); the test half was not fetched, drawn or
looked at.

## Answers in brief

- **Level 0, small sheets.** The rule layout drew all 150 dev circuits, every one netlist-exact,
  none cut short, median 7 s. How many are clean depends wholly on the definition:
  80 % by the definition fixed before the run (93 % once the circuit's own ERC errors are
  discounted), **49 % "usable"** by a post-hoc definition that also limits crossings, 8 % strict.
  The fixed definition passes sheets with hundreds of crossings (dev125: 1,334), so it is too lax
  to gate on.
- **What the reports point to.** Under "usable", the 76 sheets that fail split evenly: 38 L1
  (a missing fact: an unknown part, an undecided bypass capacitor, a symbol that contradicts its
  wiring) and 38 L2 (arrangement: crossings, drawing faults). Under strict, O2 (rails not drawn
  as one wire) dominates: 125 of 150 miss it, but the human originals miss it as often (owner
  rules: 20 of 137 human sheets pass O2, 25 of 143 rule sheets).
- **Level 1 buys little today.** Of 25 L1 sheets, 9 needed a part kind the spec reader has no
  word for (a buzzer, an antenna, a motor, a display module...) and 2 a symbol or circuit fix.
  Facts were accepted on 14; the L1 trigger cleared on 9; usable went 0 → 4, strict 0 → 1. The facts are small (median 16 tokens).
  The O13 symbol check ignores declared pin roles and net classes, so on 4 sheets facts that were
  right changed nothing.
- **Large sheets.** Forced past its limit, the rule layout drew 37 of 40 sheets of 16-40 parts,
  netlist-exact, median 15 s, but with a median of 14 crossings (42 for 31-40 parts); 7 of 40 are
  usable. Human drawings of the same circuits are made of small groups (median 4 parts in a group
  of two or more at a 20 mm gap) joined by names: 69 % of the nets between groups are labels and
  21 % wires, and 82 % of nets over 100 mm are labels. Crossings follow **joined pins**, not parts:
  60 of 64 sheets with up to 30 joined pins have 3 crossings or fewer, against 4 of 21 with 101-200.
- **"Around each chip" is a poor guess at the human groups** (median adjusted Rand index 0.15;
  half the chip blocks lie inside one human group). Blocks need to come from the spec or an agent.
- **Search engine.** On a seeded sample of 40 it finished 24 within 900 s (15 timed out, 1 refused
  its own sheet for a wire raking a pin): median 319 s with a timeout counted as 900, 66 s on the
  24 it finished, against 4 s for the rule layout on the same 24. Both netlist-exact. On those 24
  the owner-rule checker favours the rule layout over both the search engine and the human
  originals (O4 9/9 against 3/9 and 4/8; O6 11/11 against 3/11 and 9/11). It is no fallback for
  arrangement.

## Method

| step | script | what it does |
|---|---|---|
| fetch | `fetch_dev.py` | `corpus.fetch(DIR, "dev")`, nothing else (the test half is not requested) |
| level 0 | `level0.py` | `score.py`'s `score()` unchanged on each circuit; the bridge's report object is kept to read fields `score.py` does not print |
| human ERC and owner rules | `owner_compare.py` | `owner_rules.check` and kicad-cli ERC (errors) on the rule sheet and the human original |
| classes | `taxonomy.py` | clean or not, triggers, ladder level: mechanical, from report fields |
| level 1 | `level1.py`, `level1_summary.py` | facts added to the spec, redrawn with `level0.py --specs spec_l1.json` |
| search | `search.py` | `build_project(sheet_layout="search", place_board=False, strict_footprints=False)`, own process, 900 s limit |
| scale-up | `scaleup_select.py` | a new set of 16-40 part sheets, same gates as `corpus.py` |
| human sheets | `human_groups.py` | groups, frames, net joining by span, partition around each chip |
| tables | `summarize.py` | writes the ref- and name-free `data/*.jsonl` from the raw rows |

Everything runs against the #366 checkout: `RULE_TREE=<checkout> python <script>`; `_env.py` puts
that checkout first on the path and refuses to run if `silkrein` resolves elsewhere.
`corpus.py` and `scaleup_select.py scan/fetch` need pyarrow, fsspec and aiohttp, which were
installed into a throwaway directory (`EXTRA_SITE`, appended to the path), not the shared venv.

**Seeds.** Level-1 sample: `random.Random(719).sample(sorted(L1 ids), 25)`. Search sample:
`random.Random(719).sample(sorted(dev folders), 40)`. Scale-up order: SHA-256 of `"719:" + text`.

**Load.** Shared 24-thread machine; other sessions were running. One-minute load at the start and
end of each circuit is in every row (`load`). Level 0 at `--jobs 4`: 7.1-15.4. Level 1: 12.7-18.6
(`--jobs 3`). Scale-up forced rule: 9.2-18.5 (`--jobs 3`). Search: 8-18 (3 builds at once).
**No drawing was cut short** (`cut_short` empty on all 150 + 16 + 40 rule drawings).

### Clean

- **clean** (proposed before the run, and fixed then): drawn; `netlist_ok`; no ERC error; no *must* rule missed; not `cut_short`.
  *Must* rules, mapped to the must rows of section 4 of `design/sch_rule_layout_review_2026-12-22.md` (on the #366 branch only):
  O1, O3, O4, O5, O6, O11, O12, O13. *Prefer*: O2, O7, O8, O9, O10, O14.
- **clean_vs_human** (added after level 0's ERC errors were seen, before the originals' ERC was
  measured): the same, counting only ERC errors beyond the human original's own of the same
  type (130 of 150 human originals have ERC errors, mostly undriven power pins).
- **strict** (the issue's "none of these"): clean, and no rule missed at all, nothing undecided,
  no unknown part, no drawing fault, no L1 trigger.
- **usable** (post hoc, added after reading the counts and the pictures, because "clean" passed
  unreadable sheets): clean_vs_human, no L1 trigger, at most 3 crossings, no other drawing fault.
  A *prefer* rule (O2, O14) may be missed.

"Classes guessed" is not part of any definition: no spec declares a net class, so every class is
inferred. `inferred_classes` (nets whose class came from their pins, not their name) is non-empty
on 122 of 150 sheets and is reported per row.

## 1. Level 0 on the 150 dev circuits

| | all | 3-9 parts | 10-15 parts |
|---|---|---|---|
| drawn / declined / crashed | 150 / 0 / 0 | 75 / 0 / 0 | 75 / 0 / 0 |
| netlist equal to the spec | 150 | 75 | 75 |
| no ERC error | 128 | 69 | 59 |
| any rule missed | 128 | 58 | 70 |
| missed: O2 / O14 / O13 / O6 | 125 / 22 / 10 / 1 | 56 / 5 / 5 / 0 | 69 / 17 / 5 / 1 |
| undecided (O4: which part a capacitor serves) | 3 | 1 | 2 |
| sheets with unknown parts (parts) | 25 (37) | 14 (22) | 11 (15) |
| sheets with a box substituted (boxes) | 33 (48) | 13 (20) | 20 (28) |
| sheets with crossings / other drawing faults | 86 / 18 | 32 / 3 | 54 / 15 |
| crossings per sheet: median / 75th pct / max | | 0 / 2 / 268 | 4 / 11 / 1,334 |
| cut short | 0 | 0 | 0 |
| seconds: median / 90th pct / max | 7.3 / 19.8 / 93.4 | 4.1 / 14.2 / 31.1 | 11.7 / 26.1 / 93.4 |

| definition | all 150 | 3-9 parts | 10-15 parts |
|---|---|---|---|
| clean | 120 (80 %) | 66 | 54 |
| clean_vs_human | 139 (93 %) | 70 | 69 |
| usable (post hoc) | 74 (49 %) | 47 (63 %) | 27 (36 %) |
| strict | 12 (8 %) | 10 | 2 |

All ERC errors but one type on one sheet are errors the human original has too.

Owner rules (`owner_rules.py`, pass / applies) on the rule sheets and on the human originals of the
same 150 circuits:

| | O1 box | O2 rails | O3 feedback | O4 decaps | O5 fb wired | O6 pulls wired | O7 bus | no ERC error |
|---|---|---|---|---|---|---|---|---|
| rule layout | 101/101 | 25/143 | 3/5 | 47/49 | 7/8 | 49/50 | 14/15 | 128/150 |
| human original | 93/94 | 20/137 | 3/5 | 25/45 | 8/8 | 42/47 | 1/15 | 20/150 |

## 2. Trigger taxonomy

Rules (`taxonomy.py`, from report fields only):

- **fallback**: not drawn, or `cut_short`.
- **L1**, a missing fact: an unknown part ("nothing says what it is"); `undecided` (O4 cannot tell
  which part a capacitor serves); O13 missed (the symbol contradicts the part as wired); a box made
  because the symbol's pin names cannot be read or it is a strip without names. A box made because
  the symbol is off grid, faces itself or stands against the flow is the layout's own repair, no trigger.
- **L2**, arrangement with the facts known: any other rule missed, a drawing fault, a net joined by
  name because no wire could be drawn.
- **other**: netlist wrong, or an ERC error beyond the human original's. **circuit_erc**: ERC errors
  the original has too.
- Primary class: fallback, else L1 if any L1 trigger, else L2 if an L2 trigger is among the reasons
  it fails, else other, else circuit_erc.

| not clean under | fallback | L1 (3-9 / 10-15) | L2 (3-9 / 10-15) | other | circuit_erc | examples |
|---|---|---|---|---|---|---|
| clean (30) | 0 | 13 (5 / 8) | 0 | 0 | 17 (4 / 13) | L1: dev033 dev058 dev059; circuit_erc: dev028 dev032 dev053 |
| clean_vs_human (11) | 0 | 11 (5 / 6) | 0 | 0 | 0 | L1: dev033 dev058 dev059 |
| usable (76) | 0 | 38 (20 / 18) | 38 (8 / 30) | 0 | 0 | L1: dev005 dev010 dev011; L2: dev006 dev018 dev026 |
| strict (138) | 0 | 38 (20 / 18) | 98 (44 / 54) | 0 | 2 (1 / 1) | L1: dev005 dev010 dev011; L2: dev001 dev003 dev004; circuit_erc: dev032 dev113 |

Trigger counts (a sheet may have several): O2 missed 125, crossings 86, unknown parts 25,
O14 missed 22, circuit ERC 21, wire on a power symbol 11, O13 missed 10, joined by name 5,
unreadable pin names 4, undecided 3, other drawing faults 12, ERC beyond the human 1, O6 missed 1.

**Where the mechanical class is wrong**, from reading our rendered output on 13 dev sheets (with
their human originals) and 5 scale-up sheets by eye (render folders: see "Data"):

- **dev125 is clean by the fixed definition, dev146 once its circuit's ERC is discounted, and both
  are unreadable**: 1,334 and 94 crossings
  between multi-pin connectors and modules, where the human named every inter-chip net. Their
  real class is L2, and the remedy is the hybrid's "nets between blocks are named". This is why
  "usable" was added.
- **O13 on a converter's -Vout tied to GND** (dev033 PS1, dev094 U3, dev112 PS1) is a checker
  false positive: that is the normal way to use such a module. The class says L1; no fact
  helps, because the check reads the symbol's pin and the net name only. It is "other: checker".
- **O13 on dev139 (a transistor whose emitter and collector are swapped as wired) and dev097 (a
  module variant against its value)** point at the circuit or its symbol, not at a missing fact.
- **O2 on dev014** is right and mild: two connector pins carry their own sideways ground symbol
  instead of hanging from the drawn rail. Most O2 misses we looked at are of this kind.
- dev140 (AVCC on a net its author named `VSS`) is a correct L1: the fact is the net's class. The
  layout had already inferred it as a supply; only O13 still reads the name.
- Unknown buzzers, antennas, motors, pots, net ties and SPICE sources are correctly L1, but the
  spec reader has no kind for them, so the ladder would have to skip to level 2.

## 3. Level 1 on a sample

**What the branch's reader accepts today** (read from `part_identity/identify.py`,
`part_identity/kinds.py`, `rule_layout/net_use.py`, `rule_layout/notes.py`, `rule_layout/serves.py`):

| fact | key | accepted | effect seen |
|---|---|---|---|
| part kind | `parts[].type` | only resistor, capacitor, inductor, diode, led, crystal, fuse, ferrite, connector, op-amp | clears "unknown" for connectors, and an LED/diode contradiction |
| part kind | `parts[].purpose`, opening words | only LDO, OPAMP, BUCK, BOOST, COMPARATOR, NMOS, PMOS, NPN, PNP, MCU, and only for a U/IC-like or unlettered reference, or a transistor | "MCU module" clears an unknown module |
| pin roles | `parts[].pins` `{pad: {name, role, type}}` | yes, roles from a fixed list (no `strap`) | does not reach the O13 check or the box-substitution reason |
| decoupling | `parts[].decouples` (`"U1"` or `"U1.pin"`) | yes | clears `undecided` (3 of 3) |
| block | `parts[].subsystem` | yes, for rail grouping and which chip a part serves | not tested here |
| net class | none public; the layout's internal `nets[]._class` (G/P/S) | only where the layout infers no class itself; otherwise overwritten | none seen |
| identity override | `identify_parts` takes no override other than `symbol` | changing a symbol is not a fact and was not used | |

Sample: 25 of the 38 L1 sheets (seed 719; drawn from the first version of the classifier, whose
37 L1 sheets all remain L1). I played the fact-supplying agent: facts only, no positions, at
most two rounds per circuit (round 2 after reading round 1's report). Where I needed to know
which chip a capacitor serves I took the nearest chip on the human original. The facts are in
`data/level1_facts.json` and `data/level1_facts_round2.json` (ref and net names, kind words, roles;
round 2's four pin names on dev033 U2 are replaced by roles only in the committed file, see below).

| | sheets |
|---|---|
| sample | 25 |
| a fact the reader accepts was found | 14 |
| no fact possible | 11: 9 need a part kind the reader has no word for (product gap), 2 a symbol or circuit fix (dev097, dev139) |
| L1 trigger cleared completely | 9 (dev005 031 048 052 061 085 126 138 142) |
| L1 trigger not cleared although facts were given | 5 (dev033 058 094 112 140) |
| clean_vs_human before → after | 16 → 17 |
| usable before → after | 0 → 4 (dev031 052 061 126) |
| strict before → after | 0 → 1 (dev061) |
| facts per sheet (with facts) | 1 to 3 entries (median 1.5); about 16 tokens median, 40 at most, 257 for all 14 (of the committed facts; dev033 as run had four pin names more, about 53) |

Facts can make the arrangement worse as well as better: dev005 went from 1 crossing to 6 once
its three connectors were known; dev031 from 6 to 2.

**Facts needed that the reader does not accept** (product gaps, listed, not built):

1. a part kind for antenna (dev037), motor (dev068), potentiometer (dev069), buzzer and speaker
   (dev081, dev115, dev116), net tie (dev083), display or sensor module (dev058, dev099, dev116),
   isolated DC-DC module (dev112), simulation source (dev145); `type` has no `ic` or `module`;
2. a public net class (`nets[].class`), not overwritten by the layout's inference;
3. O13 should take declared pin roles and net classes into account (-Vout on GND, AVCC on a
   net named `VSS`);
4. the box made for unreadable pin names should use the names declared in `pins` (dev033 U2);
5. a `strap` pin role (an address pin tied to ground, dev058);
6. dev097 and dev139 need a corrected symbol or a circuit fix: not a fact.

The round-2 file as run gave dev033 U2 the names GND, VCC, SCL, SDA (the usual order of a
four-pin display module); they changed nothing (gap 4).

## 4. Search engine against rule layout and human

`search.py`: `build_project(spec, sheet_layout="search", place_board=False, strict_footprints=False)`,
one process per circuit, a 900 s limit, three at once (load 7.8-18.4). The full 150 would have
taken many hours at that rate, so this is a seeded sample of 40 (seed 719): 19 of 3-9 parts and 21
of 10-15. Rule-layout rows are level 0's on the same circuits; human rows are the originals.

| | rule layout | search engine | human original |
|---|---|---|---|
| circuits drawn | 40 | 24 (15 timed out at 900 s, 1 refused: lethal wire-on-pin) | 40 |
| seconds, median / max, all 40 (a timeout counts 900) | 7.7 / 46.7 | 319 / 900 | - |
| seconds, median / max, the 24 both drew | 4.2 / 36.0 | 66 / 779 | - |
| netlist equal to the spec | 40 | 24 of 24 | (the spec is read from it) |
| no ERC error, the 24 | 22 | 20 | 2 |
| O1 chip is a box, pass / applies, the 24 | 17/17 | 17/17 | 15/15 |
| O2 rails drawn | 4/22 | 1/22 | 3/19 |
| O4 decap shows its part | 9/9 | 3/9 | 4/8 |
| O6 pull wired | 11/11 | 3/11 | 9/11 |
| O7 bus | 2/2 | 0/2 | 0/2 |

O3 and O5 applied to none of the 24. The timeouts are mostly the larger circuits: 11 of the 15 have
10-15 parts (median 12), the 24 finished have a median of 8. By eye (dev046, a regulator with four
test points): the search sheet scatters the parts with power symbols at every pin; the rule sheet
hangs them from two drawn rails. As a fallback for the rule layout's L2 sheets the search engine
is slower by one to two orders of magnitude and, by these checks, no better: it is not a
remedy for arrangement, only a second opinion.

## 5. Scale-up baseline: 40 sheets of 16 to 40 parts

`scaleup_select.py`: the 240 shards `corpus.py` scanned, KiCad 6+, no sub-sheets, 16-60 placed
symbols; licence in `corpus.OPEN`, not a fork; `sch_to_spec` exact; `corpus.refusal` with the band
16-40; one circuit per owner, no copy of a shape; **no owner of the #366 corpus (either half) and
none of its excluded projects** (a scanned row of such an owner is dropped before anything is
written to disk); order by SHA-256 of `"719:" + text`. The rules and the seed were written before
any layout ran on a selected circuit. 4,216 sheets of 2,443 projects passed the scan; 994
candidates had an open licence; the first 40 that passed were taken (refused on the way: 16 not
16-40 parts, 2 shared references, 1 unnumbered part). `scaleup_manifest.json` lists id, parts,
shard, row, SHA-256, licence and KiCad file version.

### (a) The rule layout forced (`--force 40`, as `sheet_layout="rule"`)

| | 16-20 parts | 21-30 | 31-40 | all |
|---|---|---|---|---|
| circuits | 11 | 17 | 12 | 40 |
| drawn / declined | 11 / 0 | 15 / 2 | 11 / 1 | 37 / 3 |
| netlist equal to the spec | 11 | 15 | 11 | 37 |
| crossings, median | 2 | 25 | 42 | 14 |
| seconds, median | 11 | 21 | 14 | 15 (max 42) |

All three declines are "no arrangement was free of faults" (two parts overlapping a crystal;
nets that came out wrong). None cut short. Missed: O2 36 (the layout applies O2 at any size;
`owner_rules.py` only up to 15 parts), O14 17, O13 4, O6, O9, O12 one each. 8 sheets have drawing
faults other than crossings (wire through a body, power symbol on a body, text on a body).
clean 28, clean_vs_human 30, **usable 7**, strict 1. Human ERC: 4 of 40 originals are ERC-clean;
the rule sheets beyond the original's errors: 2.

Crossings against size, small and large sets together (187 drawn sheets):

| joined pins | sheets | crossings, median | sheets with 3 or fewer |
|---|---|---|---|
| up to 30 | 64 | 0 | 60 |
| 31-60 | 71 | 3 | 39 |
| 61-100 | 29 | 8 | 8 |
| 101-200 | 21 | 36 | 4 |
| over 200 | 2 | 863 | 0 |

| parts | sheets | crossings, median | sheets with 3 or fewer |
|---|---|---|---|
| 3-9 | 75 | 0 | 61 |
| 10-15 | 75 | 4 | 37 |
| 16-25 | 19 | 4 | 9 |
| 26-40 | 18 | 42 | 4 |

### (b) What the human drawings do

Groups: single linkage on the blank gap between part bodies (pins excluded). Wire islands: parts
joined by drawn wire that carries no power symbol.

| measure (40 large sheets) | 5.08 mm gap | 10.16 mm | 20.32 mm | wire islands |
|---|---|---|---|---|
| groups per sheet (median) | 18 | 11 | 4 | 10 |
| parts per group (mean) | 1.3 | 2.2 | 4.7 | 2.3 |
| parts per group of 2+ (median) | 2 | 2 | 4 | 3 |
| largest group (max) | 22 | 22 | 32 | 34 |
| share of the sheet in its largest group (median) | 10 % | 21 % | 48 % | 33 % |
| single parts | 83 % | 48 % | 27 % | 66 % |
| share of parts in a group of 15 or fewer | | 93 % | 73 % | 78 % |

Drawn frames: 6 of 40 sheets, 53 frames in all (6 to 13 a sheet), holding 0 to 16 parts (median 2).
Free text: 28 of 40.

| net (not ground) | nets | wired | label | power symbol | open |
|---|---|---|---|---|---|
| span under 25 mm | 311 | 96 % | 3 % | 0 % | 1 % |
| 25-50 mm | 127 | 60 % | 39 % | 2 % | 0 % |
| 50-100 mm | 218 | 36 % | 59 % | 5 % | 0 % |
| 100 mm or more | 294 | 3 % | 82 % | 13 % | 1 % |
| inside one visual group (20.32 mm) | 457 | 79 % | 19 % | 1 % | 1 % |
| between visual groups | 493 | 21 % | 69 % | 9 % | 1 % |

"Wired" means one drawn piece holds all the net's pins; a rail drawn partly as a wire and partly
by symbols counts as "power symbol". The same measures on the 150 small human sheets: under 25 mm
96 % wired, 100 mm or more 13 % wired and 74 % label; between groups 31 % wired, 60 % label.

### (c) A partition "around each chip" against the human groups

Every part with three or more joined pins seeds a block; a two-pin part joins the seed sharing most
of its signal nets (rails count only when it has no signal net with a seed). Spec only, no geometry.

| against (40 large sheets) | pair precision | pair recall | adjusted Rand | multi-part blocks inside one group |
|---|---|---|---|---|
| visual groups at 20.32 mm | 0.47 | 0.39 | 0.15 | 79 of 156 |
| wire islands | 0.36 | 0.46 | 0.12 | 68 of 156 |

(medians over sheets). The largest block is 15 parts or fewer on 34 of 40 sheets. On the small set
the agreement is lower still (adjusted Rand 0.06), as most small human sheets are one or two groups.

## What this says about the hybrid

**For it.**

- Level 0 is already good on most small sheets: all drawn, all netlist-exact, a few seconds, and
  on the owner-rule checker it beats the human originals on O4 (47/49 against 25/45), O6 and O7.
  Expected share on 3-15 part sheets, by the post-hoc "usable" standard: **about 50 % finish at
  level 0** (63 % of 3-9 part sheets, 36 % of 10-15), **a few per cent at level 1** today
  (4 of 25 L1 sheets; scaled to the 38 L1 sheets, about 6 sheets or 4 % of all), and **about 47 %
  would go to level 2 or beyond**. By the fixed definition 80 % finish at level 0, but that
  definition is too lax; by the strict one 8 %, and O2 drives it, which human drawings fail as often.
- The report is a usable trigger: every non-clean sheet had at least one named trigger, nothing
  crashed or ran out of time, and the L1 / L2 split is mechanical.
- Large human sheets are what the block proposal assumes: small groups (median 4 parts), names
  between them (69 %), wires inside them (79 %), almost nothing wired over 100 mm.

**Against it, or not yet shown.**

- Level 1 as the branch stands is weak: 9 of 25 sheets needed a part kind with no key, and on 4
  more the facts were accepted and changed no trigger, because the check that failed does not
  read them. Its value depends on product work (the gaps above),
  not on the agent.
- "Up to 15 parts" is the wrong block budget. Crossings follow joined pins: a 13-part sheet of two
  bus connectors had 1,334. A block budget should count joined pins (about 30 here) as well as parts.
- The spec-free "around each chip" partition does not reproduce how people group (ARI 0.15), so
  blocks must be declared (`subsystem`, an agent's answer), and a block declaration key is missing.
- The forced rule layout on 16-40 parts already declines 3 of 40 and leaves crossings in most; so
  composition of blocks is needed, and it has never been drawn.

**Not measured.** "Usable" counts crossings and faults, not composition: big010 (18 parts, 2
crossings, usable) mixes a charge pump with scattered connector capacitors where the human drew
two separate blocks with names between them. Block composition (no composer was built), levels 2
and 3 (no agent placed or drew anything), the owner's judgment of any sheet, any blind judge, and the test half. The level-1 agent
was me, with the human original at hand, so it knew more than a real fact-supplier might. One run
per circuit; the layout is deterministic, the search engine's timings depend on load.

## Data

`data/*.jsonl`, one row per circuit id, numbers, rule ids and trigger codes only (the raw rows,
which quote net names and part values from the strangers' files, stay outside the repository):
`level0.jsonl`, `taxonomy.jsonl`, `owner_rule_human.jsonl`, `level1.jsonl`, `level1r2.jsonl`,
`level1_summary.jsonl`, `search.jsonl`, `owner_search.jsonl`, `scaleup_rule.jsonl`,
`owner_big.jsonl`, `human_dev.jsonl`, `scaleup_human.jsonl`; `level1_facts*.json`;
`scaleup_manifest.json`. No circuit file and no picture of one is committed. Renders of our own
output on dev and scale-up circuits are kept outside the repository for the owner to look at,
in the main checkout's git-ignored `kicad_mcp/renders/schematic/2026-12-23/`: `719-level0/`
(dev010, dev014, dev019, dev021, dev046, dev061, dev088, dev103, dev109, dev125, dev133, dev140,
dev146), `719-scaleup/` (big002, big005, big010, big022, big027) and `719-search/` (dev021, dev046).
