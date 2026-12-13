# Filter-placement baseline — generic placer on the synthesized filter corpus (SR-94)

**Status: scoping exercise complete (2026-07-02).** This document records the
ratchet floor for SR-94's lever sessions (2 = passive rules, 3 = active rules).
No placement lever exists yet — that is the point: fixtures + metrics +
baseline first, levers after, judged only against these numbers across
≥3 `PYTHONHASHSEED`s (the placer track's core lesson).

Artifacts shipped with this doc:

- **Fixture corpus** — `kicad_mcp/kicad_mcp/authoring/filter_fixtures.py`
  (`FILTER_CORPUS`) + checked-in synthesis outputs under
  `kicad_mcp/tests/datasets/filter_corpus/*.json`. Generated from
  `synthesize_filter` (SR-96 / PR SR-131), never hand-authored. Boards regenerate
  through the **generic** path `build_project(circuit_spec, out,
  place_board=True)` — no recipes, no intent, no filter awareness.
- **Metrics contract** — `kicad_mcp/kicad_mcp/authoring/filter_metrics.py`
  (FM1–FM4; the module docstring is the normative definition. Changing a
  definition invalidates this table and must re-baseline).
- **Harness** — `kicad_mcp/scripts/filter_placement_baseline.py`
  (subprocess-per-seed builds; `--regen-fixtures`; `--render`).
- **Tests** — `kicad_mcp/tests/test_filter_placement_baseline.py`
  (fixture↔synthesis round-trip, ERC/DRC-clean builds, metric determinism,
  hand-geometry pins of each metric's arithmetic).

## Corpus (9 fixtures, one per topology × band)

| fixture | topology class | band | order | parts | notes |
|---|---|---|---|---|---|
| `rc_lp_1k` | rc | LP 1 kHz | 1 | 2 | trivial case |
| `rc_hp_1k` | rc | HP 1 kHz | 1 | 2 | |
| `lc_lp_1meg` | passive_lc | LP 1 MHz | 5 | 7 | shunt-first Butterworth ladder = **pi** network; RS1/RL1 terminations |
| `lc_hp_1meg` | passive_lc | HP 1 MHz | 5 | 7 | terminated |
| `lc_bp_10meg` | passive_lc | BP 10 MHz / 2 MHz | 3 | 6 | **unterminated** (see gaps) |
| `sk_lp_10k` | sallen_key | LP 10 kHz | 4 | 10 | two cascaded biquads, 2 op-amps |
| `sk_hp_10k` | sallen_key | HP 10 kHz | 2 | 5 | |
| `mfb_lp_10k` | mfb | LP 10 kHz | 2 | 6 | |
| `mfb_bp_10k` | mfb | BP 10 kHz / 2 kHz | 2 | 12 | two Geffe stages, 2 op-amps |

All 9 synthesize `meets_spec=True` and build with **0 ERC errors / 0 DRC
violations** (`isolated_pin_label` warnings on external interface pins are
the expected exception; unrouted ratsnest items are not violations).

## Metric definitions (condensed — `filter_metrics.py` docstring is normative)

All from **placed, unrouted geometry**: pad world coords from the emitted
`.kicad_pcb` (M7's `_parse_pads` path) + net membership from the spec. mm,
pad-center Euclidean.

- **FM1 reactive loop** (lower better): per L↔C / C↔C pair sharing a
  non-GND/rail net, `loop = shared-node leg + far-pad leg` — M7's two-leg
  sum shape. L↔L pairs excluded (not a section; the loop closes through a C).
- **FM2 in→out monotonicity** (−1…1, higher better): Kendall tau between a
  part's BFS depth from the input port (signal nets only) and its projection
  on the in-centroid → out-centroid axis.
- **FM3 io isolation**: `io_min_mm` = min input-net-pad ↔ output-net-pad
  distance; `io_gnd_separation_mm` = min distance between input-side and
  output-side parts' GND pads (`None` if a side has no GND pad);
  `shared_return` = one part's GND pad serves both sides.
- **FM4 summing-node budget** (lower better): per op-amp-input net
  (`spice.pins` roles `in+`/`in-`, GND/rails excluded), MST length over the
  net's pads — the lower bound on etch at the high-impedance node.

## Baseline table (generic placer, per fixture × PYTHONHASHSEED)

Command: `.venv/bin/python scripts/filter_placement_baseline.py` (kicad-cli
10.0.0, branch `feat/filter-placement-baseline`, corpus as checked in).

```
fixture       seed  FM1 loop mean/max (mm)  FM2 mono   FM3 io_min/gnd_sep (mm)  shared  FM4 sum (mm)
------------------------------------------------------------------------------------------------------------
rc_lp_1k         0         - /       -      1.000      1.65 /       -    False         -
rc_lp_1k         1         - /       -      1.000      1.65 /       -    False         -
rc_lp_1k         2         - /       -      1.000      1.65 /       -    False         -
rc_hp_1k         0         - /       -      1.000      1.65 /       -    False         -
rc_hp_1k         1         - /       -      1.000      1.65 /       -    False         -
rc_hp_1k         2         - /       -      1.000      1.65 /       -    False         -
lc_lp_1meg       0     15.83 /   19.11     -0.111      3.50 /    3.50    False         -
lc_lp_1meg       1     15.83 /   19.11     -0.111      3.50 /    3.50    False         -
lc_lp_1meg       2     15.83 /   19.11     -0.111      3.50 /    3.50    False         -
lc_hp_1meg       0     15.77 /   23.00      0.111      3.87 /    8.00    False         -
lc_hp_1meg       1     15.77 /   23.00      0.111      3.87 /    8.00    False         -
lc_hp_1meg       2     15.77 /   23.00      0.111      3.87 /    8.00    False         -
lc_bp_10meg      0     17.25 /   23.00      0.636      3.50 /    3.50    False         -
lc_bp_10meg      1     17.25 /   23.00      0.636      3.50 /    3.50    False         -
lc_bp_10meg      2     17.25 /   23.00      0.636      3.50 /    3.50    False         -
sk_lp_10k        0         - /       -      0.282      7.51 /       -    False     75.48
sk_lp_10k        1         - /       -      0.282      7.51 /       -    False     75.48
sk_lp_10k        2         - /       -      0.282      7.51 /       -    False     75.48
sk_hp_10k        0     10.00 /   10.00      0.250      3.87 /       -    False     23.03
sk_hp_10k        1     10.00 /   10.00      0.250      3.87 /       -    False     23.03
sk_hp_10k        2     10.00 /   10.00      0.250      3.87 /       -    False     23.03
mfb_lp_10k       0         - /       -      0.818      6.65 /       -    False     15.60
mfb_lp_10k       1         - /       -      0.818      6.65 /       -    False     15.60
mfb_lp_10k       2         - /       -      0.818      6.65 /       -    False     15.60
mfb_bp_10k       0     16.40 /   22.80      0.036      7.51 /       -    False     40.25
mfb_bp_10k       1     16.40 /   22.80      0.036      7.51 /       -    False     40.25
mfb_bp_10k       2     16.40 /   22.80      0.036      7.51 /       -    False     40.25
```

**Seed finding:** the generic cascade placer is **hash-seed-stable on this
corpus** — all three seeds byte-identical metrics on every fixture (each
seed ran in a fresh interpreter with `PYTHONHASHSEED` set). So the floor is
one number per fixture; keep the ≥3-seed protocol anyway — a lever that adds
hash-order-dependent iteration (set/dict walks) re-introduces variance and
the harness must catch it, and larger/denser boards are known seed-sensitive
(tps59124 precedent).

`-` cells are structural, not missing data: RC has no reactive pair (FM1
n=0); SK-LP / MFB-LP have no C↔C shared node (their section loop closes
through resistors — active-loop tightness is FM4's job); actives/unterminated
fixtures whose input-side parts carry no GND pad report `gnd_sep = None`.

## What the generic placer visibly does wrong (renders, seed 0)

Renders (gitignored; regenerate with
`scripts/filter_placement_baseline.py --render`):
`kicad_mcp/renders/schematic/2026-07-02/filter-baseline/*.png`,
`kicad_mcp/renders/pcb/2026-07-02/filter-baseline/*.png`.

- **passive_lc (`lc_lp_1meg`)** — parts are packed **by size class, not by
  signal order**: both 13 µH inductors in a column at the top, caps below,
  RS1 at the bottom, RL1 mid-right. The chain SRC→C1→L1→C2→L2→C3→RL1
  zigzags the full board (FM2 = −0.111 — mildly *anti*-monotone). The two
  ladder inductors sit immediately adjacent and parallel — the classic
  mutual-coupling geometry that lets signal bypass the filter; nothing in
  the generic placer resists it. Section loops average ~16 mm on a board
  whose parts would fit 3–5 mm loops.
- **sallen_key (`sk_lp_10k`)** — type-sorted rows (op-amps, then caps, then
  resistors). Stage-1 and stage-2 components are interleaved in the rows, so
  each biquad's R/C are far from its op-amp; the high-impedance nodes sprawl
  → FM4 = 75.5 mm across 4 nets (~19 mm of minimum etch per op-amp input
  node). This is the "feedback tight to the op-amp" rule's floor.
- **mfb (`mfb_lp_10k`)** — same type-rows; short chain keeps FM2 decent
  (0.818) but the summing node V1 still spans U1→C2→R2 across rows
  (FM4 = 15.6 mm for one stage). `mfb_bp_10k` with two stages scrambles to
  FM2 = 0.036.
- **rc (`rc_lp_1k`)** — 2 parts, nothing to get wrong; serves as the
  trivial/vacuous anchor (FM2 = 1.0).
- **Schematics** — ERC-clean and legible; connections are label-based (no
  long wires). Known cosmetics: the sheet placement audit warns of one
  body-overlap pair on `lc_lp_1meg` (C2/L1) and `lc_bp_10meg`; the op-amp
  renders as the `Conn_01x08` stand-in body labeled "OPAMP". Not placement-
  track blockers.

## Gaps found (precise)

1. **Terminated passive BP trips a legacy schematic-emitter visual short.**
   With `include_terminations=True`, the order-3 BP ladder's schematic
   drawing connects the series-LC branch's internal node label `M2_1` and
   `OUT` into one wire group → ERC `multiple_net_names` +
   `label_multiple_wires` warnings ("M2_1 will be used in the netlist").
   The *spec* netlist and the emitted **PCB are correct** (DRC + parity
   clean) — the defect is in the drawn schematic wiring. Reproduced across
   center/bandwidth (10 MHz/2 MHz, 1 MHz/200 kHz, 10 MHz/4 MHz) and orders
   2–3; order 2 still shows `multiple_net_names`. Unterminated builds are
   clean, so `lc_bp_10meg` is checked in unterminated. Fixing the emitter
   label placement for series-branch internal nodes is sch-writer territory
   (legacy engine), out of scope here.
2. **No T-ladder fixture.** `filter_synthesis` denormalizes shunt-first
   only, so pi networks are covered (odd-order LP) but a series-first (T)
   ladder is not emittable. SR-94 recognizers should define "ladder" as
   shunt-first until the synthesizer grows a `series_first` option.
3. **Active topologies are NOT blocked** — they build ERC/DRC-clean — but
   the op-amp is the synthesizer's generic stand-in
   (`Connector_Generic:Conn_01x08` + SOIC-8 + a `spice.pins` role map).
   Consequences: ERC has no pin-direction semantics on U refs (it checks a
   connector), and FM4's op-amp-input detection keys off `spice.pins`, not
   a real symbol. Fine for placement baselining; session 4 (AC re-sim)
   should keep using the same stand-in since the SPICE deck already
   references `kicad_builtin_opamp`.
4. **ngspice is absent on this box** (session-4 prerequisite, same as SR-97) —
   unchanged by this exercise.

## Ratchet protocol for sessions 2–3

- Build through `filter_fixtures.build_fixture_board` (generic path) vs the
  lever path; compare FM1–FM4 per fixture across seeds 0,1,2 via
  `scripts/filter_placement_baseline.py`.
- A passive lever (session 2) must improve FM1 mean and FM2 on the ladder
  fixtures and must not regress FM3 (`io_min_mm`, `io_gnd_separation_mm`)
  anywhere; an active lever (session 3) ratchets FM4 on sk/mfb without
  regressing FM1–FM3.
- Judge by these metrics + `diagnose_routability`/FR where routing is in
  question — **never eyeball+DRC alone** (placer-track lesson; levers have
  looked great while breaking routing).
