# Next-session kickoffs — index

Self-contained handoffs for the parallel agents. Each doc is pickup-cold. Map +
collision rules: `../NEXT_SESSION_BACKLOG.md`, `../io_labels/NEXT_SESSION_PARALLEL_PLAN.md`.

Branch base for greenfield items: `greenfield-sch-motifs` (origin `c54067e` or later —
`git fetch` first). Each agent takes its OWN worktree so they don't share a working tree:
```
git worktree add ../SilkRoute-<slug> -b <slug> greenfield-sch-motifs
```

| # | kickoff | branch / area | owns (edit) | parallel-safe with |
|---|---|---|---|---|
| 1 | `1_E-A1_fan_down_placer.md` | greenfield | `placer.py`, `auto.py` dispatch | 2, 3 |
| 2 | `2_E-A2_label_far_end.md` | greenfield | `motifs.py` label sites | 1, 3 |
| 3 | `3_value_overlap_packing.md` | greenfield | `serialize.py` field placement | 1, 2 |
| 6 | `6_datasheet_nogold_recipe.md` | branch off `main` | `authoring/recipes/library/<part>.json` + tests | everything |
| 7 | `7_opamp_multigate_fix.md` | branch off `main` | `authoring/sch/emit.py` | everything |

(Items 4 = pcb `place_intent` default, 5 = router K1 net-class split — already taken by other agents.)

**Hard sync:** the reconcile=ON + re-baseline barrier runs AFTER 1+2 land (own step, one agent).

**Every agent, every commit:** run the gates in your kickoff, OPEN THE PNG, run the diag
detectors (clutter is SOFT/HARD, not the production lex — don't trust the lex tuple alone),
and `git fetch` + check `git log origin/<branch>` before pushing (multiple agents per branch).
