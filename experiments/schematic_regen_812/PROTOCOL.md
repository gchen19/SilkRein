# Schematic-regeneration benchmark: protocol (#812)

Fixed before any scorer code was written, any project chosen, or the pipeline run on one. A later
change to this file is listed under "Amendments" with its reason and with what was already known.

**Question.** Take a schematic a person drew. Keep its circuit (parts, pins, nets), throw the drawing
away, and let the pipeline draw it again. Is it still the same circuit, and is the new sheet as clean
as the old one?

**Pipeline under test:** `sch_to_spec` -> `build_project`, `main` at `46b7fda8`, unmodified.

## 1. Order of work

1. This file is committed.
2. Scorer, seeded errors and corpus are made by three parties who do not read each other's work.
3. The scorer must pass section 4. If it does not, it is fixed and tried on **new** random seeds.
4. `scorer.py` is frozen: its SHA-256 goes into `scorer.lock.json`, committed. `run.py` refuses to
   run with a scorer whose hash differs.
5. Only then is the pipeline run on a benchmark project.
6. After the freeze a scorer defect is **reported, not repaired**; affected numbers are marked.

## 2. Corpus: 5 projects

Discovery: `bshada/open-schematics` on Hugging Face (revision
`5c74c3648d22e73426bbeb4691397d9cc8053e34`, text columns only), shards shuffled with seed 812.
Files are then taken from the project's own GitHub repository at a pinned commit.

A project is eligible when all of these hold. **Nothing here asks whether the pipeline can read or
draw it**; no `silkrein` code may be run during selection.

1. Permissive licence: MIT, MIT-0, ISC, 0BSD, BSD-2/3-Clause, Apache-2.0, Zlib, BSL-1.0, Unlicense,
   CC0-1.0, CC-BY-4.0, CERN-OHL-P-2.0. Copyleft and share-alike licences are out. The licence text
   in the repository at the pinned commit must say so, and nothing else in the repository (README,
   hardware directory, title block) may state another licence for the hardware. Not a fork.
2. The owner is not in the `test` half of `../open_schematics_366/manifest.json`; the project is not
   in its `excluded.json`, not a TEST project of `../hier_corpus_157/split.json`, not a KiCad demo.
   Locked owners are dropped by name, before a file is read.
3. KiCad 6 or later; every sheet file it refers to is present; `kicad-cli` 10 exports its netlist.
4. Every part is annotated, no two parts share a reference; at least one part has 5 or more pins; at
   least two thirds of the parts are on a net with another part.
5. One project per owner.

Size slots, by parts in KiCad's netlist. The first eligible project in the order of
`sha256("812:" + owner/repo)` takes each slot:

| slot | shape | parts |
|---|---|---|
| S | one sheet | 8-15 |
| M1, M2 | one sheet | 16-40 |
| L | one sheet | 41-100 |
| H | root plus 2 or more sub-sheets | 30-120 |

No circuit is committed. `manifest.json` records repository, commit, file paths, SHA-256 of each file,
licence, licence file path, part and sheet counts, and which candidates were refused and why.

## 3. Scorer

`scorer.py`: Python standard library and `kicad-cli` only. It must not import `silkrein` or
`kicad_mcp`, nor copy their code: the pipeline optimises against that scorer.

    python scorer.py measure SHEET.kicad_sch                 # absolute numbers for one project
    python scorer.py compare ORIGINAL.kicad_sch CANDIDATE.kicad_sch

`compare` prints one JSON object:

    {"netlist": {"checked", "equivalent", "parts_missing": [], "parts_extra": [], "pins_missing": [],
                 "pins_extra": [], "shorts": n, "opens": n, "short_detail": [], "open_detail": [],
                 "values_changed": [], "net_names_changed": n},
     "erc":     {"checked", "new_errors": n, "new_warnings": n, "fixed_errors": n,
                 "fixed_warnings": n, "new_detail": [], "original": {type: n}, "candidate": {type: n}},
     "drawing": {"original": D, "candidate": D, "delta": D}}
    D = {"sheets", "symbols", "body_body", "text_body", "text_text", "wire_text", "wire_body",
         "crossings", "wire_overlap", "detail": []}

`measure` prints `{"netlist": {"parts", "pins", "nets"}, "erc": {...}, "drawing": D}`.
A check that could not be made says `"checked": false` and why; it is never a pass.

**Netlist equivalence.** KiCad's own netlist (`sch export netlist --format kicadxml`) of both roots.
A pin is (reference, pin number); references starting with `#` are dropped. Net names do not matter.
- `shorts`: over candidate nets, the sum of (number of original nets among its pins - 1). KiCad lists
  an unconnected pin as a net of one, so joining one to anything is a short.
- `opens`: over original nets of 2 or more pins, the sum of (number of candidate nets holding its
  pins - 1). A pin that exists on one side only is in `pins_missing` / `pins_extra`, not here.
- `equivalent`: no missing or extra part or pin, no short, no open. `values_changed` and
  `net_names_changed` are reported beside it and do not enter it.

**ERC delta.** `sch erc --format json`, all severities, both sides under the same neutral project
settings (KiCad's defaults): a project file that silences a rule must not count as a clean sheet.
Violations are matched one to one by (type, severity, the pins / label texts / symbol values named);
drawing coordinates, wire lengths, uuids and `#` references are not part of the key. What is left over
on the candidate is `new_*`, on the original `fixed_*`. Types that describe the machine's libraries,
not the circuit, are left out of the delta and listed by name in the output:
`lib_symbol_issues`, `lib_symbol_mismatch`, `footprint_link_issues`.

**Overlaps.** Each sheet file counted once. Distinct pairs of objects whose boxes share more than
0.25 mm in both directions.
- *Body*: the box of a symbol's graphics for its unit and body style, without pins, after rotation
  and mirroring. Power symbols count as bodies.
- *Text*: visible reference, value and other visible fields, labels of every kind, free text.
  Hidden text is not on the sheet. Sizes must agree with KiCad's own plot (section 4, G1).
- `body_body`; `text_body` (a text on a symbol it does not belong to); `text_text`;
  `wire_text` (a wire through a text; a label's own wire at its anchor is not one);
  `wire_body` (a wire through the inside of a body by more than 0.25 mm).

**Wire crossings.**
- `crossings`: distinct points where two wires cross, each passing through, with no junction dot.
  Splitting a wire into collinear pieces must not hide or add one.
- `wire_overlap`: pairs of wires that are drawn on top of each other along a length over 0.25 mm and
  belong to different nets as drawn.

**Verdict per project**, fixed now:
- *faithful*: `equivalent` and `new_errors == 0`.
- *as clean as the original*: no overlap kind and neither crossing kind is higher than the original's.
- A build that ends without a schematic fails both.

There is no single combined score.

## 4. Proof that the scorer works (before the freeze)

`seeds.py` changes one thing in a host sheet and records what must happen, **as decided from this
file, not from what the scorer prints**. Its author does not read `scorer.py`. Every electrical claim
is confirmed with `kicad-cli` directly. Hosts: at least 6 sheets that are **not** benchmark projects,
one of them hierarchical, from this repository's own designs and the `dev` half of
`../open_schematics_366`.

| id | seeded error | must happen |
|---|---|---|
| N1 | delete a wire that is a net's only connection | `opens` >= 1 |
| N2 | join two nets with a wire | `shorts` = 1 |
| N3 | rename one label of a pair | `opens` >= 1 |
| N4 | give a label another net's name | `shorts` >= 1 |
| N5 | delete a part | `parts_missing` = that part |
| N6 | change a reference | one missing, one extra |
| N7 | exchange the nets of two pins | not `equivalent` |
| N8 | change a value | `values_changed` = that part; still `equivalent` |
| E1 | delete a no-connect marker on an open pin | `new_errors` >= 1 |
| E2 | delete the flag that drives a power net | `new_errors` >= 1 |
| E3 | join two output pins | `new_errors` >= 1 |
| E4 | leave a wire end hanging | `new_errors` + `new_warnings` >= 1 |
| O1-O5 | make one overlap of each kind | that kind rises by at least 1 |
| X1 | draw k wires across an existing one, k = 1, 3, 8 | `crossings` rises by exactly k |
| X2 | put a junction on a crossing | `crossings` falls by 1, `shorts` = 1 |
| X3 | draw a wire along a foreign wire | `wire_overlap` rises by at least 1 |

| id | change that is no error | must happen |
|---|---|---|
| C1 | compare a sheet with itself | everything zero |
| C2 | move the whole sheet by a grid multiple | everything zero |
| C3 | new uuids; top-level nodes in another order | everything zero |
| C4 | rename a net everywhere | `equivalent`; no new ERC item; `net_names_changed` >= 1 |
| C5 | bring two texts to a 0.5 mm gap | no overlap added |
| C6 | split a wire into two collinear pieces, once at a crossing | crossings unchanged |
| C7 | a corner; a T with a junction | no crossing added |

**G1 (geometry).** On every host, text boxes agree with the text extents in KiCad's own SVG plot, and
body boxes with KiCad's plotted graphics: median error at most 5 %, 95th percentile at most 15 %.

**Pass mark:** every seeded error detected, every control silent, G1 met; at least 3 random sites per
class where the hosts have them. A class with no site on any host is reported as unproved.
Afterwards a separate reviewer attacks the scorer with cases of their own.

## 5. Runs

- **`shipped`**: `sch_to_spec(root)`, then `build_project` with its defaults. The spec carries no
  positions; `run.py` checks this and strips any. Own process, wall limit 1,800 s, at most 3 at once.
  Two runs per project, to see whether the output repeats.
- **`relaxed`**: only when `shipped` yields no schematic: `strict_footprints=False`, nothing else.
- **`open`**: only when `relaxed` yields none either: every refusing gate set to report
  (`strict_*=False`). Both are diagnostics, so that there is a sheet to look at and the gate that
  refused is known; neither replaces the `shipped` verdict.

## 6. Causes

A failure is a row of the scorer above its original. Failures are grouped by root cause in the
pipeline's code, each with a mechanism (file and line) and at least one example. A separate agent then
tries to refute each cause, by experiment where it can: change the suspected cause alone, in a scratch
copy, and see whether the failure goes. A cause is **confirmed**, **refuted** or **not settled**;
refuted causes stay in the report. The pipeline is not changed.

## Amendments

1. Section 5, before the scorer was finished and before any build: the single fallback run was split
   into `relaxed` and `open`. One run with all gates off would not say which gate had refused.
2. At the freeze, before any build of a benchmark project. Readings the scorer relies on where the
   text above is silent:
   - G1 is judged on the plotted ink, pen width included. Measured to the middle of the pen the same
     boxes would miss it (text about 12 % at the median).
   - Two pins of one part with the same number count as one pin for `pins_*`, but a connection lost
     between them is an open.
   - A wire that leaves a pin straight out is not a `wire_body`, even where the box covers the pin.
   - ERC is run five times (sheet positions and repeats), because KiCad's ERC changes from run to run
     and with the sheet's position; types that varied are listed as `unstable`.
   - A dangling label that is renamed reads as one new and one fixed error. Known, not repaired.
3. At the freeze: two projects are awkward and stay, because the rules of section 2 were fixed first.
   M2 is an autosave copy that the author committed. L has a symbol with four unnumbered pins on
   different nets. Each of the five originals scored zero against itself, twice.
4. After the results (#1032): the scorer was repaired and frozen again, against rule 6 of section 1. It
   misread the places in the ERC reports of newer KiCad 10 releases. `RESULTS.md` says what changed, why the
   published results stand and which part of the proof has not been repeated.
