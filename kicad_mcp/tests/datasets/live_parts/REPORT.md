# Live-part ground truth: report (issue #570)

Status: in progress. Questions A and B are final. First batch done: TPS61088RHLR,
MMBT3904, TPS54331DDAR, TPS62130RGTR, NTD20P06LT4G. The other parts follow.

Each `truth.json` was transcribed twice, independently, from the PDF alone and
then reconciled on the page. In the first batch the two readings agreed on
every pad, pin and exposed pad. Coordinates are millimetres, top view, +Y down.
Pages are PDF page indexes. `comparison.json` normalises rotation and reports
mirroring separately.

## A. TPS61088 (RHL0020A): is `vqfn_rhl0020a()` mirrored? Yes.

TI numbers the package **counter-clockwise from pin 1 in top view**. The
generator and its golden number it clockwise, so both are mirrored.

| pin | TI land pattern (top view, +Y down) | generator and golden |
|---|---|---|
| 1 | (-0.75, **-2.15**) top edge, left | (-0.75, **+2.05**) bottom edge, left |
| 2 | (**-1.65**, **-1.75**) left column, top | (-1.50, **+1.75**) left column, bottom |
| 9 | (-1.65, **+1.75**) left column, bottom | (-1.50, **-1.75**) left column, top |
| 10 | (-0.75, **+2.15**) | (-0.75, **-2.05**) |
| 11 | (+0.75, **+2.15**) | (+0.75, **-2.05**) |
| 12 | (+1.65, **+1.75**) | (+1.50, **-1.75**) |
| 19 | (+1.65, **-1.75**) | (+1.50, **+1.75**) |
| 20 | (+0.75, **-2.15**) | (+0.75, **+2.05**) |

Every pad has the opposite Y sign with the same X sign. That is a reflection:
no rotation of the part on the board corrects it. A soldered part would have
pins 1-20 landing on the wrong pads.

Evidence:

- TPS61088-Q1 datasheet SLVSE52A, PDF p.33, "Example board layout", drawing
  4219071/A: pin 1 top left, 2 to 9 down the left side, 10 and 11 along the
  bottom, 12 to 19 up the right side, 20 top right.
- Same PDF, p.4, pinout captioned "Top View": VCC (1) top left, EN (2) to
  VIN (9) down the left. The TPS61088 datasheet ZHCSDP8A, PDF p.3, prints the
  same figure and the same pin table.
- Same PDF, p.32, "Package outline": here pin 1 *is* bottom left and 9/10 are
  at the top, but this numbered view shows the terminals and thermal pad from
  below. The unnumbered top view above it marks the pin 1 index area at the
  **top left**. The generator's order equals this bottom view, which is
  the likely source of the error.

Further differences, against the printed land pattern:

| quantity | TI, p.33 | generator |
|---|---|---|
| side column spacing, centre to centre | 3.3 mm (x = ±1.65) | 3.0 mm (x = ±1.50) |
| top/bottom row spacing | 4.3 mm (y = ±2.15) | 4.1 mm (y = ±2.05) |
| thermal pad, solder mask opening | 2.05 x 3.05 mm plus four 0.2 mm fingers to the short edges | 1.9 x 3.05 mm, no fingers |
| lead pads | 0.6 x 0.24 mm | 0.6 x 0.24 mm (agrees) |

Second drawing, same answer: the TPS61088 datasheet itself (ZHCSDP8A, 2015)
prints TI's older RHL drawings. PDF p.29, captioned "Bottom View", numbers
clockwise, so the top view is counter-clockwise; p.30 is the matching land
pattern, 4207830-3/H (pads 0.28 x 0.85 mm, outer extents 5.3 x 4.3 mm).

Independent CAD: KiCad's `Texas_VQFN-RHL-20` matches p.33 exactly, and LCSC
C87357 is within 0.08 mm of it (it follows the older drawing). Neither is
mirrored. The repo golden fits only after a reflection.

The TPS61088 datasheet no longer resolves on ti.com (HTTP 404 on the datasheet
links and the product page, 2026-12-21). The copy used is TI's own document as
hosted by LCSC; RHL0020A comes from TI's TPS61088-Q1 datasheet, which uses the
same RHL package.

## B. Two-lead DPAK: which numbers do the leads and tab carry?

Part: NTD20P06LT4G (active). NTD5867NL was tried first and is discontinued.

| source | left lead | cut centre lead | right lead | tab |
|---|---|---|---|---|
| onsemi datasheet, p.1 and p.7 (CASE 369C, STYLE 2) | 1 gate | 2 drain, no land | 3 source | **4** drain |
| LCSC C179611, footprint and symbol | 1 | none | 3 | **2** |
| KiCad `TO-252-2` | 1 | none | 3 | **2** |
| KiCad `TO-252-3_TabPin4` | 1 | 2, has a land | 3 | **4** |

A symbol made from this datasheet has pins 1 to 4, while the usual two-lead
footprints have pads 1, 2 and 3. Pin 4 then has no pad unless 2 and 4 are
treated as one drain terminal. No KiCad stock footprint has pads 1, 3 and 4 only.

## Results so far

| part | LCSC footprint | LCSC symbol types | KiCad stock footprint |
|---|---|---|---|
| TPS61088RHLR | correct (older TI drawing) | all 21 unspecified | exact |
| TPS54331DDAR | correct, pads 0.26 mm short | PH typed power_in; 5 of 9 unspecified | correct, pads 0.65 mm short |
| TPS62130RGTR | correct, pads 0.25 mm long | 3 SW typed power_in; 7 of 17 unspecified | within 0.062 mm |
| MMBT3904 | wrong SOT-23 variant (larger body) | E and C typed input; pins named 1/2/3 | within 0.05 mm |
| NTD20P06LT4G | tab numbered 2, datasheet 4 | all 3 unspecified | tab numbered 2, datasheet 4 |

## C. Pages holding the ordered package (first batch)

| part | outline | land pattern | pages in PDF |
|---|---|---|---|
| TPS61088RHLR, own PDF (older drawing) | 28-29 | 30 | 31 |
| TPS61088-Q1 PDF (RHL0020A) | 32 | 33 | 35 |
| TPS54331DDAR | 35-36 | 37 | 41 |
| TPS62130RGTR | 40 | 41 | 43 |
| MMBT3904 | 9 | 9 | 11 |
| NTD20P06LT4G | 7 | 7 | 9 |

All fall in the last 12 pages. TPS54331's DDA pages 35 to 37 are images with no
text layer, so text search for the package code finds only the D package.

## Sources

| part | document | SHA-256 | URL |
|---|---|---|---|
| TPS61088RHLR | ZHCSDP8A, May 2015 | fd51e71c2b1284d7c7c3ee0d27a31c8e95f18297980f0071cdc4d9c5d826fc35 | https://datasheet.lcsc.com/datasheet/pdf/7466a2af04454f0896e70eb827692387.pdf?productCode=C87357 |
| TPS61088-Q1 (drawing) | SLVSE52A, Nov 2018 | bc73acc0edc8bf7f34befadd101c748f2cb2689437356443cea1b1f66187890e | https://www.ti.com/lit/ds/symlink/tps61088-q1.pdf |
| TPS54331DDAR | SLVS839H, Oct 2023 | f038dc3e6d1e6ab348fc1fe478f76510a7704f32f73bc6260b7713fbf46a0346 | https://www.ti.com/lit/ds/symlink/tps54331.pdf |
| TPS62130RGTR | SLVSAG7F, Nov 2021 | f9b1af285622c0cf1a5991f9641a6e64c5e6d899e52cc0b1632808742019579f | https://www.ti.com/lit/ds/symlink/tps62130.pdf |
| MMBT3904 | Rev. 15, Sep 2026 | 36841c3e4613facaeda229a7a2e4a9dfdb01e7d3440c2a19422a2c7d582fbecd | https://www.onsemi.com/pdf/datasheet/mmbt3904lt1-d.pdf |
| NTD20P06LT4G | Rev. 9, Feb 2026 | 00e399cc12256e936e86704e7b46f1bbebb5afbb8ef762ff3992f3241c020a11 | https://www.onsemi.com/pdf/datasheet/ntd20p06l-d.pdf |

KiCad library 10.0.9. LCSC CAD fetched with easyeda2kicad 1.0.1 on 2026-12-21.
No Ultra Librarian bundles were available.
