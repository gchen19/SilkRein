# SR-801 — large sch_gd fixtures, and what they measured

Lane A of `design/sch_gd_default_engine_kickoff_2026-08-02.md` (epic SR-710).
Anchored at `main@2c5ce49b`.

## Why

The corpus topped out at **34 parts** (`adp5052`), against a SR-708 size-gate
ceiling of **30**:

| parts | fixtures |
|---|---|
| 0–9 | 82 |
| 10–19 | 13 |
| 20–29 | 2 (`tps546c25`, `tps59124`) |
| 30–39 | 2 (`tps65263` 31, `adp5052` 34) |

Two things were therefore unfalsifiable:

- SR-708 slice 3's own stated gate — "validate a raised ceiling against **larger
  fixtures**" — had no larger fixtures to validate against.
- SR-710's criterion 3 could not be finalised: a sch_gd pass above 34 parts had
  never been observed in a gate.

## What was built

> **2026-12-22 (#571): the net counts and the "real board's connectivity" claim below
> were wrong.** The extractor did not read `(mirror …)` or join a label in the middle of
> a wire, so 18 of the board's nets were split in `solar_charger_full` (12 in
> `solar_charger_pd`, 4 in `solar_mcu_display`). The fixtures now have 90 / 47 / 63 nets,
> share 20 names, and the generator checks them against kicad-cli's netlist. The emit
> times below were measured on the old specs.

Three fixtures, generated from solar_charger by
`kicad_mcp/scripts/gen_solar_charger_fixtures.py`:

| fixture | parts | nets | donor |
|---|---|---|---|
| `solar_mcu_display` | 47 | 66 | `mcu_touch_display.kicad_sch` |
| `solar_charger_pd` | 68 | 66 | `charger_and_usb_pd.kicad_sch` |
| `solar_charger_full` | **115** | 114 | the two merged |

The merge is sound rather than synthetic, and the generator asserts both
properties instead of assuming them:

- the sheets are **ref-disjoint** (no rename pass needed, so net nodes stay put);
- the **18 net names they share are all genuine cross-sheet globals** — `GND`,
  `+3V0`, `+5V`, `+VSYS`, `VBUS`, and the BQ25622 / TPS25810 / TPS61235P control
  signals — so merging by name reproduces the real board's connectivity.
  66 + 66 − 18 = 114 nets, which is what came out.

`at_mm` / `rotation_deg` are dropped. sch_gd never reads them off the spec —
verified as a byte-identical A/B on `led_bank4` — and every pre-existing large
fixture omits them, so carrying them would imply a placement hint that is not
honoured.

## The measurement

Fixed-combo (`_run_once`) emit, both netlist tiers, 2026-08-02, on a loaded box
(load average 15–28 across the run, so absolute times run ~25–30 % above the
quiet-box numbers in the kickoff doc):

| fixture | parts | emit | kicad-cli netlist | in-process netlist |
|---|---|---|---|---|
| `solar_mcu_display` | 47 | 133.9 s | ✅ | ✅ |
| `solar_charger_pd` | 68 | 479.3 s | ✅ | ✅ |
| `solar_charger_full` | **115** | 1897.1 s | ✅ | ✅ |

**This is the first observation of sch_gd reproducing a spec's net partition at
whole-board (115-part) scale**, and it is the strongest evidence yet for SR-710
criterion 3. SR-796 measured the two sheets separately by hand; this keeps them
measured, and adds the merged board.

⚠ It remains an **unselected** result. The SR-708 size gate fires on all three
(47/68/115 vs ceiling 30), so sch_gd is passing with its lever selector switched
off — the same caveat SR-796 carried.

### The cost curve is steeper than N^2.4

The kickoff doc fits N^2.4 from points at and below 68 parts. Extending to 115
within a single run:

| span | exponent |
|---|---|
| 47 → 68 | 3.45 |
| 68 → 115 | 2.62 |
| 47 → 115 | **2.96** |

So **~N^3.0**, not N^2.4. The practical consequence is for Lane B: with the
selection multiplier at ×14 (measured @ 8 parts, and stated to rise with
lever-richness), a *selected* 115-part pass is **≥7 h**, not the ~5 h projected.
That makes the doc's recommendation — a wall-clock **budget** rather than a
raised ceiling — stronger, not weaker.

## How they are kept out of the routine tiers

At 133.9 s / 479.3 s / 1897.1 s, these cannot ride in any routine tier. Five
places enumerated the whole corpus with a blanket glob and would have picked
them up silently:

    kicad_mcp/authoring/sch_gd/verification/golden.py   list_fixtures()   (9 test modules)
    tests/test_netlist_equivalence.py
    tests/test_sch_gd_lane_arbiter.py
    tests/test_sch_gd_connector_ic_compact.py
    tests/test_connection_aware_orient.py

`golden.list_fixtures()` is now the single choke point, and the other four call
it. It takes `tier="routine"` (default, **excludes** large), `"large"`, or
`"all"`. The four test-local globs are gone.

The tier is **declared per fixture** (`"_tier": "large"` in `spec.json`), not
inferred from a part-count threshold. That is deliberate: cost tracks pins and
density, not part count — `mcu_quad_decoupling` is 8 parts / 4.3 s while
`led_bank4` is 9 parts / 0.3 s — so a count threshold would classify the wrong
things, and do it silently.

Verified: `list_fixtures()` returns **exactly** the 99 fixture names that exist
on `origin/main`, so no pre-existing test changed behaviour.

The only opt-in is `tests/test_netlist_equivalence_large.py`, entirely behind
`@pytest.mark.slow` for the emitting test. It is a separate file on purpose —
the nightly-heavy `slow-regression` job runs `--dist=loadfile`, which pins a file
to one xdist worker, so keeping these out of the 99-fixture file stops them
serialising behind that file's own auto-select sweep.

That file also carries three **cheap** (no-emit) tests that DO run in the routine
tier: the large tier is non-empty, the part counts are still 47/68/115, and no
net node references an absent part. Without the first of those, a rename or a
dropped `_tier` key would leave the slow tests passing on zero parametrisations.

## Not done here

- The **auto-select** (selected) tier at these sizes. That is SR-708 slice 3's
  budgeted mode; at ≥7 h for the 115-part fixture it needs the budget first.
- Emit goldens (`.canon.sch` / `.combo.json`). Deliberate: the golden harness
  enumerates via `list_fixtures()` and so does not ask for them, and a golden
  whose regeneration costs 30 minutes is a maintenance trap.
