# Phase 10b extractor — test report

- **Model:** `claude-opus-4-7 (mocked fixture response)`
- **Started:** 2026-04-24T02:25:05Z
- **Finished:** 2026-04-24T02:25:05Z
- **Wall time:** 0.26s
- **Parts run:** 5
- **Corpus:** `~/SilkRoute/kicad_mcp/tests/datasets/phase_10b`

## Summary

| Status | Count |
|---|---:|
| `PASS` | 0 |
| `FAIL` | 0 |
| `NO_GROUNDTRUTH_PARTIAL` | 5 |
| `NO_GROUNDTRUTH` | 0 |
| `EXTRACT_FAILED` | 0 |

## Token usage

| Metric | Total |
|---|---:|
| Input tokens (fresh) | 10,000 |
| Output tokens | 2,500 |
| Cache read | 6,000 |
| Cache creation | 1,500 |

## Per-part results

| Slug | Tier | Status | Score | Geom | Pin | Input/Output | Time | Error |
|---|---|---|---:|---:|---:|---|---:|---|
| `2N3904_TO92` | through_hole | `NO_GROUNDTRUTH_PARTIAL` | — | — | — | 2,000/500 | 0.0s |  |
| `NE555_DIP8` | through_hole | `NO_GROUNDTRUTH_PARTIAL` | — | — | — | 2,000/500 | 0.0s |  |
| `SN7400_DIP14` | through_hole | `NO_GROUNDTRUTH_PARTIAL` | — | — | — | 2,000/500 | 0.0s |  |
| `LM358_SOIC8` | smt_jellybean | `NO_GROUNDTRUTH_PARTIAL` | — | — | — | 2,000/500 | 0.0s |  |
| `SN74LVC245_TSSOP20` | smt_jellybean | `NO_GROUNDTRUTH_PARTIAL` | — | — | — | 2,000/500 | 0.0s |  |

