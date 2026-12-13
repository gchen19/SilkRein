# Phase 4d resolver-dedup + remaining bbox edges — next kickoff

Continuing from the bbox-correctness session ([[project-phase-4d-bbox-correctness]],
commits `95e1b33` → `a2389b9`). Every obstacle bbox in the audit pool now
accurately wraps its KiCad-rendered glyph — verified across label / global_label
/ pin_text / power_symbol / free_text / body (rectangle, polyline, arc, circle,
extends) at all 4 rotations × 2 justifications via `/tmp/label_sandbox/`.

The bboxes are CORRECT. The visible problems that remain are at the
**resolver / placement** layer, not the bbox-math layer.

## Two concrete failures to fix

### Failure 1 — net labels stack on top of each other (Conn_01x24)

User screenshot: 24-pin connector with ~12 net labels (Net-(C30-Pad1),
Net-(C33-Pad1), DISPLAY_..., RESE, +V0_Display, FREVGH, Net-(C54-Pad1),
+VSYS, …) all at the same X column right next to the connector pins. The
labels OVERLAP each other vertically — they're crammed into a ~25 mm
vertical strip with no spreading.

The bboxes ARE accurate now (each one wraps its own glyph correctly), but
the **dedup / spread resolver in `annotation_collisions.py` isn't using
them to push labels apart**. Same problem identified in the older
"boundary-strategy" memo: this is a packing problem the resolver can't
solve with the current placement.

**Root cause direction:** the per-net emission path puts every label's
stub_end on the connector's pin-X column. The resolver tries rotations
and small outward shifts but can't move labels along the connector's
pin-axis (Y) without breaking the bond. **Slice 4** from the old
strategy plan — "per-pin label-stub emit with variable stub length /
stagger" — is the right intervention.

Two viable approaches, in order of risk:

**(a) Stub-length stagger** — extend each label's stub by a per-pin
amount so the label anchors land at different X. The connector's Y
positions stay fixed; the labels just get pushed further left at
alternating Y rows so they don't pile at one X. This was attempted in
the bbox-correctness session and abandoned because the bboxes were
wrong; might work now.

**(b) Y-axis label shifts along same-net wires** — for nets where the
wire has slack, allow the resolver to slide the label along the wire
axis (perpendicular to the connector pin direction) to find a gap.
The new `_outward_from_wire_interior` helper already detects when a
label sits on a wire interior; extend it to handle endpoint labels
that are blocked by stacking.

### Failure 2 — `TPS25810_CHG_HI_EN`-class labels still extend past bbox right

User screenshot: two horizontal labels reading `TPS25810_CHG_EN` and
`TPS25810_CHG_HI_EN`. The orange bbox covers MOST of the text but the
"_EN" suffix appears to extend slightly past the bbox right edge — maybe
1-2 mm short.

Possible causes (in order of likelihood):

1. **Char-width ratio still slightly low** for wide-glyph chars like
   `H`, `_`, capital letters. The 0.85 ratio was measured on
   "ROT0_LABEL_TEST" which has mixed widths; KiCad's stroke-font may
   have higher per-char widths for ALL-CAPS strings with underscores.
   Measure `TPS25810_CHG_HI_EN` rendered width vs computed.

2. **Plain-label internal padding** — KiCad may render a small margin
   between text glyphs and the bbox edge that I haven't accounted for.
   Add an empirical 0.5 mm right-side padding.

3. **Sandbox didn't include this string** — re-measure with a
   sandbox of EXACTLY the failing strings (`TPS25810_CHG_EN`,
   `TPS25810_CHG_HI_EN`, `DISPLAY_SPI_DATA`, etc.).

## Where to look

- `kicad_mcp/authoring/sch/annotation_collisions.py` — `resolve_annotation_collisions`
  is the dedup/rotation/shift entry point. `_try_outward_shifts` only
  moves labels along their bonded-wire axis (no perpendicular sliding).
- `kicad_mcp/authoring/sch_writer.py` — per-net emission loop at line
  ~1370. `_label_clear_endpoint` chooses the initial stub endpoint;
  could implement stub-length stagger here.
- `kicad_mcp/authoring/sch/text_layout.py:annotation_text_bbox` — the
  0.85 char-ratio + cap=1.0×h asymmetric split. Adjust the ratio + add
  trailing padding if Failure 2 is a width issue.

## Workflow

After every change:

1. `PYTHONPATH=kicad_mcp python3 -m pytest -q kicad_mcp/tests/test_obstacle_pool.py kicad_mcp/tests/test_trace_tighten_annotation_dedup.py kicad_mcp/tests/test_keepout_annotation.py` — must stay 45 passed.

2. `PYTHONPATH=kicad_mcp python3 scripts/two_phase_render.py --mode phase_b --debug-overlay --label slice_$(date +%Y%m%d-%H%M%S)` — datetime-stamped per CLAUDE.md rules.

3. Open `subsystem_0.overlay.png` and `subsystem_1.overlay.png`, look at:
   - **Conn_01x24 area on subsystem_0** (around world 30.48, 139.70) — check whether the net-label cluster spreads.
   - **TPS25810 horizontal labels** (subsystem_0 right side near MCU) — check whether the bbox now covers `_EN`.

4. Audit numbers: `inside_body`, `label×pin_text`, `label×label` should not regress beyond pre-session values. `inside_body=0` is the user's hard target.

## Sandbox artifacts to extend

- `/tmp/label_sandbox/glabel_all.kicad_sch` — 8-label 4×2 rotation/justify matrix.
  Add long-text variants (`TPS25810_CHG_HI_EN_LONG`) to stress char-width.
- `/tmp/label_sandbox/components.kicad_sch` — 16 component types.
  Most parts checked; transistor body bbox still missing because the
  emitter doesn't embed `(extends "parent")` lib_symbols (task #17 sub).

## What NOT to do

- **Don't keep adjusting bbox math.** The sandbox audit covered every
  obstacle kind; the bboxes are accurate. The next layer of work is at
  the resolver / placement level.

- **Don't add more resolver passes.** Same lesson as the old keepout-tighten
  memo ([[project-phase-4c-keepout-tighten-in-progress]]) — the user
  explicitly called out that pattern as a failure mode. Re-think the
  emit topology instead (Slice 4: per-pin stub emit with stagger).

- **Don't break the 45-test contract.** It's the byte-canary that keeps
  voltage_divider and mcu_touch_display deterministic across these
  changes.

## Open task tail (carried from this session)

- Task #17: emitter doesn't embed `(extends "parent")` lib_symbol for
  derived symbols (2N7002 → Q_NMOS_GSD). 2N7002 still has no body bbox
  in the audit. Fix in `SymbolCatalog.ensure()` — when a symbol has an
  `(extends "parent")` clause, also load and embed the parent.

## Memory pointers

- [[project-phase-4d-bbox-correctness]] — this session's work
- [[project-phase-4d-obstacle-pool-shipped]] — the pool architecture
- [[project-phase-4d-slices-1-3-shipped]] — superseded but historical
- [[project-phase-4d-boundary-strategy]] — superseded but historical
- [[project-phase-4c-keepout-tighten-in-progress]] — older session's
  failed attempts at resolver tightening; cautionary tale
- [[project-renders-scratchpad]] — datetime-stamping convention
- [[feedback-render-and-eyeball]] — must visually inspect, not just audit
