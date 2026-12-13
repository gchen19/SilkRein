# sch_gd connection-aware orientation (EXPERIMENTAL lever) — 2026-06-02

Branch: `sch-gd-orientation` (worktree `~/sch-gd-orientation`, forked
off `sch-gd-placement-wip` tip `1970e53`). NOT pushed.

## Idea

`sch_gd`'s force-directed placer (`layer1_geometry/placement.py::solve_layout`)
chooses body *centroids* but leaves component ORIENTATION at the spec's
`rotation_deg` (usually 0) unless a Layer-2 template re-orients it. Consequence
(verified): a decoupling cap near a multi-pin IC is often emitted rot-0 even when
its consumer's power pin sits to its left/above — so the cap's supply pad faces
AWAY from the pin it bypasses, and the supply net is then wired via a scattered
power glyph or a detour that the downstream reroute/uncross gates burn effort on
(opamp_inverter: 3 LETHAL wire-over-pin-stub rakes).

Fix: choose each 2-pin decap's rotation FROM NET TOPOLOGY so its SUPPLY pad faces
the consumer's bypassed power pin (GND pad away), applied BEFORE routing so the
router benefits. Emit-and-score gated — this is an orientation CHOOSER validated
by actually emitting & scoring, NOT a position predictor (the prior position
predictor died at Spearman 0.059; this is a different mechanism).

## Implementation

- `kicad_mcp/authoring/sch_gd/layer1_geometry/orient.py` — PURE chooser.
  - `rotation_pointing_pad_outward(part, lib_id, pad, want_outward, catalog)`:
    the rotation in {0,90,180,270} whose `pad` outward unit ≈ `want_outward`
    (trials a deep-copied placement + reads `pin_outward_unit`, the same
    primitive the pipeline uses → renders identically). No mirror (`PartSpec`
    has no mirror field; the pipeline is rotation-only).
  - `choose_decap_rotation(...)`: supply pad faces `-outward_axis` (the consumer
    pin lies opposite the chip→cap axis), GND pad `+outward_axis`.
  - `choose_orientations(...)`: proposes `{ref: rot}` ONLY for caps whose chosen
    rotation differs from the current one. Never mutates.
  - `_dominant_net_partner(...)`: optional generic-2-pin extension (face the
    lowest-fanout non-GND partner) — wired but not exercised by the default
    decap path; `extra_refs` opt-in.
- `glue.py` — MINIMAL hook (merge surface kept tiny; a sibling branch edits
  glue.py): the lever param `connection_aware_orient`, a private
  `_orient_overrides` param, a one-line dispatch at the top of `_run_once`, a
  placement-stage apply block, and `_gate_connection_aware_orient` + two small
  helpers (`_cap_supply_pads`, `_orient_metrics`) near `_serialized_lex`.

### Emit-and-score gate (`_gate_connection_aware_orient`)

1. Build the BASELINE (no overrides).
2. From the baseline placement re-derive the decap set + outward axes (same way
   `_run_once`'s de-collision does) and ask the chooser for proposals.
3. Try the FULL proposal; `_accept` it iff serialized `(lethal, HARD)` doesn't
   regress past baseline. A STRICT lethal/HARD improvement is accepted regardless
   of area/SOFT churn (a correctness fix is never "negligible" — mirrors the
   lever-selector churn guard). With lethal/HARD unchanged, also require no NEW
   different-net crossing and no SOFT/cosmetic OR honest-area regression.
4. If the full proposal regresses, GREEDILY drop the worst cap (re-score each
   single-drop) until an accepted subset remains, else fall back to baseline.

`_serialized_lex` uses the PRODUCTION `score_schematic(detect_net_merge=True,
detect_wire_over_pin_stub=True)` — the same correctness signal the lever-selector
gates on. So a re-orient that introduces a rake/short/cross is rejected.

## Measured results (all 9 fixtures; PYTHONHASHSEED=0)

`xcross`/`pinstub` are the independent `detect_wire_hygiene` counts (wire_cross /
wire_over_pin_stub); lex is `score_pool` `(lethal,hard,soft,cosmetic)`.

| fixture              | off lex          | on lex           | xcross off→on | pinstub off→on |
|----------------------|------------------|------------------|---------------|----------------|
| bq25622_charger      | (0,0,11,13)      | (0,0,11,10)      | 0→0           | 0→0            |
| crystal_load_caps    | (0,0,12,3)       | (0,0,12,3)       | 0→0           | 0→0            |
| crystal_rotated      | (0,0,7,3)        | (0,0,7,3)        | 1→1           | 0→0            |
| dual_ldo_power_tree  | (0,0,7,9)        | (0,0,7,9)        | 1→1           | 0→0            |
| four_sided_chip      | (0,0,12,7)       | (0,0,9,2)        | 0→0           | 0→0            |
| mcu_quad_decoupling  | (0,0,13,4)       | (0,0,13,4)       | 3→3           | 0→0            |
| opamp_inverter       | (0,0,8,3)        | (0,0,5,4)        | 0→0           | 3→0            |
| signal_bus_crossing  | (0,0,12,4)       | (0,0,12,4)       | 0→0           | 0→0            |
| signal_chain_3block  | (0,0,10,11)      | (0,0,10,11)      | 0→0           | 0→0            |

Wins (no regression anywhere — every fixture improves or holds):
- **opamp_inverter**: production `score_schematic` LETHAL 3→0 (the
  wire-over-pin-stub rakes), `detect_wire_hygiene` pinstub 3→0. Both Cvn/Cvp turn
  HORIZONTAL (rot 270) so their supply pads face U1 pins 4/8 — short stubs, no rake.
- **four_sided_chip**: soft 12→9, cosmetic 7→2. The 4 cardinal decaps re-orient
  to face their own side's Vcc pin (C1 rot0, C2 rot90, C3 rot180, C4 rot270),
  matching the gold "cap on its own side, supply pin next to Vcc" pattern.
- **bq25622_charger**: cosmetic 13→10. Right-side decaps (C1/C2/C3) orient toward
  their bypassed VBUS/PMID/SW pins.

Held (gate correctly rejected):
- **mcu_quad_decoupling**: the chooser proposed rotating all 5 caps from a tidy
  VERTICAL COLUMN (rot 0) to horizontal (rot 270). That would face the supply
  pins at the chip but the de-collision then SPRAWLS the now-wide bodies (honest
  area 7.8→103.5) and serial HARD 0→2. Gate rejected → mcu-on == baseline. The 3
  `detect_wire_hygiene` crossings here are power-stub artifacts, placement-bound,
  not orientation-fixable.

## Default-off byte-identity

VERIFIED on all 9 fixtures: `serialize(connection_aware_orient=False)` byte-equals
the bare `serialize()` when the bare path is byte-reproducible on the run; for the
routing-heavy fixtures that drift byte-for-byte between calls on their own
(opamp / signal_chain / occasionally bq — pre-existing router/crossing-resolver
set-ordering nondeterminism, documented in MEMORY + the hash-set determinism
test), the stable production lex tuple is identical. The lever-off dispatch guard
(`if connection_aware_orient and _orient_overrides is None`) is False, so no
chooser/override code runs — the off path is exactly the prior pipeline.

## Eyeball verdict (renders/orient-2026-06-02/)

- four_sided off→on: caps go from scattered (several connected via floating VCC
  glyphs) to hugging each chip edge, body axis ⊥ to the connection wire.
- opamp off→on: Cvn/Cvp go from vertical-with-detour-rakes to horizontal stubs
  straight into U1 pins 4/8 — the rakes vanish.
- mcu on == baseline (vertical cap column unchanged); gate held.
- bq on: organised left/right cap banks oriented toward bypassed pins; legible.

## Promotion readiness

NOT promotion-ready as a DEFAULT yet — keep LEVER-ONLY (NOT added to
`_AUTO_LEVER_CANDIDATES`). Rationale:
- The wins are real but the gate is EXPENSIVE: the full+greedy path is up to
  O(N²) full serialize+score builds per design (N = decaps). Adding it to the
  auto-selector multiplies the candidate sweep cost; an in-memory honest-pool
  re-score (like the one the power_glyph_refine plan calls for) is the
  prerequisite for a default-on cost budget.
- mcu shows the chooser's column-vs-face tension: connection-aware orientation
  can conflict with the placer's packing. The gate catches it (rejects), but a
  default-on lever would pay the full sweep cost only to no-op on such fixtures.
- The opamp + four_sided wins are exactly the cases the lever-selector should be
  able to OPT INTO. A reasonable next step is to add `connection_aware_orient` as
  one more `select_best_levers` candidate (opt-in via `kwargs`) once the in-memory
  re-score lands, so the selector picks it on opamp/four_sided and skips it on mcu
  — without the bare-default sweep paying for it everywhere.

## Files

- NEW `kicad_mcp/authoring/sch_gd/layer1_geometry/orient.py`
- `kicad_mcp/authoring/sch_gd/glue.py` (lever param + dispatch + apply hook + gate)
- NEW `kicad_mcp/tests/test_connection_aware_orient.py`
- Renders: `kicad_mcp/renders/orient-2026-06-02/<fx>-{off,on}.png`
- Measurement harness: `scripts/_orient_measure.py`, render: `scripts/_orient_render.py`
