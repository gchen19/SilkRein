# Phase 10b extractor — test report

- **Model:** `claude-opus-5-5`
- **Started:** 2026-12-04T05:54:03Z
- **Finished:** 2026-12-04T06:03:42Z
- **Wall time:** 578.97s
- **Parts run:** 11
- **Corpus:** `~/SilkRoute/kicad_mcp/tests/datasets/phase_10b`
- **Land-pattern check pass:** on

## Summary

| Status | Count |
|---|---:|
| `PASS` | 5 |
| `FAIL` | 1 |
| `NO_GROUNDTRUTH_PARTIAL` | 5 |
| `NO_GROUNDTRUTH` | 0 |
| `EXTRACT_FAILED` | 0 |
| **Scored (pass / total)** | **5 / 6** (83%)|

## Token usage

| Metric | Total |
|---|---:|
| Input tokens (fresh) | 364,469 |
| Output tokens | 33,213 |
| Cache read | 52,370 |
| Cache creation | 5,237 |
| Check pass input (all) | 455,505 |
| Check pass output | 31,082 |

## Per-part results

| Slug | Tier | Status | Score | Geom | Pin | Input/Output | Time | Error |
|---|---|---|---:|---:|---:|---|---:|---|
| `27C256_DIP28` | through_hole | `NO_GROUNDTRUTH_PARTIAL` | — | — | — | 6,373/3,415 | 26.0s |  |
| `2N3904_TO92` | through_hole | `FAIL` | 0.79 | 59% | 100% | 20,238/992 | 11.0s |  |
| `LM7805_TO220` | through_hole | `NO_GROUNDTRUTH_PARTIAL` | — | — | — | 37,918/1,949 | 20.4s |  |
| `NE555_DIP8` | through_hole | `PASS` | 0.84 | 100% | 69% | 34,710/1,659 | 15.1s |  |
| `SN7400_DIP14` | through_hole | `PASS` | 1.00 | 100% | 100% | 34,151/2,141 | 18.4s |  |
| `LM358_SOIC8` | smt_jellybean | `PASS` | 0.94 | 100% | 88% | 36,550/1,304 | 11.6s |  |
| `MMBT3904_SOT23` | smt_jellybean | `PASS` | 0.83 | 100% | 67% | 28,227/1,311 | 12.4s |  |
| `SN74LVC245_TSSOP20` | smt_jellybean | `PASS` | 1.00 | 100% | 100% | 35,702/2,118 | 16.8s |  |
| `STM32F407VET6_LQFP100` | smt_jellybean | `NO_GROUNDTRUTH_PARTIAL` | — | — | — | 43,716/3,759 | 30.9s |  |
| `STM32L412_WLCSP36` | bga | `NO_GROUNDTRUTH_PARTIAL` | — | — | — | 41,653/4,356 | 35.7s |  |
| `iMX_RT1062_MAPBGA196` | bga | `NO_GROUNDTRUTH_PARTIAL` | — | — | — | 45,231/10,209 | 69.1s |  |

## Land-pattern check pass

| Slug | Ran | OK | Geom before | Geom after | Pass before | Pass after | Fields changed | Error |
|---|---|---|---:|---:|---|---|---:|---|
| `27C256_DIP28` | True | True | — | — | None | None | 0 |  |
| `2N3904_TO92` | True | True | 59% | 59% | False | False | 0 |  |
| `LM7805_TO220` | True | True | — | — | None | None | 0 |  |
| `NE555_DIP8` | True | True | 100% | 100% | True | True | 0 |  |
| `SN7400_DIP14` | True | True | 100% | 100% | True | True | 0 |  |
| `LM358_SOIC8` | True | True | 100% | 100% | True | True | 0 |  |
| `MMBT3904_SOT23` | True | True | 100% | 100% | True | True | 0 |  |
| `SN74LVC245_TSSOP20` | True | True | 100% | 100% | True | True | 0 |  |
| `STM32F407VET6_LQFP100` | True | True | — | — | None | None | 0 |  |
| `STM32L412_WLCSP36` | True | True | — | — | None | None | 0 |  |
| `iMX_RT1062_MAPBGA196` | True | True | — | — | None | None | 0 |  |

## Failure details

### `2N3904_TO92` — FAIL

- Part: `2N3904` (TO-92)
- Score: 0.79 (geom 59%, pin 100%)
- Pin count match: True
- Negative pins: False
- Geometric failures: 7, pin failures: 0

