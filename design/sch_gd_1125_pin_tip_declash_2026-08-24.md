# SR-1125 — the held-out emit breaks connectivity: two invisible net defects (2026-08-24)

Issue SR-1125 (`priority:high`). Found by the SR-1099 held-out re-baseline: sonde_u
SHORTS a decap node to ground, interf_u ORPHANS a crystal load cap, kit splits
one net — all with ERC at 0 (sonde_u) and every legibility detector quiet.

## The two mechanisms

Both are things KiCad's netlister honours that no drawn geometry betrays:

1. **Coincident foreign pin tips (a MERGE).** Two parts' pin tips on one
   coordinate are an electrical contact — it is the idiom that grounds a pin
   by dropping a glyph on it. When the two pins carry different nets the
   nets fuse, with no wire, label or glyph on the sheet. sonde_u stacked C4
   exactly one `Device:C` length (7.62 mm) above C5, so C4.1 (the 100 pF
   filter node) sat on C5.2 (GND). The SR-271 fuse model colours only anchors
   that touch a SEGMENT; two bare tips carry none, and its give-up-to-label
   repair could not help anyway — a label does not un-touch two pins.
2. **A wire across an own-net pin tip mid-span (a SPLIT).** KiCad bonds a pin
   only at a wire ENDPOINT (or a junction); a wire drawn straight over a tip
   passes it by. interf_u's crystal-node template wire ran
   (60.96,127)→(76.2,127) across C2.1 at (73.66,127) and kicad-cli emitted
   C2.1 as a 1-pin net. `_repair_floating_pins` models a mid-span tap as
   connected, so its safety net never fires.

## The fix (rescued WIP `4bef3821`, verified from scratch this session)

* `glue._coincident_foreign_pin_tips` + `_declash_nudge` + a **final-frame
  re-entry** of `_run_once` (`_declash_seed`, ≤ 6 rounds): the smaller
  non-frozen owner is pushed one grid cell along the axis that already
  separates the pair, and the pipeline re-runs so the repair is a placement
  fact every later pass sees. Measured on the final frame on purpose —
  placement stacks pins transiently and later passes unstack them.
* `routing.split_wires_at_own_pin_tips`: split the wire at the tip so it
  becomes a shared endpoint of two collinear same-net segments. Runs before
  the fuse gate so the gate models the geometry that serializes. Skips tips
  that are already an endpoint / carry their own label or glyph
  (opamp_summing's redundant NINV wire would otherwise churn a golden).
* Both are selection-neutral (`selection.py` passes
  `pin_tip_declash_gate=False` for candidate scoring, the terminal_fuse_gate
  pattern); a clean frame is byte-identical by construction.

## Measured

| board | main `76c25aa2` | this branch |
|---|---|---|
| sonde_u | ERC 0, **netlist 42/41**, lex (10,46,13,33), 46 s | ERC 0, **42/42 ok**, (10,45,12,34), 85 s |
| interf_u | **ERC 1, netlist False** (173/174), (5,182,29,64) | ERC **0**, **ok**, (4,182,29,64), 726 s |
| esp_prog | (0,6,0,42) ok | identical |
| bq25622_planes | (0,3,5,7) ok | identical |

`tests/test_pin_tip_declash.py` 12/12; smoke gate train GREEN (2010 passed,
88 affected files, 43 min). kit (9400 s) and tigard were not re-run here —
kit's split has the interf_u shape and should be confirmed by the next
held-out card (SR-1099).

Renders: `kicad_mcp/renders/schematic/2026-08-24/sonde_u_{main,wip}/`.

## What this does NOT fix — sonde_u's legibility

sonde_u is still (10,45,12,34). The residue is structural, not a lever gap:
the spec's `_lib_symbols` are DIP-ordered 14-pin boxes extracted from the
PCB, so the 74LS125's 1Y/2Y exit LEFT while 3A/4A enter RIGHT — no placement
of a single box yields left→right flow. A human redraws it as four gate
units. Measured control: an LLM hand placement of all 25 parts (DB25 rot 180
→ 100 Ω → buffer → RC → DB9) through the only path that honours spec
positions, `build_project(engine="legacy", honor_spec_positions=True)`, was
netlist-correct but scored **(22,129,91,76)** — the legacy path drew zero
wires and labelled every pin on an A2 sheet. The gap is a drawing surface
(SR-693), not a better placer.
