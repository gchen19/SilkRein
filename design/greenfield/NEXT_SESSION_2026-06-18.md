# Greenfield constructive schematic — next-session handoff (2026-06-18)

Read this first, then `RECOMMENDATION.md` (architecture) and `CONCLUSIONS.md`
(chronological log, long). This file is the consolidated state + next items.

Sandbox: `experiments/greenfield_sch/` (disposable; never edits sch_gd product
code). Renders: `experiments/greenfield_sch/renders/<stamp>-<label>/`.

## What this work is
A constructive, composition-first schematic generator tested against the hand-ref
corpus, as an alternative to sch_gd's "place-then-score-then-nudge" treadmill.
The thesis (validated): emit each functional sub-circuit from a parameterized
MOTIF that is clean-by-construction, force-wired to its pins, and gated on BOTH
geometry AND electrical correctness — not hill-climb a scorer.

## Current state (what's built + working)
Full force-wired, conventionally-oriented MOTIF LIBRARY, each clean-by-construction
AND ERC+netlist-correct in isolation on the real BQ25622:
- decap (fan-out at its pin), twin-pullup (side-by-side I2C pair, shared +3V3 rail),
  status indicator (R→tap→LED chain), gnd glyph, rail markers.
The full **bq charger subsystem** assembled from these is **electrically WHOLE +
CORRECT** (ERC ok, netlist == spec). All grid-native.

## Architecture (3 layers + 2 gates)
1. **Motifs** (`motifs.py`) — clean-by-construction primitives, grid-native,
   query-actual-pin-positions (never inverse-rotate).
2. **Per-side slot allocation** (`placer.py:place_perimeter`) — spreads crowded
   appendages along one IC edge; one-rail-symbol-per-shared-pin.
3. **2D floorplan** — distribute appendage GROUPS around the IC. ⚠ The current
   `floorplan.py` relocates signal groups by LABEL — the user REJECTED label
   relocation (force-wire is the rule). The NEXT layer is a WIRED 2D spreader.

Both gates run on every output (`harness.py`):
- `measure(sch, spec, out, name)` → geometric diag, ALL detectors on.
- `electrical(sch, spec_dict, out, name)` → ERC + netlist-equivalence; classifies
  pin_to_pin into real-bridge vs benign. `.ok` = no off-grid/unconnected/real-
  bridge + netlist==spec.

## Firm principles (learned from user feedback — DO NOT violate)
1. **Force-wire components to their pins** in conventional orientation (decap at its
   pin; pull-up vertical RISING to the rail so it "pulls up"; indicator chain off the
   pin). Labels/relocation are a LAST RESORT, never the default.
2. **A rail is only for ONE power net with MULTIPLE decaps** (VBUS's C1/C2; the
   +3V3 twin-pullup rail). NEVER a shared GROUND bus collecting unrelated decaps —
   that erases which pin each decap bypasses. (`rails.py:decoupling_bank` is the
   DEMOTED "what not to do".)
3. **GND via per-cap GND symbols** (standard), not a drawn ground bus.
4. **ERC + netlist gate CO-EQUALLY with geometry** — a pin-swap short / off-grid
   break is geometry-invisible. (User's first catch; non-negotiable.)
5. Measure PER-KIND vs the gold on kinds the gold scores 0; never total count / lex
   alone; ALWAYS open the rendered PNG (the proxy lies — see H0).

## Grid / KiCad gotchas (all hit + fixed this session)
- Snap parts to 1.27mm BEFORE computing wires (`snap_parts_to_grid`). Off-grid parts
  → wires don't bond.
- A pin sitting MID-wire does NOT connect — needs a junction. Drop a rail BELOW parts
  and stub each down → 3-wire T → serialize auto-junctions.
- `Device:LED` is HORIZONTAL at rot 0 → rotate 90 to stand it vertical.
- `serialize.py:1237` uses `power_symbol_for(net) or "power:GND"` → named rails
  (REGN/SYS/VBUS/PMID) fall back to GND symbols. Use `rail_marker` (label for named
  rails, power symbol for GND/VCC/+3V3/...).
- Reuse `sch_gd/serialize.py:serialize(geom, parts, catalog, **kw)` (geometry→file).
- Conventional VERTICAL parts over-cram dense pin-pitch sides; radial is compact but
  the user prefers vertical/pull-up styling → must spread, not relocate.

## NEXT ITEMS (priority)
1. ✅ **Wired 2D spreader for dense edges — DONE** (worktree `greenfield-sch-motifs`,
   2026-06-18). Full bq is now **lex (0,1,14,6) — 0 lethal — ELEC ok, netlist==spec,
   everything force-wired**. Principle: power decaps stay AT their pins; dense-edge
   SIGNAL groups (I2C twin) move to an OUTER x-lane at their own pin height; indicator
   drops below. Reproducible via `experiments/greenfield_sch/build_bq.py` (assemble_spread).
   Fixed 3 construction bugs the dense layout exposed (indicator dropped-tap pierced its
   own R+glyph; twin rail glyph collinear-on-wire; spec `led` subsystem split → 2 boxes).
   See CONCLUSIONS tail. RESIDUAL: 1 cosmetic power-glyph graze in the tightest 3-cap
   cluster — the class production `power_glyph_refine` slides away (NOT a spreader gap).
   The outer-lane X is now DATA-DRIVEN (`spreader.py:signal_lane_x` from the placed
   decap fan extent — no magic gap). decap GND glyphs point down (conventional).
   NEXT here: port the glyph-slide into the constructive path (or accept as production
   polish) for a fully clean (0,0); auto-decide WHICH groups go outboard (the lane X is
   solved; the group→lane CLASSIFICATION is still in the explicit assemble_spread);
   dual_ldo needs an inter-LDO rail-handoff primitive (probed — different topology, no
   dense edge, separate follow-on).
2. **Polish**: subsystem-box scoping for added parts (the "led" auto-subsystem box
   overlaps the IC); IC-pin label-over-pin-text; same_net_power_symbol_overlap.
3. **Generalize**: auto-pick per net (single decap fan-out vs multi-decap rail vs
   twin-pullup); auto-assign appendage regions; run on other corpus fixtures.
4. four_sided synthetic (16 pins + 6 appendages / 15mm, adversarially tight) — the
   gold spreads to corners; bounded follow-on, low priority.
5. Eventually: wire the constructive pipeline in as sch_gd's intra-cluster
   replacement (keep sch_gd's grouping + hierarchy + detectors-as-gates).

## How to run (from kicad_mcp/ with its venv)
```
cd ~/SilkRoute/kicad_mcp && .venv/bin/python - <<'PY'
import sys; sys.path.insert(0, '../experiments/greenfield_sch')
from harness import measure, electrical
from motifs import twin_pullup, indicator_chain, snap_parts_to_grid  # etc.
from placer import place_perimeter
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.ir import Geometry
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch_gd.serialize import serialize
spec=golden.load_spec('bq25622_charger'); ls=spec.get('_lib_symbols',{})
circ=parse_spec(spec,strict=False); cat=_catalog_for(circ, ls)
parts={p.ref:p for p in circ.parts}; snap_parts_to_grid(parts)
geom=Geometry(sheet='/')
for r in parts: geom.part_poses[r]=(tuple(parts[r].at_mm), parts[r].rotation_deg)
# ... call motifs / place_perimeter ...
KW=dict(paper='A4', center_on_page=True, relocate_crossing_stubs=True, horizontal_fields=True)
# write serialize(geom,parts,cat,**KW); then measure() + electrical(); READ the PNG
PY
```

## Best reference renders (open these to see what "good" looks like)
- `*-TWINPU-bq/` — twin I2C pull-up, clean (the conventional pair).
- `*-INDIC2-*/` — status indicator, clean.
- `*-PLACER-bq-3decap/` — well-separated decaps, fully clean (lex 0,0).
- `*-RADLBL-bq-i2c/` — fan-out decaps + rail labels (named rails as labels).
- `*-FLOORPLAN-bq/` — 2D floorplan w/ label relocation (SUPERSEDED — force-wire now).
