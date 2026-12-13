# pin_anchor placement-rule experiments (2026-06-06)

Follow-on to the mcu 0-crossing feasibility test
(`memory/project_sch_gd_mcu_comb_feasibility_20260606.md`). That test found mcu's lone
post-relocate crossing (`nRESET wire × C4 VDD up-glyph`) is caused by the placer leaving
the nRESET pull-up **R1 ~50 mm from the pin2 it serves**, so its signal wire rakes the top
decap zone. Gold places R1 adjacent to pin2 → 0 crossings. The "pull-up adjacent to pin"
rule already exists as the **`pin_anchor`** lever (`glue.py:1170`,
`_anchor_signal_resistors`), default-OFF and absent from both selector candidate pools.

A first A/B looked like a clean win, but scoring on the **honest area-weighted legibility
cost** (`_honest_lex_area` — the selector's real objective, which sees net labels / power
glyphs / pin-name text that the serialized lex omits) reversed the verdict:

| mcu combo | serialized lex | post-relocate cross | overlay | **honest area** |
|---|---|---|---|---|
| `{}` default | (0,0,12,4) | 1 | 6 | **7.78** |
| `{pin_anchor}` | (0,0,12,7) | 0 | 8 | **90.1** |
| `{pin_anchor, align_decaps}` | (0,0,10,8) | 0 | 5 | **93.3** |

`pin_anchor` relocates R1→(124.46,67.31)/R2→(124.46,143.51) (gold-like) and **does kill the
crossing**, but jamming the resistors' VDD glyphs into the dense pin column explodes the
honest cost ~12×. Breakdown of the 93: one `same_net_power_symbol_overlap`=36.8 (two VDD
glyphs stacked), ~11 `pin_text_crowd`≈40, 4 `inter_net_label_overlap`≈13 — all real. So
`pin_anchor` is a **defect shuffle** (wire-rake → glyph-crowding), not a win.

These three experiments test the remaining questions. All runs use the worktree code
(`~/sch-gd-overlay`) via the main-checkout venv with `PYTHONPATH=worktree`.
Renders: `kicad_mcp/renders/sch_gd_pin_anchor_20260606/`. Probes: `kicad_mcp/scratch/`.

---

## E1 — Is `pin_anchor` worth wiring into the candidate pool at all?

**Experimental design.** Add `{pin_anchor}` and `{pin_anchor, align_decaps}` to
`_AUTO_LEVER_CANDIDATES`, then for each of the 8 corpus fixtures compute the selector's
pick *with* vs *without* the augmented pool (`_select_lever_combo`, real decision logic,
cache cleared between runs). Dump each candidate's honest area to explain the picks. Then
run the corpus scorecard gate to confirm no regression on any fixture whose pick changes.
Probe: `scratch/exp_e1_predictor_20260606.py`.

**Hopeful output.** `pin_anchor` is picked on `bq25622_charger` (the I2C-pull-up case it was
built for) where it lowers honest area gate-safely, leaving the other 7 fixtures —
especially mcu — byte-identical. Gate stays green.

**Method.** Monkeypatch the module-global candidate tuple; `_select_lever_combo` per
fixture; report `(pick_orig, pick_augmented, changed?)` + per-candidate honest area.

**Results.** **No fixture's pick changed — the augmented pool is byte-identical to the
original.** Per-fixture honest area (default vs the two `pin_anchor` candidates) shows why:

| fixture | pick (unchanged) | default area | `pin_anchor` | `pin_anchor+align` |
|---|---|---|---|---|
| bq25622_charger | `{}` | 136.71 | 136.71 | 136.69 |
| crystal_load_caps | `{}` | 20.67 | 20.67 | 23.80 |
| crystal_rotated | `{}` | 34.20 | 34.20 | 34.20 |
| dual_ldo_power_tree | `align_decaps` | 69.61 | 69.61 | 51.01 |
| four_sided_chip | `align_decaps+decap_anchor` | 112.26 | 115.01 | 97.06 |
| mcu_quad_decoupling | `{}` | 7.79 | 90.14 | 93.26 |
| opamp_inverter | `connection_aware_orient` | 19.64 | 53.60 | 23.65 |
| signal_bus_crossing | `connection_aware_orient` | 37.44 | 51.74 | 51.75 |

`pin_anchor` never *lowers* the selected combo's honest area below the incumbent — on most
fixtures it raises it (mcu 7.8→90, opamp 19.6→53.6), on bq it ties exactly (136.71, a no-op
snap — bq's R's are already pin-adjacent), and where `pin_anchor+align` does drop area
(dual_ldo 69.6→51.0) the incumbent `align_decaps` is still lower. The corpus scorecard gate
was then run with both candidates wired in: **63 passed in 27.5 min, exit 0** — every
`_GD_FLOOR` / overlay ceiling / gold assertion holds unchanged, confirming the byte-identity
the predictor showed. The wire-in was then reverted.

**Conclusion.** `pin_anchor` is **inert in the auto-select path corpus-wide** — it is never
picked, not even on the bq25622 case it was written for. Wiring it into `_AUTO_LEVER_CANDIDATES`
is a pure no-op (byte-identical output) that only adds per-design selector cost (2 extra
builds × every small design). **Recommendation: do NOT keep it in the pool.** It only ever
helps when *forced* as an explicit lever, and even then it is a defect shuffle on mcu (E2/E3).

---

## E2 — Can coordinated glyph placement rescue `pin_anchor` on mcu?

**Experimental design.** The dominant cost under `pin_anchor` is the stacked-VDD-glyph
`same_net_power_symbol_overlap` (36.8, ~40%) plus `pin_text_crowd` (~40). Layer the existing
glyph-coordination levers — `power_glyph_refine` (relocates each power symbol on its own
stub grid) and `connection_aware_orient` (re-orients caps from net topology) — on top of
`pin_anchor` and measure whether the honest area falls back toward the default's 7.78.
Probe: `scratch/exp_e2_glyph_attack_20260606.py`.

**Hopeful output.** `power_glyph_refine` + `connection_aware_orient` clears the stacked-glyph
overlap and most pin-text crowding, pulling honest area from 90 down close to (or below) the
default's 7.78 while keeping crossing=0 — i.e. the existing levers, combined with the
placement rule, produce a genuine win.

**Method.** For each config print honest area total + per-kind contribution
(`same_net_power_symbol_overlap`, `pin_text_crowd*`, `inter_net_label_overlap`), plus
post-relocate crossing and overlay. Render the best config (`e2_best.png`).

**Results.**

| mcu config | honest area | glyph_overlap | pin_text_crowd | label_overlap | cross | overlay |
|---|---|---|---|---|---|---|
| `pin_anchor` | 90.1 | 36.8 | 24.8 | 28.0 | 0 | 8 |
| `pin_anchor + power_glyph_refine` | **19.5** | **0** | 19.1 | **0** | 0 | 7 |
| `pin_anchor + connection_aware_orient` | 85.3 | 0 | 24.8 | 2.9 | 0 | 4 |
| `pin_anchor + glyph_refine + orient` | 19.5 | 0 | 19.1 | 0 | 0 | 7 |

`power_glyph_refine` does most of the rescue: it drives the egregious stacked-VDD-glyph
`same_net_power_symbol_overlap` (36.8) **and** all `inter_net_label_overlap` (28.0) to **0**,
collapsing honest area 90.1 → **19.5** (−78%) with crossing still 0. `connection_aware_orient`
also clears the glyph overlap but not the crowding (85.3), and adds nothing on top of
`power_glyph_refine`. **But every variant plateaus at 19.5 — still ~2.5× the default's 7.78 —
and the entire residual is `pin_text_crowd` (19.1)**: the power glyphs, even when
de-overlapped, still hug the IC pin column. Render `e2_best.png`: R1/R2 sit adjacent to
their pins and the glyphs no longer stack, but the VDD glyphs visibly crowd the pin column.

**Conclusion.** The glyph *overlaps* `pin_anchor` introduces are fully fixable with the
existing `power_glyph_refine` lever (90→19.5). The *crowding* residual is not — it is the
inherent cost of leaving the power glyphs packed against the pin column, which only an
outboard-lane arrangement (the comb) removes. So existing levers rescue most of the
regression but cannot make `pin_anchor` a clean win on mcu.

---

## E3 — Comb-necessity: does any reachable config match gold?

**Experimental design.** Build the `(different-net crossing, honest area)` frontier across
all reachable mcu configs (default, `pin_anchor`, and the glyph-coordinated variants from
E2) and add **gold** as a reference point. Honest area is **file-based**
(`build_pool_from_sch`) for every point including gold, so the numbers are directly
comparable. Probe: `scratch/exp_e3_pareto_20260606.py`.

**Hopeful output (the diagnosis we expect to confirm).** Gold sits at `(crossing=0, low
area)`; **no** generated config reaches both. Configs either keep crossing=1 at low area
(default) or reach crossing=0 only at high area (`pin_anchor` variants). The gap is the
capability gold has and the pipeline lacks: **coordinated rail + glyph co-planning (the
comb)** — placing the resistor body (placement) and refining glyphs (existing levers)
independently cannot close it.

**Method.** Tabulate `(config, crossing, file honest area)`; flag any point with crossing=0
AND area<15 (gold-like). Render gold (`gold.png`) for visual contrast with the `pin_anchor`
renders.

**Results.** File-based honest area (apples-to-apples with gold); `overlay` from E2:

| mcu config | diff-net cross | honest area | overlay |
|---|---|---|---|
| default | 1 | 7.78 | 6 |
| `pin_anchor` | 0 | 90.14 | 8 |
| `pin_anchor+align_decaps` | 0 | 93.26 | 5 |
| `pin_anchor+glyph_refine` | 0 | 19.51 | 7 |
| `pin_anchor+orient` | 0 | 85.27 | 4 |
| `pin_anchor+glyph_refine+orient` | 0 | 19.51 | 7 |
| **GOLD (hand-wired)** | **0** | **11.99** | **0** |

**Gold dominates every generated config on (crossing, overlay) simultaneously** — gold is
(0, 0) while the best generated point with crossing 0 is `pin_anchor+orient` at overlay 4
(area 85) or `pin_anchor+glyph_refine` at overlay 7 (area 19.5). No generated config reaches
gold's `(crossing 0, overlay 0, area ≈12)`. Note default's area (7.78) is *lower* than gold's
(11.99) — because the area metric prices only crowding/graze defects, not the 6 overlay
shorts + 1 crossing default carries; default is "cheap" precisely by crowding.

The gold render (`gold.png`) shows the mechanism: gold **spreads the four decaps into
separate lanes down the full pin column** (note the empty pin gaps 5–9 / 13–17 / 21–25), each
cap with a short rail to its VDD pin and its VDD glyph dropped into the **whitespace below
it** — and R1/R2 at top/bottom in their own clear space. The generated placer instead
**packs** the decaps at adjacent Y, so the glyphs have nowhere to go but on top of each other
or against the pin text. Gold spends a little area (11.99 > 7.78) to buy that lane separation.

**Conclusion.** The capability gold has and the pipeline lacks is **coordinated rail + glyph
co-planning with lane separation** — placing the resistor body (E1 placement) and refining
glyphs (E2) independently closes the crossing and the glyph *overlaps* but cannot produce
gold's spread-into-lanes layout, so overlay shorts and crowding persist. This is the comb.
Secondary finding: the selector's honest-area objective would *not even prefer* a gold-like
layout if one were produced (gold 11.99 > crowded default 7.78), because area is blind to the
overlay-short / crossing tiers — so the comb needs an objective that prices those, not just
area.

---

## Synthesis & recommendation

The three experiments together close out the "cheap placement fix" line for mcu:

- **E1** — `pin_anchor` is inert in the auto-select path (byte-identical corpus-wide, never
  picked, even on bq). Adding it to the candidate pool is pure cost. **Do not wire it in.**
- **E2** — Forced on, `pin_anchor`'s honest-area blow-up is *mostly* a fixable glyph-overlap
  problem: `power_glyph_refine` recovers 90→19.5. But it plateaus 2.5× above default on
  `pin_text_crowd` that no existing lever removes.
- **E3** — Gold reaches `(crossing 0, overlay 0, area ≈12)`; **no generated config does.** The
  gap is gold's lane-separated comb (decaps spread down the column, each glyph in its own
  corridor) — a capability the pipeline lacks.

**The feasibility test's "placement is the cheap lever" was half right.** Relocating the
resistor *body* (placement) does kill the wire-crossing — confirmed three ways. But on mcu it
exposes a glyph-placement problem that placement alone cannot solve, and the residual demands
the same coordinated rail+glyph lane-planning the channel-aware-rail-router scope proposed.
So **neither placement-alone nor router-alone suffices for mcu; the clean fix is both** —
relocate the pull-ups *and* co-plan the power glyphs into separated lanes (gold does both).

Concrete recommendations:
1. **Revert the E1 wire-in** of `pin_anchor` into `_AUTO_LEVER_CANDIDATES` (inert cost).
2. **Feed this back into the channel-aware-rail-router scope review (concern #1):** the comb
   is required after all — confirmed by gold dominating all generated configs on
   (crossing, overlay). The scope's comb must do **lane separation**, not just pairing.
3. **The selector objective needs an overlay-short / crossing term**, not pure honest area —
   today it would reject a gold-like layout (area 11.99) in favor of the crowded default
   (7.78). Without that, even a correct comb won't be *selected*.

### Render index (`kicad_mcp/renders/sch_gd_pin_anchor_20260606/`)
- `default.png` — mcu default: compact, but the nRESET/BOOT0 wires rake the decap zone (1 crossing, 6 overlay shorts).
- `pin_anchor_align.png` — `pin_anchor+align_decaps`: rakes gone, but glyphs crowd/stack (honest area 93).
- `e2_best.png` — `pin_anchor+glyph_refine+orient`: glyph overlaps cleared (area 19.5), residual pin-column crowding.
- `gold.png` — hand-wired reference: decaps spread into separated lanes, glyphs in their own corridors (crossing 0, overlay 0, area 12).

### Reproduce
`scratch/exp_e1_predictor_20260606.py`, `exp_e2_glyph_attack_20260606.py`,
`exp_e3_pareto_20260606.py` — run with `~/SilkRoute/kicad_mcp/.venv/bin/python3`
and `PYTHONPATH=~/sch-gd-overlay/kicad_mcp`.
