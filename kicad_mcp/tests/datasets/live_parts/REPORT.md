# Live-part ground truth: report (issue #570)

Status: in progress. Question A is final; the per-part files are being added.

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

The base TPS61088 datasheet no longer resolves on ti.com (HTTP 404 on the
datasheet links and the product page, 2026-12-21), so the drawing comes from
the -Q1 datasheet, which uses the same RHL package.
