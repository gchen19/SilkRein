# #741 — the rule layout on multi-sheet designs, and block partitions read off human sheet splits

A backtest for #719's block step: what the engines of the unmerged #366 branch
(`claude/zealous-clarke-q70fb7`, measured at `7b896df9`) do with a hierarchical spec, how many
whole hierarchical projects the Open Schematics dataset holds, what human sheet splits look like,
whether a mechanical partition finds them, and whether the rule layout can draw a human sheet
alone. No paid model runs, no API key, no product code. The rule layout exists only on the #366
branch: every measurement ran there, in a detached worktree; this directory is the only thing
this PR adds.

**No circuit is committed here**, and no render of one: `manifest.json` names each file of
each project by shard, row and SHA-256, and `select_projects.py fetch` rebuilds them. Renders were
made for the owner's eyes only, outside the repository. The files are strangers' data: nothing in
them was read as an instruction.

## Short answers

1. **`sheet_layout="auto"` gives the rule layout no sheet of a hierarchy.** The rule layout is
   reached only from `single_sheet` (`rule_sheet_stage.py`); a hierarchical build goes to
   `build_multi_sheet_project`, which forces `engine="sch_gd"` for every sub-sheet
   (`hierarchy.py` line ~847) and stamps `several_sheets()`: *"the design has N sheets; the rule
   layout draws a single one"* — for `"auto"`, `"rule"` and `"search"` alike (`"rule"` is
   ignored without a warning). A child sheet of 7 parts does not qualify. Sheet pins: the root
   is sheet boxes only, with **no pins**; every cross-sheet net is a `global_label` unless the spec
   sets `net_style="hierarchical"` (none of these specs do), so no hierarchical labels are
   written. A repeated sheet (one file, four instances) becomes four separate sheet files.
   And the committed hier_corpus_157 specs are not hierarchical to `build_project` at all: their
   root parts carry `sheet: null`, and `_plan_sheets` takes the hierarchy path only when
   `None not in` the sheet set, so **as committed, every DEV project is built as ONE flat
   sheet** of 63-160 parts, which the rule layout declines (> 15 parts) and the search engine
   draws (or refuses). Only after giving root parts a sheet name (`rooted` below) does the
   hierarchy path run.
2. **The dataset holds 723 projects with a sheet block in the 240 shards, 152 of them with a
   complete tree by uuid links, 60 of those openly licensed (59 owners), all KiCad 6+, 52 exact
   through `sch_to_spec`; the DEV set is 30 projects (30 owners).** The
   rows carry no file name, so children are linked by uuids; 317 roots have enough rows in their
   project but children that do not link, because the child was last saved as its own root.
3. **Human sheets are small functions, not chips.** Median 21 parts per sheet (hdev), 43 % at
   ≤ 15 parts, 20 % over 40; 2 sheet instances per project at the median, depth 1 (2 at most);
   27 % of nets cross sheets in hdev, expressed mostly by global labels (51 %), then
   hierarchical labels (22 %), power symbols (13 %); a third of sheets have no chip at all and
   a third have four or more.
4. **A partition around each chip is nearly pure (purity 0.88) but 11 times too fine (inverse
   purity 0.47; ARI 0.22 part-weighted, median 0.15)**: a human sheet is a union of about ten
   chip clusters, and chip clusters rarely straddle two sheets. Connected components without power
   nets merge too much (ARI 0.12). Annotation hundreds find the sheets exactly where the designer
   numbered per sheet (5 of 33 projects) and nothing elsewhere.
5. **The rule layout draws every one of the 27 human sheets of ≤ 15 parts alone** (27 drawn, 0
   declined or crashed, 27 netlist-exact, 25 ERC-clean, 26 would be kept by `build_project`'s own
   drop checks, median 5.6 s); the search engine on the same sheets: 25 drawn, 1 refused (lethal
   wire-on-pin), 1 cut off at a 720 s wall, 25 netlist-exact, 23 ERC-clean, median 75 s; the
   owner's checks O16-O20 pass on 26 rule sheets and 12 search sheets. But the rule layout names
   the interface with **local labels** (231 of 311 interface nets; 69 are power glyphs), which
   do not connect across sheets: dropped into a hierarchy as is, each such sheet would be cut off
   from its parent. It puts those labels at the wire ends inside the drawing, with no left/right
   rule for inputs and outputs.

## Rules (fixed before any project was selected or drawn; commit `81d2363f`)

### Data that stays locked

- The `test` half of `experiments/open_schematics_366` (ids `test*`) and every project owner the
  #366 manifest assigns to `test`: their rows are dropped by `scan.py` before their text is read
  (811 rows). The 39 projects of the #366 `excluded.json` are dropped the same way (131 rows).
- The TEST projects of `experiments/hier_corpus_157/split.json`: no script here opens their specs
  or files (`engines_today.py` refuses a non-DEV name before it opens anything). The hier DEV
  originals were taken from a local copy of KiCad's `demos/` tree and checked against the
  SHA-256s in `provenance.json` (all 9 DEV sheet files, 13 sheet instances, match).

### Item 2: the open-schematics DEV set of hierarchical projects

1. Rows: the 240 shards `corpus.py` scans (`bshada/open-schematics` at revision
   `5c74c3648d22e73426bbeb4691397d9cc8053e34`, the 939 shards shuffled with seed 366, the first
   240), text columns `name` and `schematic` only.
2. A *project* is a dataset `name`. Its *owner* is the part before the `/`, lower case.
3. A *root* is a KiCad 6+ file of a project that has at least one `(sheet …)` block and is not
   itself a child (rule 4) of another file of the same project.
4. A *child link* is found from the text alone, never from a file name (the rows carry none):
   KiCad 7+ — a file whose symbol or sheet-block instance paths end in the sheet block's uuid;
   KiCad 6 — a file whose symbol uuids appear under `/<sheet uuid>/…` in the root's
   `symbol_instances` (or its sheet blocks under the root's `sheet_instances`). Nested sheets the
   same way, one level at a time. A sheet block that two different rows link to is ambiguous and
   the project is out.
5. *Complete*: every `Sheetfile` referenced from the root, recursively, is linked to a row, and
   no row is linked from two different `Sheetfile` names.
6. Then, in this order: licence (GitHub's, looked up as `corpus.py licences` does) in the #366
   `OPEN` list and not a fork; every file KiCad 6+; reassembled under the `Sheetfile` names, with
   the root named for the project name its children's instances record, `sch_to_spec` reads it
   and its spec is exactly KiCad's netlist; every part has a number, no two parts share a
   reference; at least one sub-sheet instance holds a part.
7. One project per owner (the owner's first passing project in the order of
   `sha256("741:" + root file sha256)`), and no second project with the same symbols and net
   sizes (`corpus.py shape_of` over the whole project).
8. Owners are taken in the order of `sha256("741:" + owner)` until 30 projects are in. All are
   DEV; there is no test half here.

Two corrections made after the rules were committed, before anything was drawn on the selected
set, both in the direction of the written rule: the second half of rule 5 (a row linked from two
`Sheetfile` names) was missing from the first selection run, which let a project with a missing
sheet file in (its `sch_to_spec` was "exact" because KiCad's own netlist skipped the missing
sheet too); the selection was re-run with the check, which changed one project. A pin-name link
(sheet pins = a file's hierarchical labels) was tried as a sensitivity and is **not** used: it
adds 4 complete projects (152 → 156).

### Items 3 and 4: measures (definitions in `measure.py`'s docstring)

Parts (references with a number; a multi-unit part counts once), chips (≥ 5 symbol pins), power
nets (power-symbol values or `POWER_RE`), crossing nets (pins on two or more sheet instances),
how a crossing net is expressed (power, global, hierarchical — a bus label names its members —,
unnamed; the first that applies). Predicted partitions: (a) around each chip, every non-chip
part joins the chip it reaches in the fewest hops over non-power nets through non-chip parts
(ties: more shared nets, more pins, lower reference), a part that reaches no chip forms an
orphan cluster with its component; (b0) connected components without power nets; (b) components
without power nets and without the human crossing nets (it reads the answer: an upper bound,
not a predictor); (c) annotation hundreds (`R213` → 2; numbers under 100 are one group).
Agreement: adjusted Rand index, purity (share of parts whose predicted cluster's majority sheet
is their own) and inverse purity, per project; pooled as described under the table.

### Item 5: sheets the rule layout can draw

Every human sheet instance of 1 to 15 parts of the DEV projects (one instance per repeated
file: the first in path order), as a standalone spec: its parts, the nets among them, and every
crossing net cut to the pins on this sheet, named by KiCad's name without its sheet path
(`/CH1/IN` → `IN`, the text of the human sheet's label; a clash gets the full name). Nothing marks
a net as a port: the spec has no such key, so each engine writes the interface its own way, and
that is measured (label kind, place across the drawing). Drawn by the rule layout (`score.py`'s
`score()`: `draw_sheet` + `layout_spec`, 120 s) and by the search engine
(`build_project(sheet_layout="search", build_budget_seconds=600, strict_footprints=False)`).
The first search run showed the budget not holding (a 12-part sheet past 13 min), so it was
stopped after 4 sheets and the rest ran under a 720 s wall limit per sheet; a sheet killed there
is a `cut off` row. At most two timed jobs at once (an item-1 build and one sheet, then two
sheets), load recorded per row.

## Item 1 — the engines on the hier_corpus_157 DEV projects

Each build: `build_project(spec, sheet_layout=…, build_budget_seconds=900,
strict_footprints=False, preserve_edits=False)` (the hier README records that with strict
footprints the board path refuses three of the four; with `False` every board went through). `rooted`
gives root parts `sheet: "root"` and changes nothing else. `search` was run on pic_programmer
only, to show it is the same decision as `auto` (it is, on both variants); `rule` on the
`rooted` variant was run once, as a smoke test with a 300 s budget (pic_programmer: the same
`several_sheets` block, search drew both sheets, 369 s, 0 ERC errors, netlist ok). The item had a ~2 h wall budget: builds that ran far past `build_budget_seconds` were
stopped, and the queue was cut (see "Not done").

<!-- ITEM1_BEGIN -->
| project | variant | asked | drawn by | why (result["sheet_layout"].reason) | sheets written (parts each) | netlist ok | ERC errors | wall s (budget 900) | search cut short | load before/after |
|---|---|---|---|---|---|---|---|---|---|---|
| pic_programmer | as_committed | auto | search | the sheet has 63 parts; the rule layout draws up to 15 | pic_programmer (63) | True | 0 | 453.5 | False | 7.7 / 9.7 |
| pic_programmer | as_committed | rule | search | the rule layout did not draw it: glyph_on_body x1 | pic_programmer (63) | True | 0 | 522.2 | False | 7.7 / 10.0 |
| pic_programmer | rooted | auto | search | the design has 2 sheets; the rule layout draws a single one | pic_programmer (0), pic_sockets (7), root (56) | True | 0 | 358.1 | False | 10.0 / 8.5 |
| pic_programmer | as_committed | search | search | sheet_layout='search' or engine='sch_gd' | pic_programmer (63) | True | 0 | 431.8 | False | 9.7 / 8.6 |
| pic_programmer | rooted | search | search | the design has 2 sheets; the rule layout draws a single one | pic_programmer (0), pic_sockets (7), root (56) | True | 0 | 356.9 | False | 8.6 / 7.9 |
| complex_hierarchy | as_committed | auto | - | build failed: EmitBlockRefusal: build_project: 1 LETHAL wire-on-pin (pin-stub rake) violation(s) in the emitted schematic — refusing ( | - | - | - | 622.7 | - | - |
| complex_hierarchy | as_committed | rule | - | build failed: EmitBlockRefusal: build_project: 1 LETHAL wire-on-pin (pin-stub rake) violation(s) in the emitted schematic — refusing ( | - | - | - | 698.0 | - | - |
| multichannel | as_committed | auto | search | the sheet has 114 parts; the rule layout draws up to 15 | multichannel (114) | False | 0 | 1454.1 | False | 7.9 / 9.6 |
| complex_hierarchy | rooted | auto | - | build failed: stopped by hand after 2400 s with no sheet written (board-first files only; build_budget_seconds=900 did not end it) | - | - | - | 2405 | - | - |
| multichannel | rooted | auto | search | the design has 5 sheets; the rule layout draws a single one | CH1 (26), CH2 (26), CH3 (26), CH4 (26), multichannel (0), root (10) | True | 0 | 1306.6 | True | 8.6 / 6.9 |
| kit-dev-coldfire-xilinx_5213 | rooted | auto | - | build failed: killed by the 1800 s wall limit of this backtest (build_budget_seconds=900 did not end it) | - | - | - | 1800 | - | - |
<!-- ITEM1_END -->

Reading the rows:

- **`auto` on a hierarchy = search on every sheet.** The `sheet_layout` block of every `rooted`
  build says *"the design has N sheets; the rule layout draws a single one"*, `"rule"` included.
- **`rule` on the flat (as committed) project**: the rule layout drew the 63-part flat sheet of
  pic_programmer, its own check dropped it (`glyph_on_body x1`), and the search engine drew it.
  On complex_hierarchy (68 parts) the build was refused with a lethal wire-on-pin, as with
  `auto`, so which engine's sheet was refused is not in the result.
- **`build_budget_seconds` did not bound these builds.** The 114-part builds ran far over their
  900 s (multichannel flat: 1,452 s; multichannel `rooted`: 1,307 s, search cut short), and two
  hierarchy builds did not finish: complex_hierarchy `rooted` (stopped by hand at 2,400 s) had
  written only the board-first files, kit-dev `rooted` (killed by a 1,800 s wall limit) one of
  its three sub-sheets (`inout_user`, 73 parts). The machine was loaded (load 7-10 on 24 cores, another backtest's builds
  alongside); the same code wrote pic_programmer's hierarchy in 358 s.
- multichannel flat: `netlist_partition.ok` false with no short and no open — a `renamed` entry
  (net names on the board differ), not a wrong circuit.

**By eye** (renders kept outside the repository, list at the end): our root sheet of the
`rooted` pic_programmer is two empty boxes with a one-line note each and no pins — nothing tells
a reader what flows between them; the 7-part `pic_sockets` sheet is legible (a column of chips,
global labels at every pin); the 56-part "root" sub-sheet and the flat 63-part sheet are a
sprawl of auto-named labels (`Net-(D6-A)`, …) around a dense middle, much harder to read than
the human's two sheets. multichannel `rooted` (search cut short): the root holds five empty
boxes; each channel sheet is a tall column of parts joined almost only by auto-named global
labels (`Net-(C7-Pad2)`, `Net-(IC2A-IN-)`), with overlapping value texts — none of the human
channel strip's left-to-right signal path survives.

## Item 2 — hierarchical projects in Open Schematics

| step | count |
|---|---|
| rows in the 240 shards | 23,391 |
| dropped unread: owners of the #366 test half / #366 excluded projects | 811 / 131 |
| rows left / of them KiCad 6+ | 22,449 / 9,560 |
| rows with a `(sheet` block | 1,124 |
| projects (by `name`) / with a sheet block / with a root | 8,118 / 723 / 722 |
| roots / complete roots (rule 5) | 907 / 172 |
| projects with a complete root | **152** |
| incomplete roots: a sheet file links to no row / to two rows / other | 687 / 44 / 4 |
| of the incomplete: the root is its project's only row / fewer other rows than sheet files / enough rows, but some do not link | 153 / 265 / 317 |
| complete projects with an `OPEN` licence, not a fork | **60** (59 owners) |
| refused for licence: none / NOASSERTION / not found | 67 / 13 / 12 |
| of the 60: every file KiCad 6+ | 60 |
| exact through `sch_to_spec`, numbered, no shared references, a part on a sub-sheet | **52** projects (51 owners) |
| refused there: not exactly KiCad's netlist / shared reference / part without a number | 5 / 2 / 2 roots |
| **DEV set (rules 7-8)** | **30 projects, 30 owners** |

The DEV set: 20-280 parts (median 60), 2-16 sheet instances (median 2), newest file format per project
KiCad 6 (7), 7 (7), 8 (10), 9 (4) and KiCad 6 pre-release formats (2); licences MIT 16, GPL-3.0 6, Apache-2.0 2,
CERN-OHL-P 2, CERN-OHL-S, MPL-2.0, CC0, BSD-3-Clause 1 each. `hdev018` is an older save of
KiCad's own `kit-dev-coldfire-xilinx_5213` demo, the same project as a hier_corpus_157 DEV
project (different file hashes); it is kept as the rules took it and left out of the pooled
`all` numbers. No DEV project is a copy of a hier_corpus_157 TEST demo (checked by root file
name).

**Why whole projects are hard to get back.** The text columns hold no file path. A child is
linked to its sheet block only through uuids; that works for KiCad 7+ files saved inside their
hierarchy and for KiCad 6 roots' instance tables. In 317 incomplete roots the project has enough
rows but a child's instance paths name only the child itself — it was last saved (or opened) as a
root — so nothing in its text says which sheet block it fills. The image column's `path` field
might carry a file name; it was not read (the rule was text columns only), and it is the one
thing that could lift the count.

## Item 3 — what human splits look like

<!-- ITEM3_BEGIN -->
| set | projects | sheet instances per project (min/q1/med/q3/max) | depth | parts per sheet (min/q1/med/q3/max) | ≤ 9 | ≤ 15 | 16-40 | > 40 | projects with a repeated file | instances that repeat a file |
|---|---|---|---|---|---|---|---|---|---|---|
| hier157 | 4 | 2 / 3 / 3 / 3 / 5 | 1 / 1 / 1 / 1 / 1 | 7 / 21 / 26 / 29 / 73 | 1 (8 %) | 3 (23 %) | 7 (54 %) | 3 (23 %) | 2 | 6 |
| hdev | 30 | 2 / 2 / 2 / 4 / 16 | 1 / 1 / 1 / 1 / 2 | 2 / 6 / 21 / 33 / 164 | 36 (34 %) | 46 (43 %) | 40 (37 %) | 21 (20 %) | 5 | 34 |

Sheet instances counted with parts; an instance with no part (a sheet of only sheet boxes, or of only labels) is not a row of `measure.py`.

| set | nets (≥ 2 pins) | inside one sheet | crossing | of crossing: power | global | hierarchical | unnamed | crossing nets per sheet (min/q1/med/q3/max) | hierarchical labels per sub-sheet file (med) |
|---|---|---|---|---|---|---|---|---|---|
| hier157 | 372 | 303 (81 %) | 69 (19 %) | 11 (16 %) | 0 (0 %) | 53 (77 %) | 5 (7 %) | 4 / 4 / 4 / 5 / 56 | 4 |
| hdev | 2247 | 1646 (73 %) | 601 (27 %) | 81 (13 %) | 304 (51 %) | 135 (22 %) | 81 (13 %) | 2 / 4 / 6 / 17 / 56 | 2.0 |

| set | sheets with 0 chips | 1 chip | 2-3 | ≥ 4 | two-pin parts whose chip (rule a) is on their own sheet |
|---|---|---|---|---|---|
| hier157 | 0 (0 %) | 8 (62 %) | 2 (15 %) | 3 (23 %) | 224 (72 %) |
| hdev | 39 (36 %) | 9 (8 %) | 23 (21 %) | 36 (34 %) | 935 (48 %) |
<!-- ITEM3_END -->

**What a sheet is, by eye** (eight human sheets: multichannel's root and a channel, kit-dev's
xilinx sheet, and five sheets of five hdev projects). A sheet is a *function*: a channel
strip, a power section, a display driver bank, an LED/IR driver, a bus-driver bank, a USB port,
a gate driver. Some are one chip and its support (the xilinx CPLD with its decoupling row and
connectors), more are several chips doing one job (six latch+resistor+display groups repeated
in a grid; two regulators plus a supply selector, each under its own text heading), and some are
tiny leaf sheets of 2-6 parts used for repetition (a 3-MOSFET gate stage instanced under an
inverter sheet; 16 instances of a 2-part relay sheet). Inside a large sheet humans group again,
by headings and white space, at about 3-8 parts per group. Ports: hierarchical labels sit on
the left for inputs (QSPI_*, D[0..7], A[0..5]) and outputs on the right where the drawing flows
left to right; buses are used for wide ports. Roots hold either only sheet boxes or the main
chip (an MCU module) with connectors and boxes for its peripherals.

## Item 4 — can the partition be predicted?

<!-- ITEM4_BEGIN -->
| project | parts | human sheets | a: ARI / purity / inv. purity / clusters | b0: ARI / purity / inv. purity / clusters | b: ARI / purity / inv. purity / clusters | c: ARI / purity / inv. purity / clusters |
|---|---|---|---|---|---|---|
| hier157:complex_hierarchy | 68 | 3 | 0.96 / 1.00 / 0.88 / 10 | 0.96 / 1.00 / 0.88 / 10 | 0.96 / 1.00 / 0.88 / 10 | 1.00 / 1.00 / 1.00 / 3 |
| hier157:kit-dev-coldfire-xilinx_5213 | 160 | 3 | 0.14 / 0.96 / 0.29 / 58 | 0.07 / 0.65 / 0.71 / 39 | 0.15 / 1.00 / 0.31 / 61 | 1.00 / 1.00 / 1.00 / 3 |
| hier157:multichannel | 114 | 5 | 0.81 / 0.93 / 0.87 / 12 | 0.02 / 0.28 / 0.94 / 8 | 0.94 / 1.00 / 0.94 / 12 | 0.00 / 0.23 / 1.00 / 1 |
| hier157:pic_programmer | 63 | 2 | 0.05 / 0.98 / 0.29 / 22 | -0.04 / 0.92 / 0.56 / 16 | 0.15 / 1.00 / 0.49 / 21 | -0.09 / 0.89 / 0.90 / 2 |
| hdev:hdev001 | 47 | 2 | 0.13 / 0.96 / 0.47 / 22 | -0.14 / 0.70 / 0.64 / 18 | 0.24 / 1.00 / 0.57 / 22 | 0.00 / 0.70 / 1.00 / 1 |
| hdev:hdev002 | 44 | 2 | 0.07 / 0.98 / 0.30 / 24 | -0.07 / 0.80 / 0.61 / 15 | 0.28 / 1.00 / 0.59 / 17 | 0.00 / 0.73 / 1.00 / 1 |
| hdev:hdev003 | 34 | 2 | 0.05 / 1.00 / 0.21 / 25 | -0.00 / 0.76 / 0.56 / 15 | 0.23 / 1.00 / 0.47 / 18 | 0.00 / 0.56 / 1.00 / 1 |
| hdev:hdev004 | 60 | 2 | 0.19 / 1.00 / 0.47 / 25 | 0.64 / 1.00 / 0.77 / 15 | 0.64 / 1.00 / 0.77 / 15 | 0.00 / 0.77 / 1.00 / 1 |
| hdev:hdev005 | 74 | 3 | 0.44 / 0.99 / 0.43 / 34 | 0.30 / 0.73 / 0.82 / 14 | 0.83 / 1.00 / 0.81 / 17 | 0.00 / 0.55 / 1.00 / 1 |
| hdev:hdev006 | 218 | 5 | 0.15 / 0.78 / 0.50 / 63 | -0.05 / 0.48 / 0.74 / 53 | 0.35 / 1.00 / 0.48 / 104 | 0.01 / 0.38 / 0.98 / 2 |
| hdev:hdev007 | 142 | 3 | 0.38 / 0.92 / 0.52 / 56 | 0.32 / 0.80 / 0.69 / 45 | 0.58 / 1.00 / 0.62 / 52 | 0.92 / 0.97 / 0.97 / 3 |
| hdev:hdev008 | 20 | 2 | 0.71 / 0.95 / 0.80 / 4 | 0.71 / 0.95 / 0.80 / 4 | 0.86 / 1.00 / 0.80 / 5 | 0.00 / 0.70 / 1.00 / 1 |
| hdev:hdev009 | 73 | 3 | 0.21 / 0.95 / 0.41 / 35 | 0.11 / 0.70 / 0.66 / 24 | 0.55 / 1.00 / 0.64 / 28 | 0.00 / 0.52 / 1.00 / 1 |
| hdev:hdev010 | 149 | 10 | 0.19 / 0.76 / 0.44 / 41 | 0.20 / 0.76 / 0.46 / 40 | 0.17 / 1.00 / 0.22 / 91 | 0.00 / 0.34 / 1.00 / 1 |
| hdev:hdev011 | 57 | 2 | 0.01 / 0.81 / 0.46 / 19 | -0.07 / 0.65 / 0.74 / 11 | 0.27 / 1.00 / 0.47 / 23 | 1.00 / 1.00 / 1.00 / 2 |
| hdev:hdev012 | 222 | 9 | 0.00 / 0.60 / 0.45 / 118 | 0.00 / 0.60 / 0.45 / 118 | 0.32 / 1.00 / 0.45 / 127 | 0.00 / 0.11 / 1.00 / 1 |
| hdev:hdev013 | 186 | 2 | 0.63 / 0.95 / 0.94 / 9 | 0.30 / 0.91 / 0.97 / 6 | 0.01 / 1.00 / 0.10 / 88 | 0.00 / 0.88 / 1.00 / 1 |
| hdev:hdev014 | 133 | 4 | 0.21 / 0.82 / 0.50 / 38 | 0.10 / 0.68 / 0.67 / 31 | 0.16 / 1.00 / 0.29 / 71 | 0.00 / 0.43 / 1.00 / 1 |
| hdev:hdev015 | 91 | 4 | 0.09 / 0.95 / 0.38 / 26 | 0.40 / 0.90 / 0.87 / 13 | 0.09 / 1.00 / 0.27 / 25 | 0.00 / 0.80 / 1.00 / 1 |
| hdev:hdev016 | 280 | 5 | 0.21 / 0.93 / 0.30 / 68 | 0.00 / 0.38 / 0.87 / 37 | 0.74 / 1.00 / 0.79 / 54 | 0.00 / 0.26 / 1.00 / 1 |
| hdev:hdev017 | 41 | 2 | 0.53 / 1.00 / 0.66 / 10 | -0.02 / 0.71 / 0.90 / 5 | 0.78 / 1.00 / 0.90 / 6 | 0.00 / 0.68 / 1.00 / 1 |
| hdev:hdev018 | 160 | 3 | 0.14 / 0.96 / 0.29 / 58 | 0.07 / 0.65 / 0.71 / 39 | 0.15 / 1.00 / 0.31 / 61 | 1.00 / 1.00 / 1.00 / 3 |
| hdev:hdev019 | 99 | 2 | 0.11 / 0.91 / 0.34 / 32 | 0.08 / 0.80 / 0.73 / 23 | 0.48 / 1.00 / 0.64 / 33 | 0.00 / 0.68 / 1.00 / 1 |
| hdev:hdev020 | 50 | 2 | 0.28 / 0.94 / 0.52 / 19 | 0.10 / 0.80 / 0.62 / 16 | 0.44 / 1.00 / 0.62 / 17 | 0.00 / 0.50 / 1.00 / 1 |
| hdev:hdev021 | 35 | 2 | 0.00 / 1.00 / 0.09 / 34 | -0.02 / 0.77 / 0.60 / 15 | 0.24 / 1.00 / 0.51 / 19 | 0.00 / 0.63 / 1.00 / 1 |
| hdev:hdev022 | 35 | 3 | 0.16 / 0.86 / 0.63 / 12 | 0.13 / 0.83 / 0.63 / 11 | 0.21 / 1.00 / 0.46 / 20 | 0.00 / 0.77 / 1.00 / 1 |
| hdev:hdev023 | 36 | 3 | 0.31 / 0.97 / 0.50 / 8 | 0.21 / 0.78 / 0.94 / 3 | 0.95 / 1.00 / 0.83 / 9 | 0.00 / 0.72 / 1.00 / 1 |
| hdev:hdev024 | 54 | 2 | 0.03 / 0.96 / 0.17 / 34 | -0.04 / 0.72 / 0.57 / 22 | 0.08 / 1.00 / 0.28 / 34 | 0.00 / 0.61 / 1.00 / 1 |
| hdev:hdev025 | 51 | 16 | -0.25 / 0.43 / 0.63 / 19 | -0.26 / 0.41 / 0.69 / 15 | 0.02 / 1.00 / 0.33 / 48 | 1.00 / 1.00 / 1.00 / 16 |
| hdev:hdev026 | 61 | 2 | 0.18 / 1.00 / 0.43 / 24 | 0.42 / 1.00 / 0.66 / 19 | 0.42 / 1.00 / 0.66 / 19 | 0.00 / 0.70 / 1.00 / 1 |
| hdev:hdev027 | 104 | 2 | 0.07 / 0.96 / 0.16 / 51 | 0.08 / 0.87 / 0.28 / 41 | 0.08 / 1.00 / 0.23 / 61 | 0.00 / 0.50 / 1.00 / 1 |
| hdev:hdev028 | 60 | 2 | 0.03 / 0.93 / 0.43 / 13 | -0.09 / 0.93 / 0.83 / 11 | 0.11 / 1.00 / 0.50 / 14 | 0.00 / 0.93 / 1.00 / 1 |
| hdev:hdev029 | 47 | 4 | -0.21 / 0.55 / 0.62 / 16 | -0.22 / 0.55 / 0.70 / 12 | 0.22 / 1.00 / 0.51 / 24 | 0.00 / 0.55 / 1.00 / 1 |
| hdev:hdev030 | 58 | 2 | 0.10 / 0.95 / 0.34 / 21 | 0.03 / 0.84 / 0.79 / 12 | 0.41 / 1.00 / 0.62 / 21 | 0.00 / 0.79 / 1.00 / 1 |

Pooled (per set; `hdev018` is an older save of hier157's kit-dev demo and is left out of `all`). An ARI over the concatenated projects would count every pair of parts from two projects as an agreement, so the pooled ARI is the part-weighted mean of the per-project ARIs; purity pools directly.

| set | measure | a | b0 | b | c |
|---|---|---|---|---|---|
| hier157 (4) | part-weighted mean ARI | 0.45 | 0.19 | 0.51 | 0.55 |
| hier157 | median ARI | 0.47 | 0.04 | 0.55 | 0.50 |
| hier157 | purity | 0.96 | 0.65 | 1.00 | 0.77 |
| hier157 | inverse purity | 0.55 | 0.78 | 0.61 | 0.99 |
| hier157 | clusters per human sheet (median) | 7.2 | 5.7 | 6.9 | 1.0 |
| hdev (30) | part-weighted mean ARI | 0.18 | 0.10 | 0.35 | 0.15 |
| hdev | median ARI | 0.14 | 0.07 | 0.28 | 0.00 |
| hdev | purity | 0.87 | 0.70 | 1.00 | 0.59 |
| hdev | inverse purity | 0.45 | 0.70 | 0.49 | 1.00 |
| hdev | clusters per human sheet (median) | 11.2 | 7.5 | 9.4 | 0.5 |
| all (33) | part-weighted mean ARI | 0.22 | 0.12 | 0.38 | 0.16 |
| all | median ARI | 0.15 | 0.07 | 0.28 | 0.00 |
| all | purity | 0.88 | 0.70 | 1.00 | 0.59 |
| all | inverse purity | 0.47 | 0.71 | 0.51 | 0.99 |
| all | clusters per human sheet (median) | 11.0 | 7.5 | 9.3 | 0.5 |
<!-- ITEM4_END -->

**Where the predictions go wrong.**

- (a) around chips: almost never mixes two human sheets (purity 0.88), but splits every sheet
  into ~10 pieces, because a human sheet holds several chips and, in a third of sheets, no chip
  at all (passive networks, connectors of < 5 pins, transistor stages). Where it does mix
  sheets (purity < 0.8 on 5 hdev projects) it is always one cluster that grew through chains of
  two-pin parts: a hub chip that collects 79 parts from 5 sheets (hdev006), a connector of
  ≥ 5 pins that collects one part from each of 16 relay sheets (hdev025), a chip-less LED/
  passive web of 101 parts over 9 sheets (hdev012), three gate drivers each reaching into three
  sheets (hdev010). Capping the hops, or not passing through a part of the next sheet's kind,
  is where a rule would go next; it was not tried.
- (b0) components without power nets: one big component per project swallows most of it (a
  bus or a reset net joins everything), so it scores high inverse purity and low purity.
- (b) the upper bound that reads the answer (removes the human crossing nets) still only
  reaches ARI 0.38: the parts inside one human sheet are often not connected without the power
  nets — a sheet is a function, not a connected cluster.
- (c) annotation: perfect on the 5 projects that number per sheet (KiCad's `×100` option, and a
  16-sheet relay board), nothing on the rest.

## Item 5 — human sheets of ≤ 15 parts drawn alone

<!-- ITEM5_BEGIN -->
| engine | sheets | drawn | declined | crashed | cut off at the 720 s wall | netlist ok | ERC clean | owner checks O16-O20 clean | kept by build_project's drop checks | rules missed (any) | undecided (any) | unknown parts (any) | cut short | seconds (median / max) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| rule | 27 | 27 | 0 | 0 | 0 | 27 | 25 | 26 | 26 | 19 | 2 | 4 | 0 | 5.6 / 61.1 |
| search | 27 | 25 | 0 | 1 | 1 | 25 | 23 | 12 | n/a | n/a | n/a | n/a | 3 | 74.9 / 720 |

| sheet | parts | rule: result | netlist | ERC | missed | faults | kept | undecided | unknown | cut short | s | search: result | netlist | ERC | cut short | s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| complex_hierarchy/ | 10 | drawn | True | 0 | O2 | glyph_on_bodyx1 | no | 0 | 0 | - | 2.6 | drawn | True | 0 | - | 104.3 |
| hdev001/Sensor/ | 14 | drawn | True | 0 | O2 | - | yes | 0 | 1 | - | 10.5 | drawn | True | 0 | - | 74.9 |
| hdev002/Volume Board/ | 12 | drawn | True | 0 | O2 | crossingx6 | yes | 0 | 0 | - | 27.8 | drawn | True | 0 | True | 667.8 |
| hdev003/MEM_CONN/ | 15 | drawn | True | 2 | O2,O13 | crossingx5 | yes | 1 | 1 | - | 31.4 | drawn | True | 2 | - | 403.9 |
| hdev004/Power Management/ | 14 | drawn | True | 0 | - | crossingx2 | yes | 0 | 0 | - | 15.6 | drawn | True | 0 | - | 181.8 |
| hdev005/ | 9 | drawn | True | 0 | - | - | yes | 0 | 0 | - | 1.0 | drawn | True | 0 | - | 68.5 |
| hdev008/ | 6 | drawn | True | 0 | O2 | crossingx1 | yes | 0 | 0 | - | 0.4 | drawn | True | 0 | - | 43.7 |
| hdev008/signal generator/ | 14 | drawn | True | 0 | O2 | - | yes | 0 | 0 | - | 14.5 | drawn | True | 0 | - | 77.1 |
| hdev009/Power/ | 14 | drawn | True | 0 | - | - | yes | 0 | 0 | - | 11.5 | drawn | True | 0 | - | 86.6 |
| hdev010/USB/ | 4 | drawn | True | 0 | O2 | - | yes | 0 | 1 | - | 2.1 | drawn | True | 0 | - | 59.4 |
| hdev010/inverter stage/gate/ | 6 | drawn | True | 0 | - | crossingx1 | yes | 0 | 0 | - | 7.6 | drawn | True | 0 | - | 13.2 |
| hdev014/ | 12 | drawn | True | 0 | O2,O14 | crossingx2 | yes | 0 | 0 | - | 5.6 | cut off | None | None | - | 720 |
| hdev015/FPGA, SD and RP2040/ | 6 | drawn | True | 0 | O2 | crossingx7,text_on_crossx1 | yes | 0 | 0 | - | 43.1 | drawn | True | 0 | True | 504.1 |
| hdev015/Power/ | 9 | drawn | True | 1 | O2 | - | yes | 0 | 0 | - | 2.4 | drawn | True | 1 | - | 22.4 |
| hdev015/ | 3 | drawn | True | 0 | O2 | - | yes | 0 | 0 | - | 1.1 | drawn | True | 0 | - | 113.0 |
| hdev016/Analogeingänge/ | 6 | drawn | True | 0 | - | - | yes | 0 | 0 | - | 1.3 | drawn | True | 0 | - | 10.0 |
| hdev017/Analog/ | 13 | drawn | True | 0 | O2 | crossingx14,glyph_on_textx1 | yes | 0 | 0 | - | 61.1 | drawn | True | 0 | - | 276.9 |
| hdev021/busdrivers/ | 13 | drawn | True | 0 | O2 | crossingx23 | yes | 0 | 0 | - | 18.2 | crashed | None | None | - | 149.4 |
| hdev022/Photodiode 1/ | 4 | drawn | True | 0 | - | - | yes | 0 | 0 | - | 2.1 | drawn | True | 0 | - | 9.5 |
| hdev023/ | 5 | drawn | True | 0 | O2 | crossingx3 | yes | 0 | 0 | - | 9.8 | drawn | True | 0 | - | 57.4 |
| hdev023/pin_button/ | 5 | drawn | True | 0 | - | - | yes | 0 | 1 | - | 0.2 | drawn | True | 0 | - | 11.0 |
| hdev025/_relay10/ | 2 | drawn | True | 0 | - | - | yes | 0 | 0 | - | 0.1 | drawn | True | 0 | - | 18.2 |
| hdev028/RPi_GPIO/ | 4 | drawn | True | 0 | O2 | crossingx1 | yes | 0 | 0 | - | 1.4 | drawn | True | 0 | - | 48.9 |
| hdev029/cir/ | 7 | drawn | True | 0 | O13 | - | yes | 0 | 0 | - | 0.4 | drawn | True | 0 | - | 13.0 |
| hdev030/motor/ | 12 | drawn | True | 0 | O2 | wire_on_glyphx3,wire_on_namex3 | yes | 0 | 0 | - | 1.2 | drawn | True | 0 | True | 562.6 |
| multichannel/ | 10 | drawn | True | 0 | O2 | - | yes | 0 | 0 | - | 6.6 | drawn | True | 0 | - | 236.2 |
| pic_programmer/pic_sockets/ | 7 | drawn | True | 0 | O2 | crossingx4 | yes | 1 | 0 | - | 7.6 | drawn | True | 0 | - | 46.9 |

Interface nets (crossing nets of the human design) on the drawn sheets: what names them, and where (x across the drawing, 0 = left, 1 = right), against the shape of the human sheet's hierarchical label of that name.

| engine | interface nets | named by local label | global label | hierarchical label | power symbol | not named | human input: median x | human output: median x | human bidir/passive: median x |
|---|---|---|---|---|---|---|---|---|---|
| rule | 311 | 231 | 0 | 0 | 69 | 11 | 0.49 (n=18) | 1.00 (n=1) | 1.00 (n=2) |
| search | 246 | 59 | 144 | 0 | 42 | 1 | 0.42 (n=52) | 0.71 (n=6) | 0.30 (n=2) |
<!-- ITEM5_END -->

**By eye, nine rule-drawn sheets** (renders kept outside the repository):

- the power sheet of `hdev009` (two regulators + a supply selector, 14 parts) is the best: one
  line from the input jack on the left through both regulators to `+3V3` on the right, a ground
  rail under it;
- the 14-part op-amp signal generator of `hdev008` is clean (input left, output right, feedback
  above);
- the 7-part LED/IR driver sheet of `hdev029` is clean and tiny;
- multichannel's root (summing amp + bias generator + two jacks) is legible but its output jack
  stands top left with long loops back to it;
- pic_programmer's sockets sheet (five sockets/chips, all pins on four nets) is a web of long
  wires across the sockets — the human's own drawing (and ours by search) names those nets at
  each pin instead;
- `hdev017` (two ADCs, a terminal block, 13 parts) and `hdev021` (bus drivers, 13 parts) are
  readable but crowded with crossings (14 and 23 counted by the layout itself).

**Against the search engine, by eye, on three of the same sheets** (hdev009 power, hdev008
signal generator, multichannel root): the search drawings scatter the parts and join most nets
by auto-named labels (`Net-(U2-+)`, `Net-(D1-K)`, eight times on a 14-part sheet), the
regulator chain of hdev009 no longer reads left to right, and the op-amp's feedback becomes
labels. On these three the rule drawing is clearly the easier read. (Not judged blind.)

**Ports.** Every interface net that is not a supply came out as a *local* label (231) or
not named at all because both its pins are on this sheet and a wire joins them (11); supplies
became glyphs (69). The labels stand at the free end of a stub next to the pin, wherever the pin
is: human inputs land at x = 0.49 across the drawing at the median (n = 18) — no left-for-inputs,
right-for-outputs rule. The search engine names the interface mostly with global labels (144 of
246; 59 local, 42 power), its human inputs at x = 0.42 (n = 52): no side rule either.

## What this says for #719

- **A human sheet is a usable definition of a block, but not of the block the rule layout
  wants.** Human sheets are functions of median ~20 parts (43 % at ≤ 15, a fifth over 40). The
  data supports a two-level block: the sheet (a function, 15-40 parts) as the unit of the page and
  of the ports, and chip clusters (rule a: 3-8 parts, nearly never crossing a sheet boundary,
  purity 0.88) as the unit the rule layout draws, composed inside the sheet. A partition around
  each chip will not give you the human sheet (ARI 0.22); it gives the sub-blocks of it.
- **Block size**: the rule layout's 15 covers 43 % of human sheets whole, and every chip cluster.
  Drawing a whole human sheet needs 16-40 for another 37 %.
- **Inter-block nets**: humans cross sheets with global labels first (51 %), hierarchical labels
  (22 %) and power symbols (13 %); 13 % of crossing nets are named by neither side's label. The
  search engine's hierarchy writes global labels and no sheet pins; the rule layout writes local
  labels, which would disconnect a sub-sheet. Whichever is chosen, the rule layout needs a way to
  be told that a net is a port (and its direction) and to write it as a hierarchical or global
  label — today the spec has no port key, and a direction is only guessed from a net's name.
- **Is the rule layout usable per sheet inside a hierarchy today? No, not without code**: the
  hierarchy path never calls it (`several_sheets`), the committed hier specs do not even take the
  hierarchy path (root parts `sheet: null`), and its sheets would come out with local-label
  ports. Alone, it draws all 27 small human sheets, most in seconds, 26 of 27 past
  `build_project`'s own checks — so the drawing is not the obstacle; the plumbing (call it per
  sub-sheet, ports as hierarchical/global labels, the root's pins) is.
- **Against**: on the larger sheets (pic_sockets, hdev017, hdev021) the rule drawing is a web
  of long wires where the human named nets at the pins; the search engine on a hierarchy did not finish
  in 30-40 min on two of the four DEV projects and ran past its budget on a third, on a loaded
  machine — the fallback the hybrid leans on is not cheap here either.

## Machine load

Shared machine (24 cores, another backtest and its builds alongside). Load average (1 min) was
6.4-10.0 through every timed run; each row of `data/engines_today.jsonl` and
`data/sheet_alone_*.jsonl` carries the load before and after it. At most two timed jobs of
this backtest ran at once. Search-engine seconds here are not comparable with an idle machine.

## Not done, and limits

- Item 1: `rule` on the flat multichannel and kit-dev, and `auto` on the flat kit-dev, were cut
  from the queue for time (the item's ~2 h budget was spent by then). The two hierarchy builds
  that did not finish were stopped by hand (2,400 s) and by a 1,800 s wall limit; why the budget
  did not end them was not diagnosed.
- Item 2: children were linked by uuid only; the image column's file path was not read.
- Item 3/4 use KiCad's netlist and the files' own labels; a crossing net named by a bus label of
  another shape or by a label with a different text counts as `unnamed`. Repeated sheets are
  counted per instance (their parts are distinct references).
- Item 5: the standalone sheets carry no port key (the spec has none); the search engine's sheets
  were not looked at by eye; no blind judge was run (the owner has judged nothing from this).
- One rule-layout run per sheet; one search run per sheet; no repeat for noise.

## Files

| file | what |
|---|---|
| `scan.py` | the 240 shards, text columns only, locked owners dropped unread |
| `sheets.py` | a small S-expression reader: sheet blocks, symbols, instance paths, labels |
| `select_projects.py` | links, completeness, licences, the census and the DEV selection; `fetch` rebuilds the projects |
| `manifest.json` | the DEV set: per project its files (shard, row, SHA-256, path in the project), licence, sheet tree; the counts |
| `measure.py` | items 3-4 per project |
| `engines_today.py` | item 1, one build per call |
| `sheet_alone.py` | item 5 |
| `analyze.py` | the tables in this README from `data/` |
| `data/measure_hier.jsonl`, `data/measure_hdev.jsonl` | items 3-4 rows, one per project, with each part's human sheet and predicted cluster |
| `data/engines_today.jsonl` | item 1 rows |
| `data/sheet_alone_rule.jsonl`, `data/sheet_alone_search.jsonl` | item 5 rows |
| `data/counts.json` | item 2 counts (uuid links; `counts_pins.json`: the sensitivity with pin links) |

Reproduce: `scan.py` (throwaway venv with pyarrow, fsspec, aiohttp), `select_projects.py
refacts|count --uuid-only|licences|select|fetch`, then `measure.py`, `sheet_alone.py` and
`engines_today.py` from `kicad_mcp/` of a #366 worktree (`import kicad_mcp` first), then
`analyze.py`.
