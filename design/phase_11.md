# Phase 11 — Circuit template extraction (datasheet → schematic)

Status (2026-05-28): **M0–M5 DONE** — branch `phase-11-datasheet-to-schematic`
(PR SR-9, base `phase-7b-7c-10d-followups`, not yet merged). The full 14-part
corpus extracts (oracle-validated) → resolves → builds **0 ERC errors + 0 DRC
violations**, including the TPS61235P exit criterion. **The only step not yet
run is the live-API extraction bench** (needs `ANTHROPIC_API_KEY`) — see
"Running the live extraction bench" below. 11c (real-MPN part search) deferred.
Owner decisions captured 2026-05-28 (see "Decisions" below).

## Running the live extraction bench (next session, needs ANTHROPIC_API_KEY)

Everything so far validates the extractor against the hand-labeled oracle via
mocked tests + offline self-score. The live run is what produces the first real
read on how well Claude actually reads these datasheets. From `kicad_mcp/`:

```bash
export ANTHROPIC_API_KEY=...            # the only thing this run needs
.venv/bin/python scripts/bench_circuit_extraction.py            # all 14 parts
.venv/bin/python scripts/bench_circuit_extraction.py --only tps61235p_qfn   # one
.venv/bin/python scripts/bench_circuit_extraction.py --from-checkpoints     # re-score, no API
```

What it does, per part: `extract_circuit(pdf, part_number, application_hint=…)`
→ `circuit_score.score_circuit` vs `ground_truth.json` → writes
`tests/datasets/phase_11/circuit_extraction_report.{json,md}` (per-part +
per-tier + overall: connectivity F1 / net Jaccard / part F1 / value accuracy +
token cost) and caches each extraction to
`tests/datasets/phase_11/extraction_checkpoints/<slug>.circuit.json`. The
checkpoints mean scorer/prompt iteration is free — re-score with
`--from-checkpoints`; re-extract one part with `--only <slug> --overwrite`.

Cost: the page-finder slices each datasheet to ~3–7 pages, so the full corpus
should land in the low single-digit dollars (cf. Phase 10b's first bench:
$3.72 for 6 full-pipeline parts).

Reading the result + likely next moves:
- **Headline = connectivity F1** (name-agnostic co-net pin-pair match). High
  connectivity = the extractor got the topology right.
- Low scores on a part → open its checkpoint `spec` and diff against
  `ground_truth.json`. Expect the failure modes the M1 labeling surfaced:
  figure-vs-table pin-name drift (MT3608 VIN/IN), fixed-vs-adjustable FB
  handling, multi-figure disambiguation (LM2662 — pass `application_hint`),
  no-inductor/no-GND-pin traps. Fixes go in `circuit_extractor.py`'s
  `SYSTEM_PROMPT` (topology-trap rules already there) — then re-run `--only`.
- The extracted spec feeds straight into 11b: `circuit_to_spec` (with a real
  pinmap from a generated symbol / `pinout_extractor`, not the oracle) →
  `build_project`. The `scripts/phase11_build_and_check.py` driver currently
  uses ground truth as the 11a stand-in; swapping in a checkpoint spec is the
  natural integration test once extraction quality is confirmed.

Extract the **"Typical Application" circuit** from a power-component datasheet
into a structured spec, then feed that spec through the existing Phase 4
authoring pipeline to emit a real, ERC/DRC-clean `.kicad_sch` **template
design**. The template is always flagged *"agent draft, review before fab"* —
typical-application circuits are manufacturer suggestions, not guarantees
(`PHASES.md` Phase 11 "Key risk").

This doc covers 11a (extract → JSON) and 11b (JSON → schematic), proposes the
power-component corpus, and defines the scoring harness. The MPN part-search
add-on is split out as **11c (deferred)**.

---

## Decisions (locked)

1. **Corpus** — 12–15 *fresh* power datasheets chosen for topology coverage.
   The **ground truth is the datasheet's own Typical-Application figure**,
   hand-transcribed. solar_charger informs *which families matter* but is
   **not** authoritative for labels — it carries intentional design quirks
   that would poison the oracle.
2. **Part-search add-on** — V1 maps recommended values to a *generic*
   footprint family (always buildable). Real-MPN resolution via the Phase 10b
   DigiKey/LCSC backends is **deferred to 11c**, opt-in, behind a flag.
3. **First deliverable** — this scope doc + the proposed 12–15 part shortlist
   (below) for approval before any datasheet download.

---

## Why this is mostly-glue (and where it isn't)

The 11a output shape in `PHASES.md`:

```json
{
  "parts": [{"ref": "U1", "type": "TPS61235P", "footprint": "..."}],
  "nets":  [{"name": "VIN", "nodes": [["U1", "VIN"], ["C1", "1"]]}],
  "recommended_values": {"C1": "10uF", "L1": "2.2uH"}
}
```

is **byte-for-byte the Phase 4a `CircuitSpec` shape** that `build_project()`
already consumes (`kicad_mcp/authoring/pcb_writer.py` — `CircuitSpec` /
`PartSpec` / `NetSpec`). So 11b is *almost* a no-op — **except for one real
gap**:

> **`NetSpec.nodes` reference pins by NUMBER (`(part_ref, pad_number)` string),
> but a Typical-Application figure labels IC pins by NAME (`VIN`, `SW`, `FB`,
> `EN`).**

The extractor will naturally produce `["U1","SW"]`; Phase 4a needs
`["U1","2"]`. Bridging that requires the part's **pin-name→number map** — which
is exactly what Phase 10b's `extraction/pinout_extractor.py` already produces.
This resolver is the **central integration work** in 11b. Everything else
(footprint catalog, symbol defaults, sheet partition, ERC/DRC, render) is
already built.

---

## Reuse inventory

| Need | Already exists | Where |
|------|----------------|-------|
| PDF → LLM extraction harness (document block, `messages.parse`, prompt-cache, never-raises structured-error contract) | ✅ near-perfect template | `extraction/pinout_extractor.py` |
| Cost control — find the right pages, slice the PDF | ✅ | `extraction/page_finder.py`, `extraction/pdf_slicer.py` |
| Pydantic extraction schemas + `to_dict` result wrappers | ✅ pattern | `extraction/models.py` |
| Fetch datasheet PDF by MPN+mfg | ✅ | `datasheets/` (`fetch_datasheet`, resolvers, corpus populator) |
| pin-name→number map for an IC | ✅ | `extraction/pinout_extractor.py::extract_pinout_table` |
| JSON spec → ERC/DRC-clean `.kicad_sch` | ✅ | `authoring/__init__.py::build_project` |
| Footprint/symbol resolution by MPN | ✅ (for 11c) | `extraction/generate_part.py` (DigiKey/LCSC tiers) |
| Render + eyeball | ✅ | `rendering.py::render_schematic` |

**Net-new code is small and well-bounded** (see Module layout).

---

## Proposed corpus — 14 power parts

Goal: span the power-conversion topology space, with a difficulty gradient
(mirrors phase_10b's tiers) so we can see where the extractor breaks first.
Ground truth = each datasheet's own Typical-Application figure + the
component-value annotations around it.

Located at `tests/datasets/phase_11/`, mirroring the phase_10b layout
(`corpus.json` + per-part dir with `datasheet.pdf` + `ground_truth.json` +
`meta.json`; `README.md`; `MANUAL_DROPS.md` for CDN-fingerprinted PDFs).

### Tier A — canonical / clean (single figure, few passives)

| # | Part | Mfg | Topology | Pkg | Why / edge-case tags |
|---|------|-----|----------|-----|----------------------|
| 1 | **AMS1117-3.3** | AMS/jellybean | LDO, fixed | SOT-223 | Simplest possible: IN + 2 caps + OUT. The "hello world". `fixed_output`, `minimal_bom` |
| 2 | **TLV70033** | TI | LDO, fixed | SOT-23-5 | Modern tiny fixed LDO; EN pin to tie. `fixed_output`, `enable_pin` |
| 3 | **MCP73831** | Microchip | Li-ion charger | SOT-23-5 | Ubiquitous 1-cell LiPo charger; PROG resistor sets I, STAT→LED net. `prog_resistor`, `status_led` |
| 4 | **MT3608** | Aerosemi | Boost | SOT-23-6 | Hobby-ubiquitous boost; feedback divider sets Vout, inductor + Schottky. `feedback_divider`, `adjustable_output` |

### Tier B — mainstream switchers (compensation / boot / divider)

| # | Part | Mfg | Topology | Pkg | Why / edge-case tags |
|---|------|-----|----------|-----|----------------------|
| 5 | **TPS54331** | TI | Buck (non-sync) | SOIC-8 | Value-rich: external R-C-C comp, BOOT cap, soft-start cap, EN divider, FB divider. Stress test for `recommended_values`. `external_comp`, `boot_cap`, `feedback_divider` |
| 6 | **LMR33630** | TI | Buck (sync) | HSOIC-8 | Modern synchronous; fewer externals; fixed + adjustable variants in one doc → variant hint. `multi_variant`, `boot_cap` |
| 7 | **TPS61235P** | TI | Boost | QFN | **Exit-criterion part** (`PHASES.md`). Parallel input/output caps. `parallel_caps`, `exit_criterion` |
| 8 | **TPS63020** | TI | Buck-boost | QFN | Canonical buck-boost; power-save mode pins. `buck_boost`, `mode_pins` |
| 9 | **LM317** | TI/ST | LDO, adjustable | TO-220 | Classic through-hole adjustable; R1/R2 divider sets Vout; optional protection diodes. Tests name→number + adjustable divider + THT. `adjustable_divider`, `through_hole`, `optional_protection_diodes` |

### Tier C — harder (dense, topology outliers, multi-circuit)

| # | Part | Mfg | Topology | Pkg | Why / edge-case tags |
|---|------|-----|----------|-----|----------------------|
| 10 | **LM2662** | TI | Charge pump (inverter/doubler) | SOIC-8 | **No inductor** — guards against topology hallucination; flying cap + reservoir cap. `charge_pump`, `no_inductor`, `flying_cap` |
| 11 | **BQ24074** | TI | Li-ion charger w/ power path | VQFN-16 | Denser than MCP73831: ISET/ILIM/TMR resistors, power-path, multiple status pins. `power_path`, `multi_status`, `set_resistors` |
| 12 | **TPS62840** | TI | Buck (ultra-low Iq) | SOT-563 | Tiny modern buck; MODE/EN pins; fixed + adjustable. `ultra_low_iq`, `mode_pins` |
| 13 | **TPS61088** | TI | Boost (high power) | QFN-20 | Many parallel caps, compensation network, current-sense. `parallel_caps`, `external_comp`, `current_sense` |
| 14 | **TPS65263** | TI | Triple-buck PMIC | QFN-32 | **Multiple typical-app circuits in one datasheet** → requires an `application_hint` disambiguator (mirrors pinout's `package_hint`). Multi-rail. `multi_rail`, `multi_figure`, `disambiguation_required` |

### Topology coverage check

- Buck: TPS54331, LMR33630, TPS62840 (3)
- Boost: MT3608, TPS61235P, TPS61088 (3)
- Buck-boost: TPS63020 (1)
- LDO fixed: AMS1117-3.3, TLV70033 (2)
- LDO adjustable: LM317 (1)
- Charge pump: LM2662 (1)
- Charger: MCP73831, BQ24074 (2)
- Multi-rail PMIC: TPS65263 (1)

**Note on fetching:** TI parts resolve via the existing `datasheets/resolvers.py`
TI resolver; ST (LM317 alt source) and any CDN-fingerprinted PDFs land in
`MANUAL_DROPS.md` per the phase_10b precedent. AMS1117 / MT3608 are off-brand
jellybeans with no resolver → manual drop expected.

---

## Ground-truth JSON schema (the test oracle)

Per part: `ground_truth.json` = the Phase-4a `CircuitSpec` shape, **plus**
provenance, **with IC pins still labeled by NAME** (the resolver's job is
tested separately). One file, hand-transcribed from the figure.

```json
{
  "part_number": "TPS61235P",
  "source_pages": [1, 18],
  "topology": "boost",
  "primary_part": "U1",
  "parts": [
    {"ref": "U1", "type": "TPS61235P", "role": "regulator"},
    {"ref": "L1", "type": "inductor"},
    {"ref": "C1", "type": "capacitor"},
    {"ref": "R1", "type": "resistor"}
  ],
  "nets": [
    {"name": "VIN",  "nodes": [["U1","VIN"], ["L1","1"], ["C1","1"]],
     "confidence": "high"},
    {"name": "SW",   "nodes": [["U1","SW"], ["L1","2"]], "confidence": "high"},
    {"name": "GND",  "nodes": [["U1","GND"], ["C1","2"], ["R2","2"]],
     "confidence": "high"}
  ],
  "recommended_values": {"C1": "10uF", "L1": "2.2uH", "R1": "..."},
  "io_ports": ["VIN", "VOUT", "GND"],
  "notes": "Two input caps paralleled on VIN in Fig 18; transcribed as C1||C2.",
  "quirks": []
}
```

`io_ports` lists the nets the *user* is expected to wire (the exit criterion's
"user-supplied input/output connection points"). The scorer excludes dangling
single-node I/O ports from "incomplete net" penalties.

---

## Module layout (net-new code)

```
kicad_mcp/extraction/
  circuit_extractor.py   NEW  extract_circuit(pdf, part_number, ...) -> CircuitExtractionResult
                              (mirrors pinout_extractor.py structure 1:1)
  models.py              EDIT add CircuitExtraction / ExtractedPart /
                              ExtractedNet / ExtractedNode / RecommendedValue
  page_finder.py         EDIT add find_application_pages() — outline/text
                              markers: "Typical Application", "Application
                              Circuit", "Application Information", "Detailed
                              Design Procedure"
kicad_mcp/authoring/
  circuit_to_spec.py     NEW  CircuitExtraction -> CircuitSpec dict:
                              - pin-name→number resolver (THE glue)
                              - generic-footprint mapping from value (V1)
                              - draft-flag / confidence / provenance stamping
kicad_mcp/datasheets/
  __init__.py            EDIT re-export extract_circuit under the spec-named
                              path `kicad_mcp.datasheets.extract_circuit`
                              (impl lives in extraction/ next to its sibling
                              passes; PHASES.md names the datasheets path)
tests/datasets/phase_11/ NEW  corpus (see above)
tests/
  test_circuit_extractor.py   NEW  mocked-LLM, mirrors test_pinout_extractor.py
  test_circuit_to_spec.py     NEW  resolver + footprint-map + draft-flag units
  test_phase_11_scoring.py    NEW  net-graph scorer units
scripts/
  bench_circuit_extraction.py NEW  real-API bench over corpus → report.json/.md
                              (mirrors phase_10b extraction_report)
```

### Why impl lives in `extraction/`, not `datasheets/`

`PHASES.md` names the entry point `kicad_mcp.datasheets.extract_circuit`, but
all three sibling LLM passes (footprint, pinout) live in `extraction/` and
share `models.py` / `page_finder.py` / `pdf_slicer.py`. Put the implementation
in `extraction/circuit_extractor.py` for cohesion and **re-export** it from
`datasheets/__init__.py` so the spec-named path still resolves. Flag in
`LIMITATIONS.md`.

---

## 11b — the pin-name→number resolver (central work)

For each `(ref, pin_label)` node the extractor produced:

- **Passives (R/C/L, ref starts R/C/L/D):** 2-pin parts. Resolve `"1"/"2"`
  directly; the figure usually shows them positionally. Polarized parts
  (electrolytic C, diode D) carry a polarity hint from the figure → map
  anode/cathode, +/−.
- **The primary IC:** resolve `pin_label` → pin number via, in order:
  1. an already-generated symbol's pins (if `generate_part` ran for this MPN),
  2. a fresh `extract_pinout_table()` pass on the *same* PDF (Phase 10b),
  3. pin-number labels present directly in the application figure.
  Mismatches (a figure label with no pinout match) surface as a warning +
  `confidence="low"` on that net — never a silent drop.

Output: a `CircuitSpec` dict ready for `build_project()`, with every part's
`purpose` stamped from the extraction provenance and a top-level
`"agent draft, review before fab"` annotation.

### Generic-footprint mapping (V1)

`recommended_values` → footprint family by pattern:
`"10uF"` / `"100nF"` → capacitor catalog footprint (default 0805 unless the
figure/text gives a size), `"2.2uH"` → inductor by size code, `"49.9k"` →
resistor 0402/0603. The primary IC's footprint comes from its package
(via the existing extractor / catalog). Always produces a buildable template;
passives stay generic. **MPN resolution is 11c.**

---

## Scoring harness (the hard measurement problem)

phase_10b scored pad geometry to ≤0.05 mm — a clean scalar. Phase 11 has no
single scalar; it's a **labeled-graph comparison**. Two layers:

### Layer 1 — structural score vs `ground_truth.json`

- **Part recall/precision** by `(ref, type)`.
- **Net score via node-set matching, name-agnostic.** Build the
  ground-truth and extracted circuits as labeled multigraphs; match each
  ground-truth net to its best extracted net by **Jaccard of node sets**
  (Hungarian/greedy bipartite). Per-matched-net score = fraction of correct
  node membership. Name-agnostic because `VIN` vs `VBAT` vs `IN` naming
  varies — topology connectivity is what matters.
- **Recommended-value accuracy** — normalized (`10uF == 10 µF == 10000nF`).
- **Confidence calibration** — reward correct low-confidence flags on the
  nodes the model actually got wrong (asymmetric, like the pinout rubric).

### Layer 2 — functional score (the real exit criterion)

`ground_truth.json` (and, separately, the extractor output) → `circuit_to_spec`
→ `build_project` → `kicad-cli sch erc` + `pcb drc`. **Pass = ERC/DRC clean
with only `io_ports` left dangling.** This is the `PHASES.md` exit criterion
for TPS61235. Layer 1 catches *quality* regressions; Layer 2 is the
ship-gate.

**Plus, always:** `render_schematic` + eyeball (CLAUDE.md authoring loop step
3 — non-negotiable). VIN top, GND bottom, no crossed wires.

---

## Milestones

- **M0 — corpus shortlist approved** (this doc) + datasheets fetched. Reuse
  `datasheets/` fetcher; manual-drop the jellybeans + any CDN-blocked PDFs.
- **M1 — ground-truth labeling.** Hand-transcribe all 14 Typical-Application
  figures → `ground_truth.json`. *This is the oracle; do it before the
  extractor so we're not grading against the model's own output.* Start with
  Tier A (trivial) to validate the schema, then B, then C.
- **M2 — 11a extractor.** `CircuitExtraction` schema + `circuit_extractor.py`
  + `find_application_pages()` + mocked tests. Render-page-to-PNG fallback for
  raster figures (see Risks).
- **M3 — scoring harness.** Layer-1 net-graph scorer + bench script. Run real
  API over the corpus; record cost + per-tier accuracy (phase_10b-style
  report). First read on where it breaks.
- **M4 — 11b glue.** `circuit_to_spec.py`: name→number resolver +
  generic-footprint map + draft-flag stamping. Unit tests.
- **M5 — end-to-end exit criterion.** TPS61235: extract → spec → build →
  ERC/DRC clean, only I/O dangling. Render + eyeball. Close 11a + 11b.
- **M6 (11c, deferred) — MPN part search.** Feed recommended specs into the
  DigiKey/LCSC tiers to pick a concrete MPN + real footprint. Opt-in flag;
  network + cost + ambiguity ("10µF 25V X5R" → many matches) handled there.

---

## M5 results (exit criterion)

Driver: `scripts/phase11_build_and_check.py` — ground_truth.json (stand-in for
a perfect 11a extraction) → `circuit_to_spec` (11b) → `build_project` →
`kicad-cli` ERC + DRC → render.

- **TPS61235P (the named exit-criterion part): PASSES — 0 ERC errors + 0 DRC
  violations.** ✓ (`unconnected_items` on the unrouted board + single-pad
  io_ports are expected and separate from rule-violations.)
- **6/6 catalog-buildable parts clean**: tps54331, tps61235p, lm2662, bq24074,
  tps61088, tps65263. ERC is 0-errors on all of them.
- Two fixes were needed to get there:
  1. **PCB grid placement** in `circuit_to_spec` — `PartSpec.at_mm` defaults to
     one shared coordinate, so every footprint stacked at one point and DRC
     reported pad-overlap shorts (194 on TPS61235P). Spreading parts on a
     15 mm grid dropped that to a handful.
  2. **QFN-16 EP geometry fix** in `pcb_writer` — the catalog QFN-16 exposed
     pad was 1.70 mm, leaving only a 0.15 mm gap to the perimeter pads' inner
     edge (< 0.2 mm DRC clearance). Shrunk to 1.50 mm (0.25 mm gap). This was a
     latent build_project catalog bug that only QFN-16 builds tripped
     (QFN-20/32/48 already cleared); Phase 11 was the first to exercise it.

### Footprint catalog coverage — CLOSED

The full corpus now builds DRC-clean: **14/14 parts emit with 0 ERC errors +
0 DRC violations.** The footprint-coverage pass added catalog entries +
generic-connector symbols for every corpus package family the SOIC/QFN set
didn't cover:

- `SOT-23-5`, `SOT-23-6` (`_sot23_pads`) — 0.95 mm small-signal/control packages.
- `SOT-223` — 3-pad, center lead enlarged to merge the tab (no unconnected tab).
- `TO-220` — 3-pad simplified SMD land (the catalog emitter is SMD-only; flagged
  for review-before-fab since the real part is through-hole).
- `SON-8` — 8-pad DFN, no EP (matches TPS62840 DLC).
- `DFN-14` / VSON-14 — 14 pads + EP pad 15 (TPS63020's `PGND` = the exposed pad).
- `SOIC-8-EP` / HSOIC-8 — 8 SOIC pads + EP pad 9. `map_ic_footprint` orders
  `HSOIC-8 → SOIC-8-EP` BEFORE `SOIC-8` (since "HSOIC-8" contains "SOIC-8"), so
  LMR33630's AGND-on-pin-9 lands on the EP instead of erroring on `Conn_01x08`.

All EP geometries leave ≥ 0.2 mm EP-to-pad clearance; each footprint's pad
count matches its `Conn_01x(N[+1])` symbol. These are agent-draft template
land patterns (DRC-clean, correct pad count/numbering), not fab-exact IPC land
patterns — real MPN-accurate footprints remain 11c/Phase-10b territory.

## Risks & mitigations

- **Typical-App figures are raster images** → the PDF document block may
  downsample below legibility. *Mitigation:* once `find_application_pages()`
  locates the page, render it to a high-DPI PNG and send as an image block
  alongside the text — don't rely on the document block alone for the figure.
- **Multiple app circuits per datasheet** (TPS65263, multi-variant parts) →
  `application_hint` disambiguator, mirroring pinout's `package_hint`.
  Without it the model may merge two circuits.
- **pin-name→number depends on pinout availability** — the integration crux.
  Degrade gracefully: figure-embedded pin numbers → pinout pass → warn +
  low-confidence. Never silently emit a wrong number.
- **Recommended values live off-figure** — often in a "Detailed Design
  Procedure" / component-selection table, not on the figure. Page-finder must
  pull that text region too; the spec explicitly says "the text *around* it."
- **Topology hallucination** — LM2662 has no inductor; a boost-trained prior
  might invent one. The corpus deliberately includes it; scorer penalizes
  phantom parts.
- **Implicit nodes** — GND/thermal-pad ties, paralleled caps on one rail.
  Ground-truth `notes` document each; scorer node-set matching tolerates
  cap-count differences only if flagged.
- **Don't trust solar_charger as oracle** (user's quirks) — already handled by
  sourcing ground truth from the datasheet figure, not the board.

---

## Out of scope for Phase 11

- Real-MPN part resolution → **11c**.
- Multi-IC application circuits (a charger + a buck on one figure) → the
  corpus targets single-primary-IC circuits; multi-IC is a follow-up.
- Layout/placement quality beyond ERC/DRC-clean + legible render — Phase 4's
  job; Phase 11 just produces a valid spec.
- Per-pin electrical rules from the datasheet → Phase 12c.
