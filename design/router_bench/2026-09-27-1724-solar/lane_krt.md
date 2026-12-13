# Router bench record — 2026-10-12 (weekly)

**Commit:** `9eb0a2fb` (`feat/1724-routing-put-solar-charger-115-parts-4l`). **Scope:** `weekly` — 1 board(s), engines `krt_pin`, reps 1. **Rows:** `lane_krt.jsonl` (router_bench schema; regenerate the table with `.venv/bin/python scripts/router_bench.py report ../design/router_bench/lane_krt.jsonl`). **Produced by:** `scripts/router_bench_lane.py` on the nightly-heavy lane (SR-1530).

Graded by `kicad-cli pcb drc` in place after a zone refill, against the ORIGINAL `.kicad_pro`, baseline-subtracted (`router_bench.grade`). The pre-route boards come from `<scratch cache>` keyed on spec+recipe (`--reuse-pre`; this run REBUILT every board); each row's `pre_sha` names the board it graded.

## Boards

| board | cache key | pre_sha | build | route nets | baseline DRC errors |
|---|---|---|---|---|---|
| solar_charger | `95056f64e1b99703` | `cffa1e4a05541ef5` | built 0.0 s | - | 0 |

## Engines

- `krt_pin` = krt 0.22.1

## Results

`u` = top-level unconnected_items; `e` = ERROR violations **net of the pre-route baseline** (kinds listed); vias / track mm / route seconds. Worst rep shown first when reps > 1.

| board | baseline | krt_pin |
|---|---|---|
| solar_charger | 0e | **9u / 64e** (annular_widthx2,hole_clearancex49,hole_to_holex1,starved_thermalx12) · 320v 2492.79 mm · 348.8 s |

Engines: `krt_pin` = krt 0.22.1

## Ratchet (`pcb_bench.py --ratchet-bench`)

```
  solar_charger: no ledger row (candidate — bless with --merge-bench)
RESULT: ok
```
