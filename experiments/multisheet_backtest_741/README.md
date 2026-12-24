# #741 — the rule layout on multi-sheet designs, and block partitions read off human sheet splits

Status: rules fixed, nothing drawn yet. Results follow in later commits of the same PR.

## Rules (fixed before any project was selected or drawn)

### Data that stays locked

- The `test` half of `experiments/open_schematics_366` (ids `test*`) and every project owner the
  #366 manifest assigns to `test`: their rows are dropped by `scan.py` before their text is read.
  The 39 projects of the #366 `excluded.json` are dropped the same way.
- The TEST projects of `experiments/hier_corpus_157/split.json`: no script here opens their specs
  or files (`engines_today.py` refuses a non-DEV name before it opens anything).

### Item 2: the open-schematics DEV set of hierarchical projects

1. Rows: the 240 shards `corpus.py` scans (`bshada/open-schematics` at revision
   `5c74c3648d22e73426bbeb4691397d9cc8053e34`, the 939 shards shuffled with seed 366, the first
   240), text columns `name` and `schematic` only.
2. A *project* is a dataset `name`. Its *owner* is the part before the `/`, lower case.
3. A *root* is a KiCad 6+ file of a project that has at least one `(sheet …)` block and is not
   itself a child (rule 4) of another file of the same project.
4. A *child link* is found from the text alone, never from a file name (the rows carry none):
   KiCad 7+ — a file whose symbol or sheet-block instance paths start with the root's uuid
   followed by the sheet block's uuid; KiCad 6 — a file whose symbol uuids appear under
   `/<sheet uuid>/…` in the root's `symbol_instances`. Nested sheets the same way, one level at a
   time. A file that matches two different sheet files is ambiguous and the project is out.
5. *Complete*: every `Sheetfile` referenced from the root, recursively, is linked to a row.
6. Then, in this order: licence (GitHub's, looked up as `corpus.py licences` does) in the #366
   `OPEN` list and not a fork; every file KiCad 6+; reassembled under the `Sheetfile` names, with
   the root named for the project name its children's instances record, `sch_to_spec` reads it
   and its spec is exactly KiCad's netlist; every part has a number, no two parts share a
   reference; at least one sub-sheet instance holds a part.
7. One project per owner (the owner's first complete project in the order of
   `sha256("741:" + root file sha256)`), and no second project with the same symbols and net
   sizes (`corpus.py shape_of` over the whole project).
8. Owners are taken in the order of `sha256("741:" + owner)` until 30 projects are in. All are
   DEV; there is no test half here.

### Items 3 and 4: measures (definitions in `measure.py`'s docstring)

Parts, chips (≥ 5 symbol pins), power nets (power-symbol values or `POWER_RE`), crossing nets
(pins on two or more sheet instances), how a crossing net is expressed (power, global,
hierarchical, unnamed — first that applies). Predicted partitions: (a) around each chip,
nearest chip by hops over non-power nets through non-chip parts; (b0) connected components
without power nets; (b) components without power nets and without the human crossing nets (it
reads the answer, an upper bound); (c) annotation hundreds. Agreement: adjusted Rand index,
purity and inverse purity per project; pooled over all parts with clusters keyed by project.

### Item 5: sheets the rule layout can draw

Every human sheet instance of 1 to 15 parts of the DEV projects (one instance per repeated
file: the first in path order), as a standalone spec: its parts, the nets among them, and every
crossing net cut to the pins on this sheet, named by the last segment of KiCad's name for it
(`/CH1/IN` -> `IN`, the text of the human sheet's label; a clash with another net of the sheet
gets the full name). Nothing marks a net as a port: the spec has no such key, so each engine
writes the interface its own way, and that is measured (label kind, which side of the drawing). Drawn by the
rule layout (`rule_bridge.draw_sheet`, as `score.py` does, 120 s) and by the search engine
(`build_project(sheet_layout="search")` with `build_budget_seconds=600`), at most two jobs at
once, load recorded with each row.
