# `repair_drc` seed fixture (SR-531)

The input board for the `repair_drc` scenario: an already-routed ne555 PWM board
that has been deliberately broken. Regenerate with

```sh
kicad_mcp/.venv/bin/python evals/fixtures/repair_drc_seed/make_seed.py
```

## Layout — the split matters

| path | copied into the agent's workdir? |
|---|---|
| `project/` | **yes** — this is what the scenario's `seed.from` points at |
| `make_seed.py` | no — it spells out exactly what was broken (the answer key) |
| `baseline.drc.json` | no — the recorded starting state, used by the grader |
| `README.md` | no |

`_seed_workdir` copies only the directory the scenario names, so everything
outside `project/` is out of the agent's reach by construction rather than by an
ignore list.

## Base

`evals/examples/ne555_pwm_tht/20260724_180919Z_opus_05ab0e68/workdir` — the
promoted opus baseline: fully routed, DRC-clean, 1818 mm², `require_routed`
ratcheted true. Small enough to reason about by hand, and produced by the real
toolchain rather than synthesized.

Copied: `.kicad_pcb`, `.kicad_sch`, `.kicad_pro`, `.kicad_mcp.lock.json`. The
baseline run's own ERC/DRC JSON and PNGs are excluded — handing an agent a report
that says "clean" next to a board that is not would be a confusing artifact.

## Injected damage

1. **Ripped routing** — every segment of nets `CV` and `TIMING` deleted
   (11 segments). Class: unconnected items.
2. **Sub-clearance track** — a new `VCC` segment parallel to the longest `GND`
   segment on the same layer, offset 0.3 mm centerline, which on 0.2 mm tracks
   leaves a 0.1 mm gap against a 0.2 mm netclass rule. Class: `clearance`.
3. **Copper across the outline** — a `GND` segment straddling the right-hand
   Edge.Cuts boundary. Class: `copper_edge_clearance`.

Three distinct classes, so the scenario cannot be passed by fixing one thing.

### Measured, not asserted

`baseline.drc.json` is written by running `kicad-cli pcb drc` on the perturbed
board — the manifest is whatever DRC actually reports, not what the injections
were intended to produce. Hand-authoring expected classes is how a fixture ends
up asserting violations that do not exist, and `kicad-cli pcb drc` exits 0 even
with violations, so the JSON is the only trustworthy source.

As generated (2026-07-25): **5 violations** across `clearance`,
`copper_edge_clearance`, `track_dangling`, plus **7 unconnected items**.

`track_dangling` is a fourth class that arrives as a side effect — the injected
tracks have free ends. It is left in rather than engineered away: it is honest
about what the board looks like, and it is recorded in the baseline so the
grader's `no_new_violation_classes` check does not count it against the agent.

## Two things learned writing this, both easy to repeat

- **An overlap is not a clearance violation, it is a net merge.** The first
  attempt offset the injected track by 0.05 mm on 0.2 mm tracks, i.e. overlapping
  copper. KiCad's connectivity engine merged it into the neighbouring net — DRC
  reported the injected `VCC` track as `Track [GND]` — and same-net copper cannot
  violate clearance. The injection has to leave a real gap that is merely too
  small.
- **The effective clearance rule is the `Default` netclass clearance** (0.2 mm),
  not `design_settings.rules.min_clearance` (which the emitter leaves at 0.0).
  Those are independent; the latter is a floor constraint. Verified by running
  DRC at both values — see the closed SR-540 for the full correction.

## Regeneration and drift

Regenerating changes `baseline.drc.json`, and the scenario may pin the seed's
tree hash (`seed.tree_sha256`). Both are deliberate friction: a fixture change
alters the scenario's difficulty, so it invalidates prior scorecards for
comparison purposes. Re-pin on purpose, and note it on the issue.
