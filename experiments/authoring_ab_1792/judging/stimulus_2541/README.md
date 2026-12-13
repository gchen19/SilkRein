# SR-2540 / SR-2541 / SR-2544 — recorded PCB pairs re-judged under the panel-stack stimulus (2026-11-09)

The results note is `../../RESULTS_STIMULUS_2541.md`. Nothing here was re-routed: every board is the
committed arm output (`runs/`, `runs_r3/`, `runs_r5/`, `runs_r6/`, `runs_r7/`), re-rendered by
`harness/pcb_stimulus.py` into a scratch copy.

**Pair sets** live in `pairs/<set>/`: `key.json` is `compose_pairs.py`'s sealed side key and
`batch1/manifest.json` lists the composed images. The PNGs are not committed;
`judge_pipeline.sh render compose` regenerates them (sides are seeded, so the keys match).

| set | pairs | seed | what |
|---|---|---|---|
| `r7_primary_pcb` | 9 + 4 controls | 2379 | round 7, E7 vs the same caller's A — the key is byte-identical to `../r7/pairs/primary_pcb/key.json` |
| `r7_secondary_pcb` | 9 + 4 controls | 2381 | round 7, E7 vs the same caller's E6 — key identical to `../r7/pairs/secondary_pcb/key.json` |
| `r6_daq_fable` | 2 + 4 controls | 2544 | round 6, Fable's daq_node E6 (8 decaps on B.Cu under U1) vs A and vs its round-5 E. Fixture `daq_node__<other arm>`; arm `ref` is that other arm |
| `xcaller_pcb` | 15 + 4 controls | 2551 | cross-caller (`../xcaller_1852`): the same arm built by two callers, all 15 PCB pairs in one batch. Fixture `<circuit>__<arm>~<caller x>~<caller y>`; arms `x` / `y` |

**Ballots** live in `ballots/<set>/{std,mir}/batch1/` (`judge_api.py`, effort high).
STD = `j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1`; MIR is each judge in the
other orientation. Each `api_run.json` carries per-ballot tokens, USD, the pixels sent, each side's
panel list, `system_sha256.pcb` and `stimulus_kind.pcb = pcb_stack_v1`.

**`analysis.md`** is the verbatim output of `judge_pipeline.sh report`: `judge_report.py` per set, then
`harness/compare_stimulus.py` against the recorded ballots of `../r7`, `../r6` and `../xcaller_1852`.
`render.log` is the render stage's output (panel lists, track visibility and side-overlap per board);
`judge.log` is the API run log.
