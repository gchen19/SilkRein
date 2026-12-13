# Phase B / F2 — different-net stub crossings → 0 (slice 2: PARTIAL, mechanism landed)

**Date:** 2026-06-03 · **Branch:** `sch-gd-placement-wip` (worktree `~/sch-gd-review`)
**Status:** SLICE 2 IMPLEMENTED (`serialize._relocate_crossing_stubs`). mcu 3→1
(2 of 3 cleared); crystal_rotated 1→1. Two boxed-in residuals remain — see
"Slice 2 outcome" at the bottom. The design below is what was built.

## What F2 is (measured, Phase A + B probe)

Different-net wire crossings that the faithful gate now sees: **crystal_rotated = 1, mcu = 3**
(net-exact `wire_cross_different_net(emitted_segments)`; gold = 0). Junction-free, so no
electrical short — but genuine legibility defects (a crossing reads as a possible connection).

**Decisive probe (Phase A):** every one of the 4 crossings has a **power STUB** as one partner —
`crystal_rotated`: XTAL2 wire × GND stub; `mcu`: nRESET×VDD-stub, nRESET×GND-stub, VDD×GND-stub.
**None is wire×wire.** So the crossings are produced by power-symbol stub placement, NOT by the
signal router or the lever selector → no lever-combo choice can remove them. The fix must live in
stub placement/routing.

## Why the obvious fix cascades (don't repeat)

`run_on_spec(power_avoid_wires=True)` (glue.py:1202) already adds routed wires + labels to the
power keepout so stubs avoid them. It is **opt-in and measured NET-NEGATIVE** (glue.py:1268): a
blunt keepout perturbs power anchors UPSTREAM, and the serializer's whole annotation pass then
re-computes and CASCADES (the recurring `mcu 0→1 HARD`). The same cascade is documented for every
"nudge power to yield" attempt (see `_joint_relocate_boxed_ics`, serialize.py:290 docstring).

## The cascade-free shape (recommended approach)

Mirror `_joint_relocate_boxed_ics` (serialize.py:290) — a **LAST-ACTOR** pass in the serializer,
so upstream power placement is untouched and the annotation pass stays single-pass:

1. After stubs are placed (and after `restub_dirty_power`), compute the net-exact different-net
   crossings on the FULL emitted segment set — reuse Phase A's
   `emitted_segments(geometry)` + `wire_cross_different_net`, but tag each segment with its source
   so you can identify the **stub** partner of each crossing (the probe in this session does
   exactly this: `kicad_mcp` worktree, see the F2 classification in the review).
2. For each crossing whose partner is a power stub, RE-ENUMERATE that one symbol's
   `_place_power_keepout` stub candidates (the same candidate set `_joint_relocate_boxed_ics` uses)
   against a FROZEN occupancy that now ALSO treats foreign-net wires as crossing obstacles, and
   accept the first candidate that (a) removes the crossing and (b) introduces no new collision /
   short / body crossing / different-net crossing. Move ONLY that symbol; never touch others.
3. If no candidate clears it, leave it (ratchet stays > 0 for that fixture) — never force a HARD.

Acceptance: `_WIRE_CROSS_CEIL` → `{}` (crystal_rotated 0, mcu 0); no HARD/lethal regression on any
fixture; render + eyeball crystal_rotated + mcu; full gate green. The net-exact detector is the
reliable gate (Phase A) — do NOT gate on `score_schematic._infer_wire_nets` (flaky on emitted
segments; the documented reason the earlier hard-0 was reverted).

## Fix points

- `serialize.py`: new last-actor `relocate_crossing_stubs(...)` near `_joint_relocate_boxed_ics`
  (290) and the `restub_dirty_power` call site; reuse `Occupancy` + `power_symbol_bbox` +
  `_pwr_stub_candidates`. Add `kind="wire"` foreign-net segments as crossing obstacles.
- `glue.py`: `_place_power_keepout` (218) is the upstream placer — leave it; the last-actor pass is
  cheaper and cascade-free. `power_avoid_wires` (1202) stays opt-in (don't default-on).
- Gate: tighten `tests/test_sch_gd_scaffold.py::_WIRE_CROSS_CEIL` to `{}` once green.

## Risk

Stub relocation can graze a different obstacle or move a glyph into an annotation side (the
cascade). The last-actor + frozen-occupancy + accept-only-if-no-new-collision shape is what keeps
it bounded; measure HARD on all 8 after, and keep each relocation gated.

---

## Slice 2 outcome (2026-06-03, implemented)

Built `serialize._relocate_crossing_stubs` exactly per the design above: a last-actor
pass that, for each power symbol whose stub interior-crosses a foreign-net wire,
re-enumerates `_pwr_stub_candidates` against a frozen `Occupancy` (bodies, other
glyphs/stubs, titles, pin tips, ALL routed wires) and accepts the closest candidate
clearing the full `_SEG_HARD` bar (which already includes foreign wires). It runs in
`serialize()` **before** the page-centering translate, so it mutates the CALLER's
geometry in place — otherwise the fix would land on the centering deep-copy and the
in-memory crossing metric / faithfulness tripwire (both read the caller's geometry)
would never see it. Gated by `relocate_crossing_stubs` (default OFF in `serialize()`
for byte-stable internal score passes; `serialize_to_file` turns it ON, mirroring
`center_on_page`).

**Result (no regression; HARD tier (0,0) unchanged; faithfulness OK on all):**
- mcu_quad_decoupling: xnet **3 → 1** (two of three crossings cleared); soft 14 → 11.
- crystal_rotated: xnet **1 → 1** (unchanged).
- all other fixtures: 0 (unchanged, byte-identical — relocate no-ops when nothing crosses).

**Two residuals remain — both BOXED-IN (no clear alternate stub position):**
- crystal_rotated: a load-cap GND stub (vertical at x≈148.6) crossing the XTAL wire
  bus inside the tight `_ROTATED` oscillator cluster. The XTAL2 leg's long right-side
  wrap (literal template geometry) is what the GND stub meets.
- mcu_quad_decoupling: the last decoupling-bank stub threading the nRESET/VDD hop,
  boxed by the four-cap bank.

Both are junction-free (no short) — legibility-only. Clearing them needs **re-placement**
(move the cap / open the bank / reroute the XTAL2 wrap), i.e. Phase C (cap coordination)
or Phase D (placement idioms) — NOT a stub move. Ratcheted at the post-relocate floor
(`_WIRE_CROSS_CEIL = {crystal_rotated:1, mcu_quad_decoupling:1}`); a future re-placement
slice drives them to 0 and tightens the ceiling.
