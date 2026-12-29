# A scoreboard for the rule layout (prototype)

What does the rules engine ship on 149 real circuits, and what got worse since the last run? The reasons, the draft
definition of a usable sheet and the decisions still open are in
[`design/sch_rules_train_2026-12-27.md`](../../design/sch_rules_train_2026-12-27.md). Nothing here gates anything.

| file | what it does |
|---|---|
| `scoreboard.py` | builds each circuit with `build_project`, measures the sheet file, prints one JSON row per circuit |
| `report.py` | `table`: grades the rows. `compare`: what got worse between two runs. The definition is one block at its top |
| `test_report.py` | each kind of change lands in the right place of `compare` (no CI lane runs this folder) |
| `invariance.py` | draws a circuit again with its lists in another order, and with other signal names |
| `data/baseline_2026-12-27.jsonl` | rows of `main` at `89567455`, KiCad 10.0.9 |
| `data/invariance_2026-12-27.jsonl` | 48 circuits, same commit |

## Run it

It needs KiCad 10 and the development half of the corpus (`experiments/open_schematics_366`). About 15 minutes on 4 cores.
From this folder, with `CIRCUITS`, `OUT` and the row files outside the repository:

```bash
python ../open_schematics_366/corpus.py fetch CIRCUITS
```

```bash
python scoreboard.py CIRCUITS OUT --jobs 4 > head.jsonl
```

```bash
python report.py table head.jsonl
```

```bash
python report.py compare data/baseline_2026-12-27.jsonl head.jsonl
```

* On `main` of 2026-12-27 the fetch stops at `dev008`: two pins of one part share a number, which the reader refuses since
  #911. The circuit is in `EXCLUDED`; the corpus script needs the same exception.
* The `test` half stays locked. `scoreboard.py` refuses its ids.
* `cut_short` in a row means that the clock ended the search. Such a row is graded "not assessed" and left
  out of the sums: run it again on an idle machine.
* Compare two runs only when they were made with the same KiCad version.

## What a row holds

`drawn_by` is `rule`, `fallback` (the stage handed the sheet to the search engine, which is not started here) or
`crashed`. `limits` are counts by the scorer of #812, `rules` the verdicts of `owner_rules.py` on the file, `engine_rules`
the engine's own. A rule is `met`, `missed`, `n/a` or `unchecked`, and these are never added together. `human` is
the original author's drawing, measured the same way. `joined_pins` counts the pins on nets with two pins or more,
supplies included: known before anything is drawn, so an engine cannot change it. `named_nets` counts the nets that
the sheet joins by label.

Rows carry ids, counts and codes only. The circuits belong to other people: no net name, part value, finding text
or picture of theirs goes into this repository.
