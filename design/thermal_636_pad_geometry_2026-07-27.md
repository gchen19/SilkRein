# SR-636 — where the heat actually enters, and two shipped bugs

**Date:** 2026-07-27
**Issue:** SR-636 (follow-on to SR-592 / SR-617; PRs SR-616, SR-618 merged)
**Branch:** `fix/636-exposed-pad-geometry`

## The premise that was wrong

SR-592's board model needs one number from the package: the area over which heat
crosses into the copper. `analyze_thermal` took the **largest pad**, on the
reasoning that "an exposed pad dwarfs the signal pins". True when there *is* an
exposed pad. Measured against the footprints tracked in this repo, half the
parts don't have one:

| part | footprint | largest pad | classified | source area |
| --- | --- | --- | --- | --- |
| TPS25810 | RVC0020A | 4.16 mm² (pad 21) | exposed pad | 4.16 mm² |
| TPS61235P | RWL0009A | 1.34 mm² (a bar) | exposed pad | 1.48 mm² |
| BQ25622 | WQFN-HR18 | 0.20 mm² | **lead frame** | **3.30 mm²** |
| MAX38641 | 21-0164B (µDFN-6) | 0.25 mm² | **lead frame** | **1.49 mm²** |

For a package with no exposed pad the heat leaves through the whole lead frame —
every pad in parallel. Modelling BQ25622's 0.20 mm² pad as the sole source
understates the heat-entry area by **16×** and hands it a correspondingly
pessimistic θJA.

## Bug 1 — the source-area heuristic (shipped in SR-616)

`analysis/thermal_geometry.py` now classifies the source from actual pad
geometry, shared by the footprint reader and by `analyze_thermal` (which sees
pads from a laid-out `.kicad_pcb`, and must agree with the pre-layout estimate
for the same part):

* a pad ≥ `EP_AREA_RATIO` (3×) the **median lead** area **and** ≥ 0.8 mm² is an
  exposed pad;
* otherwise the source is **every pad summed**.

Shape is deliberately not part of the test. RWL0009A's thermal pad is a
3.04 × 0.44 mm *bar*, not a centre square, but at 9.9× the median lead it is
unambiguously the die-attach path. Package-name sniffing is avoided for the
same reason — "QFN" in a name says nothing about whether *this* variant has a
centre pad, and WQFN-HR18 doesn't. Nothing measured lands near the 3×
threshold (34.7×, 9.9× on one side; ~1× on the other), so its exact value is
not load-bearing.

Duplicate pad numbers are summed rather than counted as separate leads — KiCad
routinely splits one logical pad into several rectangles, and RWL0009A declares
pad "2" twice.

Effect on solar_charger:

```
        before (largest pad)        after (SR-636)
U1      0.44 mm2  theta_JA 59.7     21.24 mm2 (48 pads)  theta_JA 37.9
U2      0.70 mm2  theta_JA 57.0      2.29 mm2 ( 9 pads)  theta_JA 50.1
U3      0.20 mm2  theta_JA 64.3      2.71 mm2 (18 pads)  theta_JA 49.2
```

## Bug 2 — numpy leaking into MCP results (shipped in SR-616)

`scipy.sparse.linalg.spsolve` returns `np.float64`, and `round()` of a numpy
scalar is still numpy. Those values travelled out through
`analyze_thermal_tool` / `rank_thermal_via_arrays_tool` results, which are
serialised as JSON. Coerced at the source in `solve_radial_network`; pinned by
a `json.dumps` test over all three tool results.

## What real geometry did to the JEDEC cross-check

| part | published θJA | guessed pad | real footprint | Δ |
| --- | --- | --- | --- | --- |
| TPS61235P | 28.7 | 26.62 (−7.2 %) | **28.92 (+0.8 %)** | much better |
| TPS25810 | 39.3 | 28.54 (−27.4 %) | 28.68 (−27.0 %) | unchanged |
| BQ25622 | 60.1 | 65.35 (+8.7 %) | 67.17 (+11.8 %) | slightly worse |

Exactly the mixed outcome SR-636 predicted up front. TPS61235P's guess was 2.3×
too large and fixing it nearly closed the gap. TPS25810's guess was already
close, so nothing moved — its −27 % is *not* pad geometry. BQ25622 got worse
because the guess had been compensating for something else; the number is now
honest rather than accidentally right.

## The via count is now the dominant unknown

With geometry pinned, sweeping the test board's via array shows how much it
still controls the answer:

```
part          pub        0        4        9       16       25       36
tps61235p    28.7     46.2     31.8     28.9     27.6     26.9     26.5
tps25810     39.3     41.2     31.2     28.7     27.5     26.8     26.4
bq25622      60.1     80.6     69.7     67.2     65.9     65.2     64.9
```

The implied count differs per part (≈9, ≈0, >36) — which is expected, because
each vendor measures on that package's recommended land pattern, and none of
them publish it. So `jedec_cross_check` now returns a **`via_sensitivity`
envelope** with `implied_n_vias` instead of defending a single number.
Published θJA is bracketed for TPS61235P and TPS25810; **BQ25622 is not** —
reconciling it needs more than 36 vias, which points at a genuine model gap for
no-exposed-pad packages rather than a bad assumption.

That last row is the most useful thing here: a lead-frame source is modelled as
one equal-area disc, which ignores that the leads are distributed around the
package perimeter. Distributed sources spread better than a concentrated one of
equal area, so the model should be optimistic there — and it is pessimistic
instead. Worth a look before trusting no-EP parts closely.

## Also done: merge-collision cleanup

SR-604 refactored `server.py` into `kicad_mcp/tools/<domain>.py` with `server.py`
reduced to a re-export shim. SR-616/SR-618 landed concurrently and appended their
three tool bodies **into the shim**. Moved to `tools/analysis.py` and added to
the re-export list, so `server.py` again contains zero `@mcp.tool()` bodies.

## Still open

1. **Distributed lead-frame source** — see the BQ25622 row above.
2. **Test-board via count** is unpublished; the envelope is the honest
   workaround, not a fix.
3. `rank_via_arrays` still takes one copper coverage for all layers.
