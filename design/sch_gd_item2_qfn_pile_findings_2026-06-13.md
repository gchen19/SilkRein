# Item ② — QFN pin-name pile: diagnosis + concrete fix plan (2026-06-13)

Investigation of kickoff item ② ("QFN pin-name pile") from
`sch_gd_writer_improvement_kickoff_2026-06-12.md`. Investigation only — no
product code touched. Scratch artifacts under
`kicad_mcp/scratch/item2/`.

## TL;DR

- **Root cause:** `four_sided_chip`'s **hand-authored inline QFN symbol** in
  `tests/datasets/hand_authored_references/four_sided_chip/spec.json` has a
  10.16 mm body (`rectangle (start -5.08 -5.08) (end 5.08 5.08)`) but 16 pins
  with 5-char names. KiCad draws each pin name **inward from the pin's inner
  end**; the inner ends sit ON the body edge (radius 7.62 − length 2.54 =
  5.08), and a 5-char name is 5.40 mm wide, so every name crosses the
  centerline by ~1.3 mm. Four names per side converge → an unreadable central
  mash. **44 of the corpus's 48 `pin_text_over_pin_text` SOFTs are this one
  symbol.**
- **The kickoff's stated fix location is a near-miss.** The generic emitter
  path the kickoff names (`default_symbol_for` / `phase_10b` / `lay_out`) does
  **NOT** produce this defect and never emits a 4-sided symbol like four_sided's.
  `default_symbol_for("U1","QFN-16")` returns a single-column **connector**
  symbol (`Connector_Generic:Conn_01x17`) with short generic names → 0 piles
  (verified on `mcu_quad_decoupling` QFN-32 and `i2c_bidir_ports` SOIC-8: both
  0 piles). The real generic generator `kicad_mcp/symbols/layout.py::lay_out`
  builds a **2-column (L/R) symbol** and **already sizes body width from
  `max_name_l + max_name_r`** — it would lay out four_sided's 16 pins as 8L/8R
  with `body_half_w = 7.62` and produce **0 piles**.
- **The defect lives in fixture DATA, not in a generic code path that the
  corpus exercises.** The clean, corpus-wide-consistent fix is to make the
  fixture's inline symbol obey the same name-width-aware body sizing the
  generic generator already uses — i.e. fix the *symbol geometry*, validated by
  eyeball. A code change to `lay_out` (adding T/B name-width sizing) is correct
  defensive hardening for *future* generated 4-sided symbols, but it will NOT
  change any current corpus emit because no corpus part flows through `lay_out`
  with T/B pins.
- **Mechanism (eyeball-proven, see §4):** growing the body rectangle ALONE does
  nothing — KiCad anchors the name to the **pin inner end**, not the rectangle.
  You must grow body half-width AND push the pin tips outward in lockstep. That
  drops four_sided 44 → 16 piles and makes the names legible by eye. The
  residual 16 are perpendicular **corner** overlaps (adjacent-side names meeting
  at corners), a smaller, separate concern.

## 1. The defect, measured + eyeballed

Renders + scores: `kicad_mcp/scratch/item2/item2-qfn-pile-20260613/`
(`*.png`, `four_sided_crop.png`).

| fixture | symbol | `pin_text_over_pin_text` |
|---|---|---|
| `four_sided_chip` | inline `QFN16_SYM:QFN16` (4-sided, 16 long names) | **44** |
| `mcu_quad_decoupling` | `Connector_Generic:Conn_01x33` (QFN-32 → 33-pin connector) | 0 |
| `i2c_bidir_ports` | `Connector_Generic:Conn_01x05` (SOIC-8 → connector) | 0 |

Full-corpus scan (`scratch/item2/corpus_piles/`): **48 total** = 44 four_sided
+ 4 singletons. The 4 singletons are all the SAME unrelated case: a 2-pin
diode's `K`/`A` single-char names overlapping (`bq25622_charger`,
`indicator_not_anchored`, `mosfet_gate_drive`,
`regulator_with_fb_and_indicator`, each 1, area 2.40 mm²). **Not in item ②'s
QFN scope** — it's a 2-pin-part body issue, handle separately if at all.

**Eyeball (crop `four_sided_crop.png`):** the QFN body is a small square; all
16 names (`IO_B1 GND_B VCC_B IO_R1 VCC_R …`) collapse into a red/teal blob at
center. Pin *numbers* (1–16) at the body edge are readable; the *names* are
not. The scorer agrees: descriptions read "pin_text 'IO_B1' overlaps pin_text
'IO_T2' … names unreadable", clustered at the chip center
(x[139.7,147.3] y[97.8,105.4], a ~7.6 mm box).

## 2. Geometry of the pile (why it happens)

Inline symbol facts: `pin_names (offset 1.016)`; body rect ±5.08; pins at
radius 7.62 with `(length 2.54)` → pin inner end at 7.62 − 2.54 = **5.08 =
body edge**. KiCad draws "inside" names starting `offset` inward of the pin
inner end and extending **toward center**.

- Name text width: `len(name) · 1.27 · CHAR_WIDTH_RATIO(0.85)` =
  `5 · 1.27 · 0.85 = 5.40 mm` (the `_pin_text_obstacles_by_part` /
  `text_layout.py` formula).
- Name starts at `5.08 − 1.016 = 4.06` from center, extends inward 5.40 →
  **ends at −1.33** (crosses centerline by 1.33 mm).
- Opposing side's name mirrors it → overlap ≈ 2 × 1.33 = **2.67 mm**, every
  side, plus number labels. → central pile.

Body half-width needed so a 5-char name does NOT cross center:
`half ≥ offset + text_w = 1.016 + 5.40 = 6.41 mm` → body width ≥ **12.83 mm**
(vs current 10.16). With a 1 mm center gap, ~13.83 mm.

## 3. WHERE the body is sized (code map)

Three distinct symbol sources; only one is the culprit:

1. **Inline fixture symbol (THE CULPRIT for the 44).**
   `tests/datasets/hand_authored_references/four_sided_chip/spec.json`,
   `_lib_symbols["QFN16_SYM:QFN16"]`. Body rect and pin radii are literal
   strings here. No code sizes them — they are static fixture data, parsed by
   `SymbolCatalog` (`authoring/sch/symbol_lib.py::parse_body_bbox`,
   `parse_pins_from_symbol_block`). **The placer cannot fix names that don't fit
   the body** (kickoff's point) — and the body is baked into the fixture.

2. **Generic library fallback (no inline symbol).**
   `authoring/pcb_writer.py::default_symbol_for(ref, footprint)` →
   `Connector_Generic:Conn_01x<N+1>` for QFN/SOIC (single-column connector
   symbols, short names). **0 piles.** This is what mcu_quad/i2c use.

3. **Generic symbol GENERATOR (real name-width-aware sizing).**
   `kicad_mcp/symbols/layout.py::lay_out` (body extents) +
   `kicad_mcp/symbols/generators.py::_render_unit_body` (emits the rectangle
   from `layout.body_half_width/height`). `lay_out` (lines 184–204):
   - height from L/R pin **count**: `body_half_h = (n_lr+1)·PIN_SPACING/2`.
   - width from L/R **name length** AND T/B count:
     `name_width = (max_name_l + max_name_r)·1.0 + 2·PIN_SPACING`;
     `body_half_w = max((n_tb+1)·PIN_SPACING/2, name_width/2, MIN_BODY_HALF)`,
     ceil-snapped to 2.54.
   - Pin tip x = `±(body_half_w + PIN_LENGTH)` → **pin inner end always = body
     edge, and grows with body**. This is exactly the lockstep model that
     fixes the pile.

   **The gap in `lay_out`:** width accounts for **L+R** names but the **T/B**
   sides contribute only their pin *count* to width (`n_tb`), never their
   *name width* to height. So a true 4-sided generated symbol with long T/B
   names would still under-size its height. But `lay_out` is invoked by the
   datasheet-extraction symbol path (`extraction/symbol_build.py`), **not by any
   sch_gd corpus fixture** — so today this gap is latent, not active.

## 4. Mechanism verification (EYEBALL — the load-bearing experiment)

I patched four_sided's inline symbol through three variants and re-emitted +
re-scored under the recorded combo (`scratch/item2/fixture_variants/`):

| variant | body_half | pin_radius | piles | note |
|---|---|---|---|---|
| A_orig | 5.08 | 7.62 | **44** | baseline |
| B_bodyonly (rect grown, pins fixed) | 6.41 | 7.62 | **44** | **NO CHANGE** |
| C_body+pins (both grown) | 6.41 | 8.95 | **16** | pile cleared |
| D_bigger | 7.0 | 9.54 | 16 | no further gain |

**This refutes the naive "just size the body from name width" framing.**
Growing the rectangle alone (B) does nothing because KiCad anchors the name to
the **pin inner end**, which didn't move. Only when the **pins move outward
too** (C: radius 8.95 = body_half 6.41 + length 2.54) do the opposing inner
ends separate enough for names to clear center.

Eyeball confirms it (`scratch/item2/fixture_variants/compare_AC.png`): A is a
central blob; C's rows (`IO_L1…GND_R`, `GND_L…VCC_R`, `IO_L2…IO_R1`) are
**readable**. Residual: a little overlap right at center plus **corner**
overlaps — the 16 survivors are all adjacent-side pairs at corners (e.g.
`GND_B`/`IO_L2`, `GND_R`/`IO_T1`), perpendicular text meeting at the four
corners. That's a smaller, distinct problem (corner crowding), not the central
pile item ② targets.

## 5. Concrete fix plan

### Recommended (clears the 44, eyeball-verified): fix the fixture symbol geometry to the name-width-aware model

The pile is fixture DATA. The clean fix is to regenerate `four_sided_chip`'s
inline `QFN16_SYM:QFN16` so its body and pin radii obey the same rule the
generic generator uses: **`body_half = ceil_to(offset + max_name_text_w, grid)`
and `pin_radius = body_half + PIN_LENGTH`** (pin inner end = body edge), per
side.

For four_sided's uniform 5-char names: `body_half = 6.41` (or grid-snap to
7.62), `pin_radius = body_half + 2.54`. This is variant C — drops 44 → 16,
center legible.

- **Exact change:** rewrite the `(rectangle (start …)(end …))` and every pin
  `(at x y rot)` in `spec.json::_lib_symbols["QFN16_SYM:QFN16"]` so the body is
  ~±6.41 (or ±7.62 grid-snapped) and pin radii = body_half + 2.54. **Keep pin
  pitch 2.54 and pin order identical** so net mapping is unchanged.
- ⚠ **This is fixture/test data** — under the parallel-edit constraint,
  `tests/**` is off-limits to me. Whoever lands it must edit
  `tests/datasets/hand_authored_references/four_sided_chip/spec.json` (and, if
  one exists, the hand-wired golden `four_sided_chip/hand_wired.kicad_sch` so
  the faithfulness comparison still matches).

### Optional hardening (no current corpus effect): close the T/B gap in `lay_out`

In `kicad_mcp/symbols/layout.py::lay_out` (~line 184–204), make body **height**
name-width-aware the same way width already is, so future *generated* 4-sided
symbols don't pile:

```python
max_name_t = max((len(p.name) for p in by_side["T"]), default=0)
max_name_b = max((len(p.name) for p in by_side["B"]), default=0)
name_height = (max_name_t + max_name_b) * 1.0 + 2 * PIN_SPACING
body_half_h = max((n_lr + 1) * PIN_SPACING / 2, name_height / 2, MIN_BODY_HALF)
```

(`1.0` mm/char is the existing hand-tuned per-char width — slightly tighter
than `1.27·0.85 = 1.08`; keep it consistent with the L/R width line, or move
both to `CHAR_WIDTH_RATIO·1.27` together. Don't half-migrate.) Because pin x/y
are already tied to `body_half_w/h ± PIN_LENGTH`, the lockstep pin-outward
move comes for free here. **Blast radius: zero current corpus goldens** (no
corpus part has T/B pins through `lay_out`); it's protection for the
extraction/datasheet symbol path. Worth a unit test in `symbols/` (off-limits
to me).

### What NOT to do
- Do **not** widen the body rectangle without moving pins (variant B): 0 effect,
  and it makes the symbol look wrong (pins stub into the box).
- Do **not** chase the residual 16 corner overlaps in the same slice — they're a
  different geometry (perpendicular corner text), and conflating them risks the
  metric-vs-legibility trap.

## 6. Blast radius

- **Recommended fix (fixture symbol):** `four_sided_chip` only. Its body bbox
  shifts → its **emit golden** (`tests/goldens/sch_gd_emit/four_sided_chip.*`)
  changes (placer reads the new body bbox; decap/rail stubs re-route to the new
  pin tips). Needs golden regen (`check_emit_golden` under
  `SCH_GD_UPDATE_GOLDENS=1`) + **render review per CLAUDE.md** (don't trust the
  pile count alone — eyeball connectivity, the exact trap that sank item ①
  slice 2). The faithfulness xfail (item ④,
  `test_emitted_segments_faithful_to_artifact`) touches four_sided — re-check it
  doesn't regress. **No other fixture's geometry moves** (kickoff's "body size
  changes EVERY fixture" is INCORRECT — only four_sided has an inline 4-sided
  symbol; the other 16 fixtures' symbols are untouched).
- **Optional `lay_out` fix:** zero corpus golden change; add `symbols/` unit
  test. Run the symbol-build tests, not the sch_gd train.
- **Interaction with pin spacing/placement:** pin pitch stays 2.54; only radii
  grow. The placer's pin_text obstacle zones (`_pin_text_obstacles_by_part`)
  recompute from the new bbox automatically (they already clamp to the body far
  edge). Decap rotation/placement keys off pin tips → stubs lengthen slightly;
  **render-review the decap→pin connections** (item ① slice-2 lesson:
  re-placing can collapse connecting stubs to glyph-only).

## 7. Confidence

- **Root cause: high.** Geometry computed and the mechanism reproduced (B vs C)
  and eyeballed. The 44/48 attribution is measured directly.
- **Fix-location correction: high.** Verified `default_symbol_for` returns a
  connector (0 piles), `lay_out` would 2-column four_sided (0 piles), and
  four_sided is the *only* inline 4-sided symbol in the corpus.
- **That variant C clears the central pile: high** (eyeball + count). **That it
  fully closes item ②: medium** — 16 corner-overlap residuals remain; whether
  those count as "the QFN pile" or a separate corner-crowding item is a scoping
  call for the owner. The central blob — the thing a human sees — is gone.
- **Risk: the golden regen + render review is mandatory**, and the connecting
  stubs must be eyeballed (not just the pile count) before trusting the win.
