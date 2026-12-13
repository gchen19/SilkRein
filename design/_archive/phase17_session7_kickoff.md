# Phase 17 kickoff — session 7: genuine-part recipe validation for TPS25810 + BQ25622

**Status: kickoff (scope).** Session 6 (`design/phase17_session6_findings.md`, commit
`d5a53a6` on `phase17-session6-real-parts`) proved the **T5a AGND/PGND ground split** on
the genuine **TPS61235** (−49.2% Z_t) and established — datasheet-grounded — that **T5a
does NOT apply** to TPS25810 (REF_RTN is its own net → T5b) or BQ25622 (single GND pin;
§11.7 says a separate analog GND plane is not required → multi-layer plane stack).

**This session closes the loop on those two parts via the levers that DO apply.** The
TPS61235 got the full genuine-part treatment (C0: real footprint+symbol; T2: SW
inner-layer; hot-loop; VOUT island; T5a split). The TPS25810 and BQ25622 recipes still
run only on **synthetic** footprints / simplified fixtures — their core levers
(hot-loop, between-pins, SW inner-layer, keepout, plane stack) have **never been graded
on the genuine part**. That is the gap.

Branch: cut off `phase17-session6-real-parts` (or off main once #?? merges). Worktree
`~/SilkRoute-e3`.

> **Discipline (unchanged).** Opt-in / default-off byte-identical. Each lever ships only
> when it **measurably beats the unconstrained build** on its *gradeable* metric
> (`compare_grades.beats_baseline` / `bridge_improved`; `grade_pour_compliance
> .beats_unconstrained`; DRU clearance enforced). The grader precedes the lever. Report
> honestly — if a lever's win doesn't resolve on the real geometry, say so.

---

## Enablers — everything needed is already vendored

| Part | real footprint (vendored) | real symbol (in solar_charger) | pins |
|---|---|---|---|
| TPS25810RVCR | `tests/datasets/phase17_tps25810/…/RVC0020A.kicad_mod` (session 6) | `ul_TPS25810RVCR/KiCADv6/2025-05-18_23-07-59.kicad_sym` | 21 (20 + EP) |
| BQ25622RYKR | `tests/datasets/phase17_bq25622/…/WQFN-HR18__RYK_TEX.kicad_mod` (session 6) | `ul_BQ25622RYKR/KiCADv6/2025-05-18_23-55-37.kicad_sym` | 18 |

Vendoring pattern (copy from `tests/test_sw_inner_layer.py` / `test_tps61235_split.py`):
footprint → `pcb_writer.FOOTPRINT_CATALOG` via `footprint_to_catalog_entry(parse_kicad_mod(...))`;
symbol → `extra_lib_symbols` (paren-balanced `_extract_symbol_block` for the 2-space-indented
UL export; `symbol_lib` parses single-line UL pins). The session-6 real-footprint tests
(`test_{tps25810,bq25622}_real_footprint.py`) already register the footprints + assert the
pinmaps — reuse them.

**Graders, all shipped + route-free:**
- `grade_recipe_compliance` (`recipes/grader.py`) → per-companion pin→cap distance,
  **mounting-loop inductance**, budget check, **bridge_span_mm** (T5b); Σ
  `hot_loop_inductance_nh`; pour presence. `compare_grades` → `beats_baseline` /
  `bridge_improved`.
- `grade_pour_compliance` (`recipes/pour_grader.py`) → island **spreading_ratio**,
  `beats_unconstrained` (SW inner-layer / power islands; the TPS61235 T2 path).
- `analyze_reference_plane_continuity` (C5) → plane continuity; `analyze_pdn` →
  reachability/mesh.
- Keepout: the `.kicad_dru` clearance the build emits (C2/C3) — assert `kicad-cli drc`
  enforces SW↔I2C spacing.
- (`grade_ground_coupling` is the T5a Z_t grader — N/A here, by session-6 finding.)

---

## A. TPS25810 (USB-C power switch) — start here; simpler, clean T5b showcase

A power **switch** (internal IN1→OUT), so **no inductor / no SW node**: the critical loop
is the **input bypass cap** (IN1↔GND), not a switch loop. The recipe (`tps25810.json`)
already expresses every lever; this session grades them on the **genuine RVC0020A +
TPS25810RVCR**.

**A1 — genuine-part C0 validation.** Vendor the real symbol; build a minimal switch
sub-circuit (real footprint + real pin numbers: IN1=2,3 / IN2=4 / OUT=14,15 / GND=12 /
REF=10 / REF_RTN=9 / FAULT=1 …) via `build_project(layout_recipes=["tps25810"])`. Accept:
binds zero/expected-unresolved (no pin-mis-transcription), **DRC error-clean**, render
F.Cu + eyeball. (Expect 3 `power_pin_not_driven` ERC on real `power_in` pins — same as
TPS61235, expected.)

**A2 — ⭐ T5b between-pins on REAL adjacent pins (the headline).** The 100-kΩ current-set
resistor bridges **REF (10) ↔ REF_RTN (9)** — and session 6 confirmed these are
**genuinely adjacent bottom-edge pins, 0.5 mm apart** (the edge-collinear showcase the
TPS61235's diagonal VIN/PGND lacked). Grade `bridge_span_mm` of the between-pins anchor
vs the single-pin anchor and vs free placement (`grade_recipe_compliance` /
`compare_grades.bridge_improved`); expect a near-pitch span (~0.5–1 mm) and ≥2× shorter
than free. This is the cleanest between-pins result in the corpus — worth a render.

**A3 — input-bypass hot loop.** §10.1: "minimize the loop area formed by the
bypass-capacitor connection, the IN1 pin, and the GND pin." Grade Σ `hot_loop_inductance_nh`
(bulk 120 µF + decouple 10 µF near IN1) beats-baseline.

**A4 (optional, lower priority).** Wide IN1/OUT power nets (ampacity, ≥2× full-load per
the datasheet drop budget); status-output pull-ups placed near their pins; CC1/CC2
length-match ("keep the CC lines close to the same length"). Grade only if a metric moves;
else document as expressed-but-not-separately-graded.

---

## B. BQ25622 (buck-boost charger) — the full converter; richest + tiny-package risk

The most complete recipe in the library (hot loop + SW node + plane stack + keepout +
boot cap) and the **least-tested**: it has only ever run on the simplified
`bq25622_charger` fixture (synthetic QFN-20 footprint, **missing the SW/BAT/BTST nets** →
its most important levers are unexercised). This session validates the full recipe on the
**genuine WQFN-HR-18 + BQ25622RYKR** with a complete hot-loop sub-circuit. (Session 6
already corrected the comment + completed the pinmap with SW=16/BAT=8/BTST=1.)

**B0 — ⭐ de-risk FIRST (tiny package).** The WQFN-HR-18 is ~3 mm, 0.4 mm-pitch with
L-shaped corner pads (pins 1/5/10/14 have two pad shapes each). Like the RWL0009A
(0.16 mm pad gaps needing a relaxed clearance), check the real pad gaps and confirm
`build_project` emits a **DRC error-clean** board on it before building anything else.
Scratch oracle first (mirror `scratch/tps61235_slot_oracle_20260607.py`).

**B1 — genuine-part C0 validation + complete spec.** Vendor the real symbol; transcribe a
**complete, electrically-valid hot-loop sub-circuit** wiring the real pins:
VBUS(18)→PMID(17) input path with CPMID1/CPMID2 on PMID + CVBUS on VBUS; SW(16)→inductor→SYS(9)
with CSYS1/CSYS2 on SYS; CREGN on REGN(2); CBAT on BAT(8); BTST(1) boot cap SW↔BTST;
SCL(13)/SDA(12). `build_project(layout_recipes=["bq25622"])`, 4-layer. Accept: binds
**zero unresolved** (SW/BAT/BTST now resolve — the gap the fixture couldn't test),
DRC error-clean, render.

**B2 — input hot loop.** §11 point 1: CPMID1 then CPMID2 closest to PMID, ground return
to GND. Grade Σ `hot_loop_inductance_nh` (hot_loop = VBUS/PMID/PGND) beats-baseline.

**B3 — SW inner-layer drop + wide-net vias (the TPS61235-T2 path on a 2nd part).** §11
point 5: "the inductor's switching-node terminal must be via'd down with multiple vias to
a second internal layer with a wide trace that returns to the SW pin." The recipe already
sets `wide_nets: SW inner_layer min_vias 2` + `pours: SW [In3.Cu]`. Grade
`grade_pour_compliance` SW island `spreading_ratio > 1` + `generate_wide_net_vias` DRC-filtered,
`beats_unconstrained` — exactly the `test_sw_inner_layer` pattern, now on BQ25622.

**B4 — PGND plane stack + continuity.** `pours: PGND [In2.Cu, B.Cu]` → assert pour
presence + `analyze_reference_plane_continuity` (the C5 grader) clean on the SW/SYS return.

**B5 — SW↔I2C keepout.** §11 point 8: route SDA/SCL away from SW. The recipe's
`keepout: SW vs [SDA, SCL]` emits a `.kicad_dru` clearance — assert `kicad-cli drc`
enforces it (the C2/C3 path; bare class is inert — use the per-class clearance rule the
fr-verify fix shipped).

**B6 (optional).** BTST boot cap on the opposite side (§11 point 6); `gnd_stitch` return
vias under the IC.

---

## Cross-cutting risks / notes
1. **Tiny real packages** (WQFN-HR-18 ~3 mm 0.4 mm-pitch, RVC0020A) — same DRC-clearance
   concern T5a hit on the RWL0009A. `build_project` handled it for TPS61235; verify per
   board (B0 de-risk). If a profile clearance is too coarse, note the cost.
2. **3 expected `power_pin_not_driven` ERC** on each genuine part (real `power_in` pins,
   minimal sub-circuit, no external supply/PWR_FLAG). Expected, not a regression. PCB
   grades are route-free + `schematic_parity=False`, so unaffected.
3. **Keep the existing synthetic tests** (`test_tps25810_recipe`, `test_layout_recipe_*`,
   `bq25622_charger` fixture) — they're fast mechanism-proving units. This session ADDS
   genuine-geometry integration tests.
4. **Don't re-litigate T5a** — session 6 settled it (N/A for both; the recipes carry no
   slot/split pour). These slices grade the *applicable* levers only.
5. **Real symbols are date-stamped `.kicad_sym`** in the `ul_*` dirs — extract by symbol
   name, not filename (paren-balanced `_extract_symbol_block`).

## Acceptance (per part / per slice)
- Real footprint + symbol vendored; recipe binds the real pinmap zero/expected-unresolved,
  no pin-mis-transcription warnings.
- `build_project(layout_recipes=[part])` emits the real board, **DRC error-clean**.
- Each applicable lever **beats the unconstrained baseline** on its grader
  (`hot_loop_inductance_nh` / `bridge_span_mm` / `spreading_ratio` / DRU clearance),
  measured on the **real geometry**.
- Render F.Cu (date-stamped `renders/…`) and **look at it**; crops to `design/renders/…`
  for PR evidence.
- ⭐ **Honest reporting:** if a lever's win doesn't resolve on the real package (geometry
  too tight, metric flat), document it — don't force a proxy.

## Suggested order
**TPS25810 first** (no SW node → simplest; A2 the clean real-geometry T5b showcase
de-risks the genuine-symbol/build path cheaply), then **BQ25622** (B0 de-risk the tiny
package, then the full converter validation — hot loop + SW inner-layer + plane stack +
keepout, the richest single deliverable in the recipe library).

## Environment & commands
Worktree `~/SilkRoute-e3`. Venv `~/SilkRoute/kicad_mcp/.venv`
(install from MAIN; run `PYTHONPATH=<worktree>/kicad_mcp`). Refill/render/pcbnew:
`KICAD_BUNDLED_PYTHON=$HOME/.local/opt/AppDir/bin/python3.11`. Live route (if needed):
`FREEROUTING_JAVA=$HOME/.local/opt/jdk25/bin/java`. Render: `refill_zones` →
`export_pcb_pdf(layers="F.Cu,F.SilkS,Edge.Cuts")` → `pdftoppm -r 1200 -x … -W … -H …`
(no ImageMagick; re-tune crop per board — the ~24 mm TPS61235 split used
`-x 6250 -y 4300 -W 1700 -H 1450`). Datasheets (local, gitignored, MAIN checkout):
`kicad_mcp/tests/datasets/{tps25810,bq25622}.pdf` — `pdftotext -layout` to grep §10/§11.
`gh pr merge` hits a projectCards bug → merge via
`gh api repos/<owner>/SilkRoute/pulls/<N>/merge -X PUT -f merge_method=merge`.
