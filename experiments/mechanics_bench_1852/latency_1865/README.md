# SR-1865 — where a `build_project` spends its wall time

Measured 2026-10-06 at `origin/main` @ 0caa3b22 with `../profile_stages.py`: each
fixture is built once plain (the wall time) and once under cProfile (the split).
Shares are of the profiled build; the profiler roughly doubles the wall time, more
on the call-heavy refine loop.

| fixture | plain s | load (1 min, start→end) | declined | pipeline runs | glyph_pierce | legibility_refine | wire_hygiene | other |
|---|---|---|---|---|---|---|---|---|
| rp2040_min__E_haiku | 510.8 | 4.6→2.5 | 7 | 3 | 15 % | 71 % | 2 % | 13 % |
| daq_node__E_fable | 156.1 | 27.4→29.9 | 0 | 1 | 53 % | 0 % | 34 % | 14 % |
| rp2040_min__E_fable | 106.7 | 27.9→28.1 | 0 | 1 | 48 % | 0 % | 3 % | 49 % |
| rp2040_min__E_sonnet | 74.3 | 32.4→31.6 | 0 | 1 | 75 % | 0 % | 12 % | 14 % |
| rp2040_min__E_opus | 73.1 | 24.7→21.3 | 0 | 1 | 48 % | 0 % | 4 % | 48 % |
| afe4ch__E_opus | 43.8 | 19.3→22.6 | 0 | 1 | 63 % | 0 % | 9 % | 28 % |
| afe4ch__E_fable | 17.4 | 20.2→20.1 | 0 | 1 | 66 % | 0 % | 13 % | 21 % |
| afe4ch__E_sonnet | 15.4 | 1.8→2.1 | 0 | 1 | 51 % | 0 % | 15 % | 34 % |

**Only two rows are idle-box timings** (`rp2040_min__E_haiku`, `afe4ch__E_sonnet`).
Another agent's gate train started during the run, so the other six `plain s`
values were taken at load 20–32 and are not comparable with the issue's table.
The shares are the result; they do not depend on load.

## What it shows

1. **One stage is half to three quarters of every ordinary build:**
   `_stage_power_glyph_pierce` (`refine_glyph_pierce`). It gates each power-glyph
   re-face on a full serialize and score of the sheet. On `afe4ch__E_fable` that
   is 353 `score_pool` calls for one build.
2. **The slow outlier is `legibility_refine`, not the re-runs themselves.**
   `rp2040_min__E_haiku` ran the pipeline 3 times, and `legibility_refine` ran in
   2 of them. Both runs used all 40 iterations without converging: 11 260 full
   scores, 71 % of the build. On the seven fixtures with no declined entry it did
   not run at all.
3. **`_stage_wire_hygiene` matters only on the 93-part sheet** (34 % on
   `daq_node__E_fable`), mostly its own scorer calls.
4. On `rp2040_min__E_fable` and `__E_opus` about 40 % of the build is outside the
   schematic pipeline (`build_project` minus `_run_once`). Not split further here.

## Files

`<fixture>.json` — `plain_s`, `profiled_s`, load before and after each, `uptime`,
declined count, and per function (`_stage_*` plus the known multipliers) the call
count and cumulative seconds. `afe4ch__E_haiku` is absent: its build fails on the
fixture's own `constraints.json`.
