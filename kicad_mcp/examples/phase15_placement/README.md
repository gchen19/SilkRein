# Phase 15 — placement for routability (cascade vs global)

These examples show the **placement-strategy seam** added in Phase 15 slice 5:
the *same* circuit spec is floorplanned two ways via **one public-API
parameter**, then routed with Freerouting. The `"global"` strategy (force-directed
global placement + self-tuning adaptive clearance + the slice-5c routing-margin
band) routes **clean and much shorter** than the deterministic `"cascade"`.

## The public API

```python
from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.pcb.board_placer import placer_config
import json

spec = json.load(open("crossbar.spec.json"))

# deterministic constructive cascade — the always-clean default
build_pcb(spec, "crossbar_cascade.kicad_pcb", place_board=True,
          placer=placer_config("cascade"))

# force-directed global placement + adaptive clearance (Phase 15)
build_pcb(spec, "crossbar_global.kicad_pcb", place_board=True,
          placer=placer_config("global"))
```

From the MCP tools it is just a string: `build_pcb(spec, out, place_board=True,
placement="global")` — and the same `placement="cascade"|"global"` on
`build_project(...)` and `place_board(...)`. Every default is byte-identical to
pre-slice-5 (`placement="cascade"` / `placer=None` ⇒ the historical path).

> ⚠ `build_pcb` emits only the `.kicad_pcb`. DRC and the router read net-class
> clearances from the sibling `.kicad_pro`, so route a board that has one next to
> it (`build_project` writes it for free; these examples emit it before routing).

## Results

Freerouting ×3 median; `dirty` = clearance violations + unconnected nets.

| board | parts | strategy | dirty | vias | routed length | vs cascade |
|---|---:|---|---:|---:|---:|---|
| buck | 8 | cascade | 0 | 0 | 125 mm | — |
| buck | 8 | **global** | **0** | 2 | **103 mm** | **−18 %** |
| crossbar | 13 | cascade | 0 | 2 | 170 mm | — |
| crossbar | 13 | **global** | **0** | **0** | **72 mm** | **−58 %, no vias** |

Both boards stay fab-clean (dirty 0) either way; `global` is *strictly* better —
shorter, and on `crossbar` it routes the whole board on a single layer (0 vias)
where the cascade's two-column floorplan forced a bottom-layer crossing + 2 vias.

**Headline (real 47-part board):** on the `solar_charger` `mcu_touch_display`
subset, `global` routes **clean (dirty 0) at −36 % wirelength** vs the cascade
(the slice-5c margin band turns its last unconnected net clean). That board isn't
self-contained, so it isn't committed here — see
`design/phase15_slice5_integration.md`.

## Renders

Every render is produced by `render_pcb(..., crop=True)`, which trims to the
**board outline** (`Edge.Cuts`) so the board is centered and fills the frame —
no A4 page whitespace, no corner placement. Per board × strategy:

- `<board>_<strategy>_placed.png` — the floorplan (pads + ref-designators), the
  placement difference between the two strategies.
- `<board>_<strategy>_routed.png` — the routed board as built (all copper).
- `<board>_<strategy>_routed_F_Cu.png` — **top copper only**.
- `<board>_<strategy>_routed_B_Cu.png` — **bottom copper only**.

The per-layer views make the via story explicit: `crossbar_global_routed_B_Cu.png`
is **empty** (the whole board routes on the top layer — 0 vias), while
`crossbar_cascade_routed_B_Cu.png` shows the single diagonal crossing trace + 2
vias the two-column cascade floorplan forced onto the back.

## Files

- `<board>.spec.json` — the self-contained circuit spec (catalog footprints only,
  so `build_pcb` reproduces the boards with no external libraries).
- `<board>_cascade.kicad_pcb` / `<board>_global.kicad_pcb` — the placed boards,
  emitted through the public API above (regenerate them from the spec).

These centered, per-layer views come straight from `render_pcb` (the renders here
were generated at `dpi=900`, since these boards are small):

```python
from kicad_mcp import rendering
# board centered + filling the frame, one PNG per copper layer
rendering.render_pcb("crossbar_global.routed.kicad_pcb", "crossbar_global_routed.png",
                     dpi=900, crop=True, per_layer=True)
# -> crossbar_global_routed.png (composite) + _routed_F_Cu.png + _routed_B_Cu.png
```

(or the MCP `render_pcb` tool with `crop=True, per_layer=True`). Regenerate the
boards end-to-end (place → route) with `scratch/_slice5_examples.py` (needs the
Freerouting env from the slice-5 doc).
