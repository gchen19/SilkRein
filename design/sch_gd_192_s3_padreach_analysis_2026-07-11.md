# SR-192 S3 analysis — the label connection-pad reach-back class (2026-07-11)

**Verdict: (ii) DETECTOR CALIBRATION artifact.** The uniform-2.27 mm² R-side
`label_over_pin_text` class has **zero glyph-ink overlap in 104 of 104
instances** — the render shows clear white space between the label text and
the pin's name text in every crop eyeballed. The overlap is bookkeeping: the
label bbox's invisible `LABEL_CONNECTION_PAD_MM` strip (2.54 mm behind the
anchor) intersecting the pin-text keepout zone's stub run (which extends from
the name glyphs out to 0.12 mm short of the pin tip). Recommended fix shape:
**(b) measurement-path exemption of own-pin pad-only contact** — the direct
extension of the existing `_trim_pin_text_overhang` precedent, whose docstring
already names this exact family ("net-label pads score … on empty space").

Analysis-only session (no product code changed). Branch
`research/192-dense-ic-measurement`, workspace `~/SilkRoute`.
Instrument artifacts reused from the 2026-07-11 measurement session
(`sch_gd_192_pin_side_density.py` emits; the interf_u emit + diag sidecar were
still on disk — no 38-min rebuild paid).

---

## 1. The nailed geometry arithmetic

Canonical instance (interf_u BUS1 pin 33, `/PC-DB7` vs pin_text `DB7`), exact
pool values from `build_pool_from_sch(drop_hidden_pin_names=True,
model_pin_numbers=True)` + `_trim_pin_text_overhang` — the same faithful pool
`diagnose()` scores:

```
pin tip                    (48.26, 31.75)
pin_text 'DB7' bbox        [41.347, 31.115, 48.140, 32.385]   h = 1.27
  → the PIN_TEXT keepout spans the name glyphs AND the stub run, ending at
    tip − 0.12 (the _clamp_pin_text_to_tip margin)
label '/PC-DB7' anchor     (48.26, 31.75)  = exactly the pin tip (dx = −0.0
                            on ALL 104 instances)
label bbox                 [45.720, 30.226, 55.816, 32.055]
  → justify=left h_box = (ax − pad, ay − cap, ax + w, ay + desc)
    with pad = LABEL_CONNECTION_PAD_MM = 2.54 (label_geometry.py:216,352),
    cap = 1.2·font = 1.524, desc = 0.2·1.524 = 0.305
    text extends +X (OUTWARD — correct); pad reaches BACK to 45.72
overlap rect               [45.720, 31.115] → [48.140, 32.055]
  w = 2.54 − 0.12 = 2.42     (pad depth minus the tip-clamp margin)
  h = (31.75+0.305) − 31.115 = 0.94  (label desc edge vs pin-text top band)
  area = 2.42 × 0.9398 = 2.2743 mm²  — the uniform signature
```

The area is uniform because every term is a constant: pad 2.54, clamp margin
0.12, font 1.27, pin-row alignment exact. Both colliding rectangles are
**modeled keepouts over the bare pin stub** — neither contains glyph ink
there. Detector site: `boundary_score.py:1145-1154` (PIN_TEXT × label →
SOFT `LABEL_OVER_PIN_TEXT` when area ≥ `DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 =
0.5`); no own-pin awareness in the branch.

Class census (from the saved `interf_u.diag.json`, 199 LoPT total):

| population | n | decomposition |
|---|---|---|
| uniform 2.2743 mm², all R sides | **104** | **104/104 pad-only** (label-text-zone ∩ pin_text = 0), 104/104 anchored at own pin tip (dx = −0.0) |
| R-side non-2.27 | 2 | `Net-(U3-Y3)`/`I/O18` 0.59, `/INIT-`/`P/RCLK/BSY/RDY` 1.91 — stay flagged under the exemption |
| L-side | 93 | ALL have real text-zone ink overlap 3.9–7.0 mm² (the S0 wrong-direction class) — untouched by this fix |

By ref.side (2.27 class): BUS1.R 20, JP1.R 2, P1.R 5, RR1.R 4, U1.R 9,
U2.R 8, U3.R 4, U5.R 15, U8.R 7, U9.R 30. (The density table's "~106 R + 3
sonde" ≈ this 104 + 2 outliers + sonde_u's 3.)

## 2. Render eyeball — per-crop observations

Renders: `kicad_mcp/renders/schematic/2026-07-11/issue192-s3-padreach/`
(gitignored per the render-outputs convention; regenerate below). Full sheet
`interf_u_full_A2_400dpi.png` (the emit is A4-papered but content spans
445 mm; re-render a paper-swapped copy on A2 or the R-side parts clip), plus
8 crop pairs `crop_<ref>_{clean,zones}.png` at 400 dpi ×2 zoom — one per
carrier IC. Zones legend: blue = pin_text keepout, green = label bbox,
purple = connection-pad strip, red = the scored overlap.

| crop | defect | eyeball |
|---|---|---|
| BUS1 (`/PC-DB7` vs `DB7`) | 2.27 | Label starts just past the stub; DB7 name inside the body, clear white space between them. Overlap rect sits ON the bare stub. Clean. |
| U1 74LS245 (`/D7` vs `B7`) | 2.27 | Same: `11`-number above stub, label after stub, `B7` well inboard. Clean. |
| U5 628128 (`/MD3` vs `Q3`) | 2.27 | Identical pattern. Clean. |
| U9 4003APG120 (`/PC-A8` vs `P/A7`) | 2.27 | Long pin names (`P/A7`) still fully inboard; label clear. Tightest adjacency seen = label `/` next to number `64` — adjacent, not overlapping. Clean. |
| U8 EP600 (`/PC-RD` vs `IN14`) | 2.27 | Clean; generous gap. |
| P1 DB25 (`/SLCT+` vs `13`) | 2.27 | Clean. |
| RR1 9x1K (`/REF9` vs `6`) | 2.27 | Clean; widest visual gap of the set. |
| JP1 CONN_8X2 (`/REF6` vs `Pin_10`) | 2.27 | The label-vs-pin-name pair is clean. (A DIFFERENT defect is visible in-frame — a power glyph drawn over the `/REF6` label text — not this class; it flags separately.) |

8/8: a human would not call the label-vs-own-pin-text relationship cluttered.
The 2.27 mm² is invisible in every crop. Per
`run_diag_detectors_before_clean_claim`: this is not a lex-only claim — the
crops are the full diagnose-located instances, read at glyph-legible zoom.

## 3. Mirror-mechanism answer (SR-107 fix-2 cross-check)

**Distinct mechanism — NOT the SR-107 fix-2 root cause.** The emitted
interf_u `.kicad_sch` contains **zero `(mirror …)` clauses**, so the
obstacle-pool-parser-ignores-mirror bug (fc8062cf's trigger: mis-located
scorer body bbox on mirrored parts → pad over-grazes the BODY →
`label_inside_body` HARD) cannot be in play. Shared *family* only: both are
"the pin-tip label's connection pad reaches back past the anchor" — but
fix 2's collision partner was the (mis-modeled, mirrored) body bbox and the
defect was HARD with a real render consequence risk; here the partner is the
own pin's TEXT keepout on an unmirrored part, tier SOFT, and the render is
provably clean. fc8062cf's own scoping decision already encodes this
distinction: it slides **mirrored parts only** because "unmirrored at-pin
over-grazes are demoted to structural cosmetics — sliding them would be pure
churn". The R-side class here is exactly that churn case, one obstacle kind
over (pin_text instead of body).

## 4. Recommended fix shape — (b) detector calibration

**Exempt PIN_TEXT × label pairs where (1) the label is anchored at that same
pin's tip (own-pin: anchor == tip within ε) and (2) the overlap rectangle
lies entirely on the connection side of the label anchor (pad-only — the
label's text zone has zero intersection with the pin_text).** Scope it to the
`faithful_pin_text=True` measurement path, exactly like
`_trim_pin_text_overhang` (boundary_score.py:3068 — "MEASUREMENT-only …
removes the tip-overhang phantom that makes … net-label pads score …
`label_over_pin_text` on empty space"). This class is the residue that trim
precedent left behind: trim clamps the pin_text at the tip, but the pad
reaches 2.42 mm past the tip inboard over the stub run. Natural
implementation site: alongside the trim in `score_schematic`, precompute
`label_uuid → own-pin uuid` (anchor↔tip index, as `_trim_pin_text_overhang`
already builds), and let the PIN_TEXT × label branch return `None` for that
pair when the overlap is confined behind the anchor.

Why not (a) thresholded outward slide (reusing fc8062cf's `own_body_bbox`
machinery): it would change emitted geometry on **every carrier board** to
remove an overlap that has no ink — longer stubs, worse label-to-pin
locality, golden re-records + full-train cost, and fc8062cf itself flags the
unmirrored analogue as "pure churn". A slide is the right tool when the
render is genuinely wrong; §2 shows it is not. Why not (c) genuine-defect
geometry change: no genuine defect exists to fix.

Design cautions for the implementer:

- **Geometric predicate, not an area signature.** The class is 2.2743 on
  interf_u but **0.93** on bus_with_third_consumer (pin-number text, shorter
  zone) — matching "≈2.27" would miss real members; matching "pad-only ∧
  own-pin" catches both and nothing else.
- **Own-pin scoping is load-bearing.** A FOREIGN pin_text under the pad
  (label crammed against the facing IC's pin text) must stay flagged — the
  pad's resolver no-go purpose (label_geometry.py:279-287) is exactly that
  case. The 104/104 dx = −0.0 census says own-pin covers the entire class.
- **Keep the exemption out of the refine/selection pools** (measurement path
  only) — that makes emit byte-identity hold **by construction**, the same
  argument the trim shipped on.
- The 2 R-side outliers (0.59, 1.91 mm²) have non-pad geometry and stay
  flagged. Correct: they are different (foreign/long-name) situations.

## 5. Expected movement + byte impact

Measured on the saved emits (not projected):

| surface | today | after (b) | Δ |
|---|---|---|---|
| interf_u LoPT | 199 | 95 | **−104** |
| sonde_u LoPT | 21 | 18 | **−3** (P1.R 3× pad-only 2.27; its other 18 are L-side ink) |
| esp_prog LoPT | 12 | 12 | 0 (all L-side ink) |
| **held-out total** | **232** | **125** | **−107** |
| committed floor LoPT (`legibility_floor_baseline.json` @ 78ba0a35) | 5 | **0** | −5 (bq25622_charger 1×2.27 + bus_with_third_consumer 4×0.93 — ALL verified pad-only own-pin, this session) |

Byte impact: **zero emitted `.kicad_sch` bytes change on any corpus** —
scorer-measurement-path only. Files that change: the detector branch +
`tests/goldens/sch_gd_emit/legibility_floor_baseline.json` re-ratchet (floor
total 72 → 67; LoPT row 5 → 0; `sub_threshold_graze`/cosmetic tallies may
also shift where pad-only contact currently lands under the 0.5 mm² graze —
re-ratchet whatever the fresh floor prints). No golden re-records, no full
train on emit-safety grounds (the smoke/fast tier + floor test cover it).

**Ordering note — this is a precondition for honest S0 measurement.** When
S0 (per-side justify flip) lands, every L-side label becomes tip-anchored
extending outward — i.e., geometrically identical to today's R sides — and
the pad reach-back phantom would instantly re-flag at L-side scale (~93 on
interf_u alone), eating most of S0's −47/−121 headline. Land (b) first (or
in the same slice) so S0's delta measures ink, not bookkeeping.

## 6. Reproduction

```
# artifacts (session scratchpad; re-emit via the density script if gone):
#   <scratchpad>/192_meas/interf_u.kicad_sch + interf_u.diag.json
PYTHONPATH=kicad_mcp .venv/bin/python kicad_mcp/scripts/sch_gd_192_pin_side_density.py \
    --out <dir> --held-out interf_u          # ~38 min under load; --reuse to re-measure

# renders: A4→A2 paper swap (content spans 445 mm), render_schematic dpi=400,
# crops = union(pin_text bbox, label bbox) + margin, zones drawn from the
# faithful pool (build_pool_from_sch drop_hidden_pin_names=True
# model_pin_numbers=True + _trim_pin_text_overhang).
```

Decomposition method: split the label bbox at the anchor into pad strip
(connection side) vs text zone (extent side); a defect is "pad-only" iff
`area(pin_text ∩ text_zone) = 0`. Census code inline in the session log;
inputs are the committed script's sidecars.
