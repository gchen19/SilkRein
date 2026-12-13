# SR-712 — the fill is the copper: measurement, and the half that can land now

**2026-08-01.** SR-712 asks for one change — read a zone's `filled_polygon`
instead of its user-drawn outline — and lists three open questions to settle
before coding (staleness, islands, scope). This is the measurement that settles
them, and the slice that follows from it.

## 1. What the corpus actually contains

Surveyed every `.kicad_pcb` in-tree (`scratchpad/survey_fills.py`): **26 boards
carry zones, 21 carry `filled_polygon`, 5 carry none.**

| board | zones | max islands | biggest single fill | fill ÷ outline area |
|---|---:|---:|---:|---:|
| `kit_n3` (router comparison) | 3 | **15** | **17 768 pts** | 0.73 |
| `solar_charger` | 19 | **12** | **12 695 pts** | 0.63–0.76 per plane |
| `tag_pcb_antenna` | 3 | 2 | 2 853 pts | 0.79 |
| `tag_int_antenna` | 2 | 4 | 1 822 pts | 0.85 |
| all 11 `phase_7c_openems` fixtures | 1–5 | 1 | 4 pts | **1.000** |

Three things follow, and two of them contradict the issue's own assumptions.

**Islands are the normal case, not an edge case.** solar_charger's In2.Cu plane
is 12 separate polygons; its F.Cu plane is 9. The current `_Zone` holds one
outline, so any fill-aware parse has to be multi-polygon **per layer** from the
start — `filled_polygon` carries its own `(layer …)`, and a multi-layer zone
fills each layer separately.

**The mesh problem is ~4× worse than SR-668 estimated**, and it is on the
integration testbed, not a synthetic. SR-668 sized the risk from the antenna
board's 2853-point fill; solar_charger's B.Cu plane is 12 695 points and the
board totals 35 981 across 43 fills.

**But no openEMS study fixture moves.** For all 11 `examples/phase_7c_openems`
boards the `filled_polygon` is **byte-identical to the outline** — verified by
exact coordinate comparison, not just equal area. The issue's "every openEMS
fixture moves; none of the current baselines survive" is wrong. The fixtures are
emitted by `make_*.py` with the fill written as the outline, so a fill-preferring
parse is provably a no-op on every one of them.

## 2. The scope question answers itself: the consumers split

The issue asks whether this lands as a parse-level switch or per-consumer. The
measurement makes the line obvious, and it is not the one the issue proposed:

* **Non-meshing consumers** — `analyze_reference_plane_continuity`, the PDN
  coverage numbers. These do point-in-polygon tests. A 12 695-vertex polygon
  costs CPU, nothing else. **This is where SR-712's headline value lives** ("an
  upper-bound coverage number is a gate that can pass without asserting") and it
  can land today.
* **The meshing consumer** — `openems/export.py`. The thirds-rule mesher forces
  ~3 lines per vertex per in-plane axis. 12 695 vertices is not a slower run, it
  is an impossible one. Decimation is a hard prerequisite, and decimation needs
  its own validation that it does not reintroduce the rasterization shorts the
  exact geometry was meant to fix.

So this lands as a parse-level *addition* (`_Zone.fills` alongside `_Zone.outline`,
nothing removed) with the non-meshing consumers opted in and the exporter
explicitly left on outlines. Splitting this way also means the openEMS study
baselines are untouched **by construction**, not merely by the fixture
coincidence above.

## 3. Staleness: measured, cheap, and it fires

A `filled_polygon` is only as good as the last refill and the format has no
dirty marker. The detector that works is what the filler guarantees and an edit
breaks: **a fill never contains foreign-net copper.**

| board | fills | tracks | pads | foreign copper inside a fill |
|---|---:|---:|---:|---:|
| solar_charger | 43 | 1181 | 401 | **0** |
| tag_pcb_antenna | 3 | 114 | 97 | **0** |
| tag_int_antenna | 6 | 132 | 89 | **0** |
| lmr33630 reference | 7 | 45 | 27 | **0** |
| bq25622 reference | 15 | 93 | 40 | **0** |
| solar_charger **+ one injected foreign segment** | 43 | 1182 | 401 | **2** ✓ |

Zero false positives on every filled board in-tree, and it fires on a single
injected track. Same-net copper is exempt — thermal-relief spokes sit inside the
fill by design. Ships as `detect_stale_fills`, wired to a loud warning.

## 4. What it found on solar_charger

The reason this is a correctness fix and not a fidelity nicety. Same ten
high-speed nets, same board, outline geometry vs fill geometry:

| net | outline | fill |
|---|---:|---:|
| `Net-(J4-SWCLK/TCK)` | 1.0000 | **0.0000** |
| `MCU_Touch…/SWCLK` | 1.0000 | 0.3684 |
| `MCU_Touch…/SWDIO` | 1.0000 | 0.3692 |
| `MCU_UART_RX` | 1.0000 | 0.5345 |
| `MCU_UART_TX` | 1.0000 | 0.6140 |
| `BQ25622_I2C_SCL` | 1.0000 | 0.7286 |
| `BQ25622_I2C_SDA` | 1.0000 | 0.7319 |
| `Net-(J4-SWDIO/TMS)` | 1.0000 | 0.8000 |
| `MCU_LPUART_TX` | 1.0000 | 0.8929 |
| `MCU_LPUART_RX` | 1.0000 | 0.9412 |

`all_continuous`: **True → False.**

Every one of them passed the shipped gate. `Net-(J4-SWCLK/TCK)` has **no
reference plane under it at all**: it runs on B.Cu, its only adjacent layer is
In2.Cu, the In2.Cu zone's *outline* spans all three of its segments — and no
In2.Cu fill polygon contains any of them. The plane is voided there.

Parse fidelity was checked before believing any of this: the parser recovers
43 islands / 35 981 vertices, exactly the raw-file survey counts.

## 5. Shipped

* `_Zone.fills: {layer: [polygon, …]}` — additive; `outline` untouched, so every
  existing consumer is byte-unchanged until it opts in.
* `zone_copper_polygons(zone, layer) -> (polys, source)` — the one accessor.
  Returns `([], "fill")` for a layer the filler left empty: an entirely voided
  plane layer is a real answer and must not fall back to reporting solid copper.
* `detect_stale_fills(pcb)`.
* `analyze_reference_plane_continuity` now returns `geometry_source`
  (`fill` / `outline` / `mixed`) and `stale_fill`, warns loudly on both the
  outline fallback and a stale fill, and scopes SR-664's keepout special-case to
  outline-sourced layers only (on a filled layer the filler already stopped at
  the rule area).

## 6. Not shipped, and why

* **The exporter still reads outlines** — see §2. `export.py`'s module docstring
  now says so explicitly rather than leaving a reader to assume `_Zone.fills`
  reached it.
* **Decimation** — the prerequisite for the above. Needs a vertex-tolerance
  study against the SR-583 acceptance criterion (the vendor reference antenna's
  S11 resonance must not move because of a simplification artifact).
* **The reconstructions SR-712 wants subsumed** (keepout carve, track-carve
  clearance ladder, via anti-pads, thermal reliefs) live in the exporter and go
  with it.

## 7. Carried forward

* **An upper bound is not a gate.** Ten nets at 1.0000 and one of them has no
  plane at all. When a check's own docstring says "coverage is an upper bound",
  that is a report of a defect, not a caveat.
* **Verify the parse before believing the finding.** Island counts and vertex
  totals were reconciled against the raw file first; a fill-aware parse that
  silently kept only the first island would have produced the same alarming
  coverage drop for an entirely wrong reason.
* **Check the fixtures before assuming a blast radius.** The issue expected all
  19 openEMS test files to move; the actual answer was a two-minute exact
  comparison showing zero of them do.
