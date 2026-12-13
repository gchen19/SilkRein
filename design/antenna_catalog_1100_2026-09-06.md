# Chip / ceramic antenna catalog — SR-1100 (lane A1 of SR-584)

**Date:** 2026-09-06 · **Branch:** `feat/1100-rf-chip-ceramic-antenna-catalog-part`
**Files:** `kicad_mcp/kicad_mcp/footprints/antenna_catalog.py`,
`kicad_mcp/kicad_mcp/footprints/data/chip_antennas.json`,
`tools/parts.py::find_antennas`, `tests/test_antenna_catalog*.py`.

## What it is for

SR-584's premise: a ceramic chip antenna is the one part where *selection and
RF design are the same decision*. The host PCB's ground plane is half the
radiator, the datasheet's layout section is the real specification, and every
gain figure is quoted on the vendor's own evaluation board. None of that fits
`footprints/triage.py`'s parametric shape, and before this lane the repo had no
way to even *say* "this part is a chip antenna" — `grep -ri "chip antenna"`
over `kicad_mcp/` returned zero hits (issue body, re-verified 2026-09-04).

A1 is the identification layer only: a curated, offline, datasheet-sourced
seed catalog plus a query. It does **not** assess an antenna on a board (lane
B, blocked on SR-593), does not rank against a board outline (A3), and does not
draw or enforce a keepout (lane C — `analysis/antenna_rules.py` and
`authoring/antenna_keepout.py` already own that mechanism).

## Why not the `wireless_modules.json` shape

SR-584 proposed reusing it. Its entry schema is `id, vendor, silicon, kind,
protocols, band, dev_kits, ecosystems, modules, notes` with one *file-level*
`provenance` string — nothing a keepout rule can match, no per-entry citation.
The hazard here is specific: a plausible, fabricated clearance rectangle would
pass `antenna_keepout_matches_footprint` and ship (`webfetch_fabricates_
datasheet_pinouts` is a known failure mode). So the schema is an **extension**
of the same discipline, not a reuse: per-entry `source` / `verified` /
`verified_on` / `datasheet.url`, `null` for anything unsourced, and a
`supplier_ids_note` required whenever an LCSC/Mouser id is present. Same rules
as `analysis/data/antenna_reference_substrates.json` (SR-745).

## Schema (one entry)

| field | status | meaning |
|---|---|---|
| `id`, `mpn`, `aliases`, `manufacturer`, `series`, `antenna_type` | **required** (`aliases`/`series` optional) | identification; `antenna_type ∈ {chip, fpc}`; aliases carry legacy / superseded part numbers so `mpn="AH316M245001-T"` finds the Taiyo Yuden successor |
| `bands[]` `{name, f_low_mhz, f_high_mhz, center_mhz, peak_gain_dbi, average_gain_dbi, efficiency_pct, return_loss_db_min, vswr, note}` | **required** range; rest advisory | per-band because dual-band parts quote per-band numbers; `return_loss_db_min` is a positive magnitude |
| `package_mm {length, width, height}` | **authoritative** | vendor body dimensions |
| `ground_clearance_mm {length_mm, width_mm, all_layers, note}` or `null` + `ground_clearance_note` | **authoritative when present** | the vendor's copper-free rectangle; `length_mm` runs parallel to the body's long axis, `width_mm` perpendicular; `all_layers` is `null` unless the document states the layer scope |
| `evb {part, board_mm, note}` | advisory | the ground plane every gain/efficiency number was measured on — "a gain number without its plane is meaningless" (SR-584) |
| `matching {required, topology, evb_values, note}` | `required` authoritative; values advisory | every vendor here says the EVB values will not transfer |
| `feed`, `mounting`, `impedance_ohm`, `max_power_w`, `operating_temp_c` | authoritative | pinout, recommended location (`corner` / `end` / `edge_middle` / `chassis`) |
| `datasheet {url, title, doc_id, revision, date}` | **required** | the URL that was actually fetched |
| `supplier_ids {lcsc, mouser, digikey}` + `supplier_ids_note` | advisory | never invented; the note says where the id came from |
| `source`, `verified`, `verified_on`, `lifecycle`, `notes` | **required** provenance | `source` names the document, revision, and *how it was read* (pdftotext / raster page) |

`validate_entry` enforces shape and sign (positive frequencies and dimensions,
`f_high ≥ f_low`, http(s) URL, provenance present, `verified ⇒ verified_on`,
C-number format for LCSC, a chip antenna with no clearance must say why). It
is deliberately silent about plausibility: a 7.29 dBi chip antenna on a
90 × 50 mm plane is a real datasheet number and the note is where to argue.

## Seed (15 entries, all `verified: true` on 2026-09-06)

Fetched via `curl` + `pdftotext -layout`; clearance rectangles that only exist
as drawings were read off `pdftoppm` rasters of the layout page and the page is
named in `source`.

| id | band(s) | clearance (L × W mm) | notable |
|---|---|---|---|
| johanson-2450at18a0100001e / …18b… | 2.4 GHz | 6.5 × 4.0 | current Rev 4.0/5.0 docs; the 2017/2018 revisions quote 0.5 dBi where the current ones quote 1.5 dBi — Johanson re-characterised |
| johanson-2450at42b100 | 2.4 GHz | 8.0 × 3.8 | "ground clearance minimised"; 0.8 mm strip is the stated minimum |
| johanson-2450at43b100e-aec | 2.4 GHz | 10.0 × 4.87 | NC pins must be soldered |
| johanson-0900at43a0070 | 858–928 | 30 × 10 (EVB column) | needs a 22.5 mm PCB trace element; 13 × 12 alt layout at −10 % |
| johanson-0868at43a0020001e / 0915… | 868 / 915 | 20 × 9.5; corner 11 × 10 "free of metal below and above" | |
| johanson-1575at43a0040001e | GNSS L1 | 9.0 × 7.2 (both marked *Min.*) | three passbands 1561/1575/1602, not a range |
| abracon-acag0301-2450-t | 2.4 GHz | **null** | EVB drawing dimensions the parts, not the rectangle — recorded as unknown, not summed |
| abracon-acag0801-2450-t | 2372–2529 (−10 dB pts) | 10 × 7 | 7.29 dBi on a 90 × 50 EVB; matching mandatory (2857 → 2450 MHz) |
| taiyo-yuden-tsa5na2k2g45ns001t | 2.4 GHz | 6 × 5, all layers | successor of AH316M245001-T; values grepped from the TYCOMPAS HTML + design guide PDF; the Octopart "AH316M245001-T" PDF was a different part |
| yageo-ant3216ll00r2400a | 2.4 GHz | 10 × 18 (EVB column) | matching values not printed |
| pulse-w3006 | 2.4 + 5 GHz | 11.6 × 6.0 | 2007 *preliminary* doc from the Octopart mirror (vendor host failed TLS) |
| antenova-sr4c033 | 791–862 / 824–960 | 20 × 11, all layers | ground-plane-dependent corner part; band-select pin |
| molex-146153-0050 | 2.4 + 5 GHz | **null** (FPC, ground-plane independent) | product literature sheet, not the drawing |

Not seeded: Molex 47948 / 146187 (`pdm_docs` host timed out on every attempt),
Taiyo Yuden AF816M157502 (fetched, but *Phaseout*), Murata / TDK / Würth /
Ignion (not attempted this session). LCSC ids are present for four parts and
each carries a `supplier_ids_note` saying they came from LCSC product URLs in
search results, not a fetched LCSC page; Mouser / DigiKey ids are all `null`.

## Query + tool

`find_antennas(band=, frequency_mhz=, antenna_type=, manufacturer=, mpn=,
max_length_mm=, max_clearance_area_mm2=, verified_only=, limit=)` — AND
semantics. `band` accepts frequency tokens (`"2.4GHz"`, `"915"`), service
aliases (`"ble"`, `"gnss"`, `"lora"`) which resolve to a frequency and test
containment, `"sub-ghz"`, or a band-name substring. `max_clearance_area_mm2`
**excludes** entries with unknown clearance — the catalog cannot claim they fit.
Ranking: verified → smallest known keepout → id. The MCP tool `find_antennas`
(`tools/parts.py`) forwards every parameter; it is re-exported from
`server.py` and classified in `evals/tool_groups.json` ("sourcing"), which the
`partition_drift` guard requires.

## What A2 / A3 (and B1, C1) consume

* **A2 — supplier wiring:** `mpn` + `aliases` are the search keys for
  `find_parts_all` / `resolve_supply`; `supplier_ids` is the cache to fill in;
  `lifecycle` is the drift flag. `aliases` matter — LCSC lists the Taiyo Yuden
  part under its *previous* number.
* **A3 — board-size-aware ranking:** `ground_clearance_mm` (+ orientation
  convention), `mounting.locations`, and `evb.board_mm` are the inputs. The
  honest gap: `evb.board_mm` is the plane the numbers were measured on, and an
  A3 ranker must treat a smaller host plane as *unknown* efficiency, not
  interpolate.
* **B1 — S-parameter ingest:** Taiyo Yuden and Johanson both offer S-param
  downloads (noted per entry) — the first vendor files to try.
* **C1/C2 — keepout enrolment:** once a chip-antenna footprint exists,
  `ground_clearance_mm` is the rectangle `authoring/antenna_keepout.py` should
  draw and `antenna_keepout_matches_footprint` should match on `Dwgs.User`.
  SR-1100's item 3 (a test that the seed satisfies those rules) is **not** done
  here because it needs that footprint; it is the A1 → C1 seam to build next.

## 2026-10-24 additions — the cellular lanes (SR-2190)

The SR-2201 antenna eval asked `find_antennas` for the chip-antenna alternative
to its two unmet briefs and got **0** parts for 1.710–2.170 GHz and **1** for
698–960 MHz (SR4C033, which starts at 791). Four rows close both lanes, under
the same rules as the seed (fetched text layer; drawings read from `pdftoppm`
rasters and the page named in `source`; unknown is `null`):

| id | band(s) | clearance (L × W mm) | notable |
|---|---|---|---|
| taoglas-pa-710-a | 698–960 / 1710–2170 / 2300–2400 / 2490–2690 | 45 × 13 on a 0.8 mm PCB (Figure 15) | 40 × 5 × 6 mm ceramic block; 120 × 45 EVB; spec SPE-12-8-126/G/EZ is undated in its text layer |
| johanson-0830at54a2200001e | 700–800 + 1710–2100 (tuning 1) or 824–960 + 1710–2690 (tuning 2) | 10 × 60 column, all layers | two tuning versions = two 8-element matching ladders; large-PCB (120 × 60) and small-PCB (60 × 60) figures both quoted; sub-GHz efficiency 13–23 % on the small board |
| johanson-2000at18a0075001e | 1965–2040 | 6.5 × 6.5 (corner block) | EIA 1206 chip; one narrow 2 GHz passband, not a full LTE band pair |
| ignion-nn03-310 | 698–960 / 1710–2690 (two-port cellular configuration) | 40 × 12, 9 mm off the ground (EB_NN03-310-M) | 30 × 3 × 1 mm "antenna booster"; the same component is configured for ISM / GNSS / BT with other matching — only the cellular configuration is recorded as bands |

`_SERVICE_MHZ` gained the 3GPP band tokens (`lteb20`, `lte800`, `lteb3`, …,
one downlink-centre frequency each) so `band="LTE B20"` tests containment like
`"ble"` does; the bare word `"LTE"` has no single frequency and matches on the
band names, which every cellular row carries.

**Not seeded:** Antenova SR4L002 *Lucida* (698–960 / 1710–2690 dual-lane,
35 × 8.5 × 3.3 mm). Every host refused an unattended fetch on 2026-10-24 —
antenova.com answers 403, Mouser serves a JavaScript challenge page, the
soselectronic CDN a Cloudflare interstitial — and the catalog rule is that a
row's numbers come from a document that was actually fetched, so it is a
pointer here and not a row.
