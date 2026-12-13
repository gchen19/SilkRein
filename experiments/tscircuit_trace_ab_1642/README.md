# SR-1642 — tscircuit schematic-trace-solver A/B harness

Findings: `design/tscircuit_trace_solver_ab_2026-09-15.md`. Raw per-fixture rows: `results/`.

Measurement only — nothing here is imported by `kicad_mcp`.

## Setup

```bash
git clone https://github.com/tscircuit/schematic-trace-solver.git sts   # measured @ 77c271b
(cd sts && npm install && cp ../run.ts .)                                # runs under `npx tsx`
export TS1642_STS=$PWD/sts
export TS1642_CTL=/path/to/control/sheets   # <fixture>.kicad_sch, emitted at recorded combos
export TS1642_OUT=/path/to/scratch          # jsonl + runs/<arm>/<fixture>/{ctl,ts}.kicad_sch
```

Control sheets: the 101 corpus fixtures emitted at their recorded lever combos (the SR-1636 census
used `origin/main` @ `7bb620d6`).

## Run (from `kicad_mcp/`, so the worktree's package is imported)

```bash
export PYTHONPATH=$PWD
.venv/bin/python ../experiments/tscircuit_trace_ab_1642/ab_run.py $TS1642_OUT/cap1.jsonl 1      # 12.7 mm cap
.venv/bin/python ../experiments/tscircuit_trace_ab_1642/ab_run.py $TS1642_OUT/cap2.jsonl 2      # 25.4 mm
.venv/bin/python ../experiments/tscircuit_trace_ab_1642/ab_run.py $TS1642_OUT/capinf.jsonl 1000 # no cap
python3 ../experiments/tscircuit_trace_ab_1642/agg.py                      # corpus + strip/real split
.venv/bin/python ../experiments/tscircuit_trace_ab_1642/classify.py cap1   # attribute parity failures
.venv/bin/python ../experiments/tscircuit_trace_ab_1642/long_wire_share.py 12.7
```

The CAP argument is tscircuit units; 1 unit = 12.7 mm (its pin pitch is 0.2 units).

## Adapter notes (each was a measured parity bug before it was fixed)

- A power symbol pin only connects at a wire END in KiCad: wires are split at every anchor.
- A net the control drew with a power glyph is a global name (hidden power pins join on it): it
  stays a glyph whatever side the solver chose.
- tscircuit parks a port-only label ~0.76 mm off its pin; its renderer treats the gap as
  connected, KiCad needs the stub drawn.
- The solver sometimes reports its internal `connectivity_netN` id: traces/labels are re-keyed by
  their pins' net.
- A multi-unit part's supply unit has no body graphics: its pins get a synthetic chip box.
