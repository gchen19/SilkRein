# Text-bbox overlay fix — review images (2026-06-19)

Visual evidence for the FREE_TEXT debug-overlay fidelity fix
(`obstacle_pool_debug` + `label_geometry.faithful_text_bbox`). The overlay now
draws the **faithful rendered-glyph bbox** for property/free text. The
pool/scorer bbox is unchanged — these are visualisation only.

- **`rotation_montage.png`** — `BQ25622` free text at rot 0 / 90 / 180 / 270 with
  the overlay box. All four wrap the glyph snugly; 180 renders like 0 and 270
  like 90 (KiCad draws text upright), so the boxes are correctly upright.
  Measured worst-edge coverage +0.07 mm (no glyph pokes out).
- **`bq_property_text_overlay.png`** — the real bq charger schematic; every
  Value/Reference (`BQ25622`, `100nF`, `10uF`, `1K`, …) is wrapped to its true
  glyph extent (the original report: `BQ25622`'s last "2" poked out of its box).

Regenerate with the rendering + `build_pool_from_sch` → `draw_overlay` pipeline.
