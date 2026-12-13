# Phase C kickoff — decap local-power-hop → direct wire (Finding C)

**Date:** 2026-06-03 · **Branch:** `sch-gd-placement-wip` (worktree `~/sch-gd-review`)
**Source:** Phase B human-review Finding C (`design/phase_b_human_review_findings_2026-06-03.md`).
Investigation complete; this is the implementation kickoff. Prereq context: Finding A landed
(`fb6f5d9` net-aware collinear gate + `ce0d4a6` orient gate fix on `sch-gd-orientation`); Finding
B.1 DEFERRED (the synthetic-net was load-bearing — see that doc + memory).

## The defect (rendered + measured)

A decoupling cap should read as "this cap decouples THIS power pin": sit adjacent to one IC power
pin with a **short direct wire** cap→pin, plus a **feeder power glyph** outboard for the global rail.

- **four_sided_chip** (QFN16, VCC pins 3/6/10/15, GND 2/7/11/14, decaps C1–C4): our default emits
  **`VCC: 10 glyphs, GND: 8 glyphs, ZERO rail wires`** — every cap (and R1/R2) gets its OWN floating
  VCC + GND glyph; nothing wires to the IC. Reads as a scatter of disconnected caps.
- **GOLD** four_sided: each cap is adjacent to one IC side, **direct-wired to that side's power pin**,
  with the VCC glyph outboard (away from the IC). 7 VCC glyphs / 5 GND / 37 wires — a *mix* of direct
  cap↔pin wires and rail glyphs, NOT one-feeder-per-net.
- **mcu_quad_decoupling**: partially railed already (`VDD: 9 glyphs + 7 rail wires`).
- Renders: `kicad_mcp/renders/phaseC-finding-c-decap-20260603/four_sided_chip_{ours,gold}.png`.

## Root cause (pinned)

`glue._rail_power_net` only draws a direct wire when a power-net pin-group is **exactly 2 pins on
distinct parts** (`glue.py:1028`). Grouping is **single-linkage** `_cluster_local(power_pins,
_RAIL_MERGE_MM=18.0)` (`glue.py:150,157`). On a QFN the 4 IC VCC pins + 4 cap pins are all within
18 mm, so single-linkage **chains them into ONE mega-group** (>2 pins) → no railing → the fallback
emits a per-pin power glyph for every pin (`_add_symbol` at `glue.py:1072`). mcu's VDD pins are
spread along a 33-pin connector, so some cap↔pin pairs stay isolated 2-groups → 7 rails.

## Orientation does NOT fix it (measured)

The `sch-gd-orientation` lever (`connection_aware_orient=True`) re-orients/repositions the caps
(axis ⊥ wire, hugging the edge) but the rail-wire counts are **identical** with the lever on vs off
(four_sided `0` both ways; mcu `7` both ways). Orientation is *complementary* — it places the cap
adjacent so a short wire is *possible* — but the wire-vs-glyph decision is a separate routing change.
So Finding C needs an explicit fix in the default pipeline.

## The fix: a decap local-power-hop

For each **decoupling cap** (small 2-pin, one pad on a power/ground net, the other on the
complementary rail) whose power pad has a **nearby same-net IC power pin**: draw a short direct WIRE
cap-pad→nearest-IC-pin (router-clean, obstacle-aware), and **suppress that cap's own power glyph for
that net** (it is now fed through the IC pin / the rail). Keep ONE feeder glyph per rail region so
ERC still has a `power_out` driver (PWR_FLAG) and the net stays driven.

This is a NEW branch in `_rail_power_net` (or a pass right after it), independent of the
2-pin-group rail: it fires per-cap inside a larger mega-group, which the group-rail can't.

## Risks / lessons (read before coding)

- ⚠ **This is the net-keyed power-routing area that destabilized Finding B.1.** Changing how caps
  connect shifts `_place_power_keepout` occupancy, the lever-selector's honest-area/xnet scoring, and
  ERC driver coverage. Gate every change on the SERIALIZED production score + `kicad-cli erc`, and
  keep it **default-off byte-identical** until proven (mirror the orient lever / Finding A pattern).
- ⚠ **ERC `power_pin_not_driven`**: every power net needs a `power_out` pin (PWR_FLAG). If you delete
  a cap's glyph, ensure the rail still has a driver. Test `test_corpus_erc.py` is the gate.
- ⚠ **Don't draw a wire that rakes the IC pin column** (the `wire_over_pin_stub` LETHAL invariant) —
  the hop must approach the IC power pin from outside the pin band, like the gold layout.
- The hop wire should be SHORT (cap adjacent to its pin); pair with the orientation lever so the
  cap's supply pad already faces the pin (avoids a long detour / body crossing).

## Suggested slices

1. **Detector/metric first** (mirror Finding A): a measure of "decap connected via floating glyph vs
   direct wire" + a gold-vs-ours gate, so the fix is provable and can't regress. Gold four_sided is
   the bar (4 caps direct-wired).
2. **Local-hop routing** (opt-in lever, default-off byte-identical): the per-cap hop in
   `_rail_power_net`; verify four_sided rail_wires 0→4, ERC clean, no `wire_over_pin_stub`, render.
3. **Glyph suppression + feeder**: one feeder glyph per rail region; ERC-driven; render-clean.
4. **Promote** once gold-clean on four_sided + mcu and no corpus regression; coordinate with
   `sch-gd-orientation` (cap adjacency makes the hop short).

## Verification commands

- Connection census: `run_on_spec` → count `power_symbols` per net vs `geometry.wires` on power nets
  (script in this session's `/tmp/_investigate_decap_connect_20260603.py`).
- Render: serialize + `render_schematic` (date-stamp the folder).
- Gates: `test_corpus_erc.py`, `test_sch_gd_scorecard.py`, EXP-D (`test_sch_gd_scaffold.py`).
