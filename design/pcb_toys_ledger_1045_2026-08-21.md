# SR-1045 — PCB placement/routing toys + the committed ledger (lane 9 of SR-1009)

**Date:** 2026-08-21 · **Issue:** SR-1045 · **Epic:** SR-1009 · **Branch:**
`feat/1045-placement-routing-toy-suite-committed`

## Why this lane exists

Every placement lever in SR-1009 gates on Freerouting ×3 controlled-interleaved,
and the boards where levers *disagree* are the slow ones: tps59124 is ~51 min
per FR run (SR-1013 — its +27 % HPWL regression is still unverdicted because the
A/B is ≈5 h), bq25622 "does not route at any gap". The numbers that do exist
live in `design/*.md` prose tables and hard-coded `<= N` asserts; `evals/floors.json`
tracks one scenario and no placement/routing quantity; the nightly
`freerouting-bbox` lane is pass/fail against a hand-kept known-red list.

So: a corpus of **toys that reproduce the lane's frontier failure modes on boards
that build in < 1 s and route in ~15–25 s**, each with a known answer and a bad
arm, measured into **one machine-readable ledger** with a never-regress ratchet.

## What shipped

| piece | where |
|---|---|
| toy corpus (generators, known answers, bad arms, route-free + FR + KRT measurement, ratchet compare) | `kicad_mcp/kicad_mcp/authoring/pcb/toys.py` |
| checked-in fixtures (round-trip locked) | `kicad_mcp/tests/datasets/pcb_toys/<name>.json` |
| bench → ledger | `kicad_mcp/scripts/pcb_bench.py` (`--fr N --krt --write`, `--ratchet`, `--regen-fixtures`, `--merge`) |
| **the ledger** | `kicad_mcp/tests/goldens/pcb/pcb_ledger.json` |
| tier-A gate + tier-B `@freerouting` ratchet | `kicad_mcp/tests/test_pcb_toys.py` |

The toys go through the **same path the MCP `build_project` tool takes**
(`place_board=True` + the toy's inline recipe as `layout_recipes`), so they
measure what an agent gets — not a bare `place_board` call. (That distinction
mattered: on bare `place_board` the T1 decap landed 5 mm from its pin and the
bad arm scored *better*; on the recipe path it lands correctly.)

## The toys

| toy | tag | isolates | known answer | bad arm |
|---|---|---|---|---|
| `decap_ladder` | T1 | `decouple` proximity vs budget; a budget below the 0603 floor reports floor-limited, not a miss | every rule satisfied | C1 +6 mm → `violated` |
| `buck_hot_loop` | T2 | `loop_min` mounting inductance vs analytic `L_max` | loop ≤ budget (strict) | Cin −8 mm → 17.3 nH > 15 nH |
| `buck_fb_isolation` | T3 | FB↔SW `isolation` **and** FB routability — the Phase-19 tps61235 FB-crowd in miniature | isolation ≥ 1.5 mm, FR floor 0 | divider parked on the SW pad → 1.31 mm |
| `which_edge` | T4 | `[0, 0, 0, 0]` | 31.41 | — | ✅ | `ic_flipped` rejected | 1 (1, 1, 1) | 0 | `[]` |
| `chain_pack` | T6 | packing order vs wirelength on a 6-part chain of unequal sizes | parts monotone along the chain axis | R6 stretched +8 mm |
| `crossing_2l` | T7 | the one unavoidable crossing on 2 layers | exactly 2 vias, 0 unconnected | — (routing toy) |
| `boxed_pad` | T8 | `placement_bound` vs `congestion` classification (QFN-16 pin 2 hemmed at 0.25/0.25/0.55 mm) | KRT `placement_bound == ["BOXED"]`; FR floor 1 (that pin) | — (routing toy) |
| `rail_ladder_{1,2,4}` | T9 | T2 replicated per rail — the tps65263/adp5052 multi-rail class at toy scale | all loops within budget | — |

T5 is the existing `mcu_decoupling_congestion` fixture + library recipe; it is
not re-fixtured here.

## Results (the ledger at the first bless)

Route-free, default path, `rev` as recorded in the ledger. FR is
worst-of-3, FR-alone (no cooperative finish, no fanout), Freerouting 2.2.4 /
JDK 25.

| toy | tag | hard tiers | HPWL mm | rule verdict / placement_mean | known answer | bad arm(s) | FR floor (×3) | vias | KRT placement_bound |
|---|---|---|---|---|---|---|---|---|---|
| `decap_ladder` | T1 | `[0, 0, 0, 0]` | 10.70 | ok / 0.7798 | ✅ | `c1_far` rejected | 0 (0, 0, 0) | 0 | `[]` |
| `buck_hot_loop` | T2 | `[0, 0, 0, 0]` | 31.18 | ok / 0.9314 | ✅ | `cin_far` rejected | 0 (0, 0, 0) | 0 | `[]` |
| `buck_fb_isolation` | T3 | `[0, 0, 0, 0]` | 41.97 | ok / 0.9435 | ✅ | `fb_on_sw` rejected | 0 (0, 0, 0) | 0 | `[]` |
| `which_edge` | T4 | `[0, 0, 1, 0]` | 31.91 | — | ✅ | `ic_flipped` rejected | 4 (4, 4, 4) | 1 | `[]` |
| `chain_pack` | T6 | `[0, 0, 0, 0]` | 54.58 | — | ❌ (recorded) | `r6_stretched` rejected | 0 (0, 0, 0) | 0 | `[]` |
| `crossing_2l` | T7 | `[0, 0, 0, 0]` | 60.10 | — | ✅ | — | 0 (0, 0, 0) | 2 | `[]` |
| `boxed_pad` | T8 | `[0, 0, 0, 0]` | 39.45 | — | ✅ | — | 1 (1, 1, 1) | 0 | `['BOXED']` |
| `rail_ladder_1` | T9 | `[0, 0, 0, 0]` | 31.18 | ok / 0.9314 | ✅ | — | 0 (0, 0, 0) | 0 | `[]` |
| `rail_ladder_2` | T9 | `[0, 0, 0, 0]` | 61.51 | ok / 0.9314 | ✅ | — | 0 (0, 0, 0) | 0 | `[]` |
| `rail_ladder_4` | T9 | `[0, 0, 0, 0]` | 123.01 | ok / 0.9314 | ✅ | — | 0 (0, 0, 0) | 0 | `[]` |

Timings on this box: build 0.1–1.1 s per toy; FR 14–24 s per route. The whole
tier A+B run (10 toys, bad arms, ×3 FR, KRT) is ~10 min — versus ~51 min for one
tps59124 route.

## What the toys found on the way in (filed)

- **SR-1050 — decap snap pushes the cap off the outline** → **fixed, PR SR-1060.**
  T4: with `U1` packed at the top-left margin, `C1 decouples U1.1` landed at
  y = 0.0 (on the board edge) → `off_board_parts: 1`, and after routing 2×
  `copper_edge_clearance` + 2 unconnected. The fix took three layers, each
  exposed by the previous attempt: clamp the snap; give every movable part the
  outline as a legalizer keep-in region with the push going to the free
  partner; re-snap decouplers after a wedge escape. Gold corpus byte-identical.
  T4 went `lex=[0,0,1,0]` → `[0,0,0,0]`, FR floor 4 → 1; the ledger row was
  re-blessed in SR-1064 (the ratchet reported it as an improvement, not a
  regression — the discipline working as designed).
- **SR-1051 — re-scoped after measurement** → **fixed opt-in, PR SR-1061.** The
  edge-anchored headers were placed correctly (courtyard at 0.50 mm, pads at
  1.69 mm from the edge); the band copper was C1's pads (SR-1050) and
  **Freerouting's own tracks** — the exported DSN carries no board-setup
  `copper_edge_clearance`, so a fully-routed board fails DRC on 3 GND tracks
  laid inside the 0.5 mm band, deterministically. `autoroute(board_edge_clearance_mm=0.5)`
  now walls a keep-out ring synthesized from the DSN boundary; route-neutral on
  floor and via count across the toys; default-ON is a separate decision.
- **SR-1052 — `loop_min` reports `satisfied=True` at 115 % of its budget** →
  **fixed, PR SR-1058.** The verdict is hard at the budget; `margin` stays soft.
  T2's strict check becomes redundant once it merges (kept; harmless).
- **SR-1013 (comment) — the cascade packs a chain as a height-sorted column.** T6's
  known answer is recorded `False`; it is the per-`pack_order` ranking canary
  for SR-1013 slice 4 once PR SR-1040 lands.
- **Two measurement traps worth recording.** (a) `build_pcb` alone emits a board
  on KiCad default rules (0.2 mm clearance); the spec's `design_rules` only land
  via `build_project` — the fixed toys go through `build_project` for that
  reason. (b) KiCad writes `(via\n` not `(via ` — a `count("(via ")` via counter
  reads 0 on every routed board.
- **KRT and FR agree on T8** (placement_bound ⇔ the one unrouted pin) — a
  small positive datapoint for `diagnose_routability` as the loop's read
  signal, against the SR-308 finding that KRT is a poor *candidate-selection*
  arbiter.

## How to use it

```
cd kicad_mcp
.venv/bin/python scripts/pcb_bench.py                       # tier A table (seconds)
.venv/bin/python scripts/pcb_bench.py --ratchet             # compare vs the ledger, exit 1 on regression
FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java \
  .venv/bin/python scripts/pcb_bench.py --fr 3 --krt --write   # tier B, re-bless (~10 min)
.venv/bin/python -m pytest tests/test_pcb_toys.py -q        # tier A gate
.venv/bin/python -m pytest tests/test_pcb_toys.py -m freerouting -q   # tier B ratchet
```

A placement lever under test: `toys.build_toy(name, out, build_kw={"placer":
BoardPlacerConfig(...)})` — the same knobs `build_project` accepts — then
`route_free_metrics` / `route_toy`. Improvements show up as raise candidates in
`--ratchet`; the commit that re-runs `--write` is the bless.

## Follow-ups (not in this PR)

1. **Tier C rows** for tps59124 / bq25622 / adp5052 / tps65263 from
   `fr_residual_count.py`, appended with `--merge` — including the outstanding
   SR-1013 tps59124 A/B (≈5 h).
2. **Eval scenario** (`evals/scenarios/place_route_fb.json`, seeded with T3's
   spec, `require_routed: true` + a `grade_layout_considerations` rubric line)
   once SR-1010 ships that tool — gives `routing` / `refine_repair` / `datasheet`
   tool groups nonzero coverage.
3. **Nightly wiring** — already satisfied by the markers: the tier-A tests
   carry no marker so `nightly.yml`'s default lane collects them, and the
   `@freerouting` ratchet tests are collected by `nightly-heavy.yml`'s
   `freerouting-bbox` job (`-m "freerouting or bbox"`). `pcb_bench.py
   --ratchet` stays a local/PR convenience.
4. **SR-1012's ρ study** on T3/T9 before the frontier boards — the oracle here is
   the M5 floor + via count/track length, both already in the ledger rows.
