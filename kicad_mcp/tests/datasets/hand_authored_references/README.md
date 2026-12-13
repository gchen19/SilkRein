# Hand-authored reference fixtures

Per-topology gold-standard schematics that capture the **real
problems** the cluster autoplacer is built to solve. Each fixture
ships:

- **`spec.json`** — the source-of-truth circuit (parts + nets +
  `_lib_symbols` when the fixture uses a non-stock chip).
- **`initial.kicad_sch`** + **`initial.kicad_pro`** + **`initial.png`** —
  what the current placer/emitter produces from the spec
  (committed; regenerated when the spec changes via
  `scripts/build_reference_fixture.py`). The `.kicad_pro` is a
  minimal `{}` stub so KiCad opens the schematic without
  prompting for a project.
- **`hand_wired.kicad_sch`** — the SAME spec, polished by hand in
  KiCad's GUI. Identical netlist; visually clean layout.
  Committed as the per-topology target the autoplacer should
  converge toward. The build script duplicates
  `initial.kicad_sch → hand_wired.kicad_sch` so you have a
  starting point; you edit `hand_wired.kicad_sch` in KiCad and
  save in place.
- **`README.md`** — what circuit the fixture represents, what
  problem class it exercises, what visual conventions the
  reference is asserting.

KiCad-generated user-local state files (`*.kicad_prl`,
`*.kicad_pro.lck`) are gitignored.

See the `project_hand_authored_references_plan` and
`project_cluster_autoplacer_20260520` memory entries for context.

## Current set

Seven fixtures, each chosen to expose a distinct class of
algorithm gap. Listed in rough complexity order.

### `bq25622_charger/` — primary case (multi-side asymmetric body)

Asymmetric body bbox + multi-side decoupling + multi-cluster + LED
sub-cluster. BQ25622 with caps on BOTH sides (VBUS/PMID right,
SYS/REGN left), I²C pull-ups, and an LED status branch in its own
cluster. Every problem the autoplacer attacks surfaces here —
phantom-keepout body-overlap, pin-side decoupler placement,
cluster-bbox-overlap pressure, cross-cluster label vs wire choice.

### `dual_ldo_power_tree/` — multi-cluster handoff

Two LDOs (5 V → 3.3 V → 1.8 V) with their input/output caps in
separate clusters. Tests the cluster-perimeter port idea: a net
that exits one cluster as a label and re-enters another cluster
as a label on the matching edge. Plus
`CLUSTER_BBOX_OVERLAP` pressure (two clusters sharing a sheet
without spilling into each other).

### `opamp_inverter/` — feedback wire vs label

Inverting op-amp with input + feedback resistors. Tests whether
the emitter correctly draws the feedback path as a SHORT WIRE
(output → inverting input) instead of label-routing. The
give-up-to-label fallback can incorrectly fire on the feedback
when the L-route briefly grazes U1's body.

### `mcu_quad_decoupling/` — Y-aware decoupler placement

32-pin chip with 4 Vcc pins at different Y positions, each with
its OWN 100 nF decoupler. Tests whether `snap_decouplers_to_consumers`
(K11) places each cap at ITS OWN consumer pin's Y. Current K11 is
Y-blind — uses `consumer.y` (body centre) and stacks all caps at
one Y.

### `crystal_load_caps/` — tight critical-placement

Crystal between an MCU's OSC pins + 22 pF load caps on each leg.
Tests whether the autoplacer can keep 3 components in a tight
cluster (critical placement) when the rest of the sheet wants to
spread.

### `signal_bus_crossing/` — bus visual at cluster boundary

4-bit data bus (D0/D1/D2/D3) crossing from MCU cluster to DAC
cluster with series termination. Tests Seam-D port-edge alignment:
the four bus labels should exit/enter the cluster boundaries at
adjacent y values so the bus reads as a parallel group.

### `four_sided_chip/` — rotation handling

Synthetic 16-pin QFN with 4 pins per side, with one Vcc + GND on
each cardinal side and one decoupler per side. Tests whether the
autoplacer rotates each decoupler to face its own side's Vcc pin
(cap on top of chip rotated 180°, cap on right rotated 90°, etc.).
The QFN symbol is generated synthetically and embedded in
`spec.json` — no host-library dependency.

## Workflow (per fixture)

```bash
# 1. Build initial.kicad_sch + initial.kicad_pro from spec.json.
#    Also seeds hand_wired.kicad_sch (a copy of initial) for you
#    to polish.
python scripts/build_reference_fixture.py bq25622_charger

# 2. Open hand_wired.kicad_sch in KiCad (the .kicad_pro stub lets
#    it open without prompting). It has its own .kicad_pro too —
#    create one or just copy initial.kicad_pro to
#    hand_wired.kicad_pro if needed.
kicad tests/datasets/hand_authored_references/bq25622_charger/hand_wired.kicad_pro

# 3. Polish in the GUI:
#    - Drag parts to the layout the README describes
#    - Draw wires where labels were emitted (or vice versa)
#    - Clean up label positions, power-symbol orientations
#    - Ctrl-S to save in place

# 4. (Future) test_hand_authored_corpus.py runs the autoplacer on
#    spec.json and asserts its lex tuple <= hand_wired.kicad_sch's
#    lex tuple. Side-by-side renders for eyeball.
```

## Roadmap

When these two prove the workflow, the
`project_hand_authored_references_plan` memory lists the additional
fixtures to add: `opamp_inverter`, `mcu_qfn32`, `usb_c_receptacle`.
Each should exercise a class of problem these two don't cover.

## Decrowd-branch gap fixtures (added 2026-06-08)

Eight fixtures seeded from the `sch-gd-decrowd` toy-corpus gap review
(`design/sch_gd_toy_corpus_gaps_2026-06-08.md`); measured against the
shipped A–E levers in `design/sch_gd_gap_corpus_measured_2026-06-08.md`.
They fill the **anti-Goodhart negative space** the corpus lacked — decoys,
second positives for the thin taste scopes, and a composition case — rather
than adding more single-problem isolators. `initial.kicad_sch` +
`hand_wired.kicad_sch` are first-pass seeds from the standard pipeline;
**hand-author the gold** per each fixture's README, then add to
`test_sch_gd_scorecard._FIXTURES` and baseline `_GD_FLOOR`.

P0 — decoys (measured: all three withhold correctly — author + ratchet):

- `bus_with_third_consumer/` — Scope **E** negative: a 4-bit bus with a
  third consumer (debug header) → E must NOT merge+mirror. ✅ E withholds.
- `indicator_not_anchored/` — Scope **B** negative: a power-rail
  series-R+LED indicator with no IC-pin anchor → B must NOT fan it. ✅ B withholds.
- `same_net_doubled_wire/` — Scope **A** positive control: same-net
  doubled wire + own-body graze must stay COSMETIC, not lethal. (Draw the
  deliberate artifacts into the gold — they're not in the seed.)

P1 — second positives for the thin taste scopes:

- `diff_pair_mirror/` — Scope **E**: a 2-net (vs 4-bit) coupled pair with
  separated clusters. Surfaced the E3 internal-label-drop gap + the D×E
  port-label specificity bug. (Now FIXED — E generalizes + mirrors cleanly; #5.)
- `i2c_bidir_ports/` — Scope **D**: bidir SDA/SCL + power-vs-signal port
  classes. ⚠ Construction fix needed: U1 is a passive `Conn_01x05`, so
  direction-from-electrical-type can't be derived — swap to a typed-pin symbol.
- `mosfet_gate_drive/` — Scope **B**: a transistor (non-LED) functional
  motif off one IC pin. Surfaced the B motif-generalization gap. (Q1 seeded as
  a 3-pin generic stand-in; swap to `Device:Q_NMOS_GSD` by hand. Blocked on the
  lane arbiter — see `design/sch_gd_lane_arbiter_handoff_2026-06-09.md`.)

P2 — composition + scale:

- `regulator_with_fb_and_indicator/` — multi-group IC: cap fan-out + an
  unowned FB-divider motif + PG indicator competing for the right edge (the
  lex-monotone gate under real load; no coupled pair, so **not** E). FB-divider
  HARD now cleared (#6 slice); full de-crowd needs the lane arbiter.
- `dual_ic_star_ground/` — centralized/star-ground return across two ICs
  (deferred `comb_centralized_gnd`; precursor to an AGND/PGND-split fixture). xfail.
