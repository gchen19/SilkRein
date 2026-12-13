# Phase 10b test corpus — datasheet PDF → footprint extraction

Ground-truth test data for the LLM-driven extractor that converts a
mechanical-drawing / recommended-land-pattern page into the parametric JSON
that Phase 10a's footprint generators consume.

The corpus is split into four tiers of increasing difficulty so we can track
regressions and see where the extractor breaks first.

## Why this corpus exists

Extracting land-pattern dimensions from a PDF is the easy half. The hard
half is **pin classification** — figuring out whether a pin is a digital
I/O, an analog input, a power rail, or something the datasheet doesn't tell
you. A lot of older datasheets simply don't label pin function; a lot of
modern ones label it with domain-specific shorthand ("SW", "BOOT", "FB")
that only makes sense if you know what family of chip you're looking at.

Ground truth for this corpus is **permitted to say "unclassified"** when the
datasheet is silent. A correct `"unclassified"` is worth more than a
high-confidence wrong answer — see the scoring rubric below.

## Layout

```
phase_10b/
├── README.md                             this file
├── corpus.json                           manifest listing all parts + tiers
├── schema/
│   ├── groundtruth.schema.json
│   └── meta.schema.json
├── tier1_through_hole/ …                 old, scanned, mixed-unit
├── tier2_smt_jellybean/ …                control group (should be easy)
├── tier3_bga/ …                          hard geometry
└── tier4_pathological/ …                 intentional ambiguity
```

Every part directory looks the same:

```
<part>/
├── datasheet.pdf            TODO — drop the manufacturer PDF here
├── ultralibrarian/          TODO — drop UL .kicad_mod / .kicad_sym / .stp here
├── meta.json                pre-filled: manufacturer, year, tier, tags
└── groundtruth.json         skeleton with TODOs — fill in from the PDF
```

`ultralibrarian/` is a cross-reference: UL's library ships authoritative
pad coords we can diff our extractor's output against. UL isn't the ground
truth (UL's pin classification is often aggressive), but it's a solid
structural check on geometry.

## Collection protocol

1. Pull the manufacturer's original datasheet PDF → `<part>/datasheet.pdf`.
   Prefer the oldest available rev for tier-1 parts (want the scanned
   bitmap). For modern parts, current rev is fine.
2. Download the UL library for the part → unzip into `<part>/ultralibrarian/`.
   Typically gives `.kicad_mod`, `.kicad_sym`, `.stp`, and a preview PNG.
3. Open `datasheet.pdf` to the "Recommended Land Pattern" figure (or
   mechanical drawings if there's no land pattern). Record the page number
   and figure label in `meta.json > source_citations`.
4. Fill `groundtruth.json` from the datasheet. **Every dimension must cite
   its source page.** Cross-check each pad's position/size against UL's
   `.kicad_mod` — if they disagree by more than the rubric tolerance, note
   which one you're calling authoritative and why.
5. For every pin, record `function` + `evidence` (the literal sentence or
   figure in the datasheet that supports the classification). If the
   datasheet is silent, set `function: "unclassified"` with
   `evidence: "datasheet does not classify this pin"`.

## Pin-function vocabulary

Use exactly these values for `pins[].function`:

| function        | meaning                                                  |
|-----------------|----------------------------------------------------------|
| `power_in`      | VCC / VDD / VBAT / supply input                          |
| `power_out`     | Regulator output, switch-mode output, boost output       |
| `ground`        | GND / VSS                                                |
| `digital_io`    | GPIO, bidirectional logic IO                             |
| `digital_in`    | Logic-level input only (RESET, ENABLE, tri-state enable) |
| `digital_out`   | Logic-level output only (interrupt, flag, status)        |
| `analog_in`     | ADC input, sensor input                                  |
| `analog_out`    | DAC output, op-amp output                                |
| `bidirectional` | Open-drain / tri-state bus (I²C SDA/SCL, SPI MISO)       |
| `clock_in`      | External crystal / reference clock input                 |
| `clock_out`     | Clock source output                                      |
| `reset`         | /RESET, /NRST, dedicated reset pin                       |
| `enable`        | EN, /EN, dedicated enable pin                            |
| `nc`            | No Connect — explicitly marked NC by the datasheet       |
| `test`          | Test point, factory-only, not user-facing                |
| `unclassified`  | Datasheet does not provide enough info — honest answer   |

`unclassified` is **required** when there's no evidence. Don't guess.

## Scoring rubric

| Category       | Pass criterion                                           |
|----------------|----------------------------------------------------------|
| Pin count      | Exact match. Off-by-one = fail.                          |
| Pad w / h      | Within ±0.05 mm of ground truth                          |
| Pitch          | Within ±0.02 mm                                          |
| Body w / l     | Within ±0.10 mm                                          |
| Pad position   | Within ±0.05 mm in each axis                             |
| Exposed pad    | Present/absent match; if present, dims within ±0.10 mm   |
| BGA ball grid  | Rows × cols exact; pitch ±0.02 mm; depop list exact set  |
| Pin function   | See below                                                |

**Pin function scoring** is asymmetric on purpose:

* ✅ Correct classification with evidence → 1 point.
* ✅ Correct `"unclassified"` when datasheet is silent → 1 point.
* ⚠️ Low-confidence correct classification → 0.5 points (still valuable,
  but the agent should flag it).
* ❌ High-confidence wrong classification → **−1 point** (worst outcome;
  a confidently wrong answer is more dangerous than no answer).
* ❌ `"unclassified"` when datasheet *does* classify → 0 points.

Total score = geometric pass rate × 0.5 + pin classification score × 0.5.
Threshold for "extractor accepts this part": ≥ 0.8 AND no negative pin
scores.

## Tiers

### Tier 1 — Through-hole, vintage, scanned

Exercises OCR robustness, imperial-unit handling, dimension-in-table
parsing, and the absence of explicit pin-function labels.

### Tier 2 — SMT jellybean

Control group. Extraction should near-trivially pass on these. If tier 2
regresses, something fundamental broke.

### Tier 3 — BGA

Hardest geometry. Ball-grid indexing, depopulated balls, fine-pitch
land patterns, multi-domain power banks.

### Tier 4 — Pathological

Intentional ambiguity. These parts **expect** `"unclassified"` on some or
all pins. The test passes only if the agent correctly refuses to guess.

See `corpus.json` for the full 16-part manifest.

## Seed parts

Two parts are seeded with pin-function ground truth (pinouts are publicly
known and don't require the PDF to label correctly). Dimensions are still
TODO pending the actual datasheet + UL cross-reference:

* **LM358 SOIC-8** — happy-path control. Every pin has a clear function,
  the datasheet is clean, and UL's footprint is known-good.
* **DRV8833 QFN-16** — adversarial seed. Pin names AIN1/AIN2/BIN1/BIN2 are
  easily misread as "analog" but mean "channel A / channel B". An extractor
  that name-pattern-classifies here fails the rubric.

Start by completing those two fully, then work through the tiers in order.
