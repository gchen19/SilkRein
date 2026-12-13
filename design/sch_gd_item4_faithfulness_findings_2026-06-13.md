# Item ④ — four_sided geometry↔artifact faithfulness: findings + fix plan (2026-06-13)

**Scope:** diagnose the strict xfail
`test_sch_gd_scaffold.py::test_emitted_segments_faithful_to_artifact[four_sided_chip]`.
`emitted_segments(geometry)` (the in-memory surface the faithful gate measures)
counts **37** drawn segments; the serialized artifact counts **36**.
Investigation only — no product code touched.

Repro/diff scripts: `kicad_mcp/scratch/item4_repro.py`,
`kicad_mcp/scratch/item4_offline_diff.py`, `kicad_mcp/scratch/item4_origin.py`.

---

## 1. Reproduced counts

```
match=False  n_geom=37  n_file=36
```

Confirmed exactly as the kickoff described (geom 37 vs file 36).

The geometry frame and the file frame differ by a **rigid translation of
(-1.27, +1.27)** — `serialize_to_file` defaults `center_on_page=True`
(`serialize.py:1317`), so the file is re-framed onto the A4 page. The test
serializes WITH that default. Translation is rigid → does not change the count;
the count divergence is real geometry, not framing noise.

---

## 2. The diverging segments (coords, net)

After aligning the two frames, the divergence is confined to **two nets, IO1 and
IO2** (the two GPIO nets routed through the R1/R2 pullups). Coordinates below are
in the **geometry frame** (raw `geometry.wires`), with the off-grid axis flagged.

### IO1 — the +1 segment (this is the entire 37→36 drop)

`geometry.wires` for IO1 (4 drawn segments):

| a | b | len | note |
|---|---|---|---|
| (123.43, 110.49) | (138.43, 110.49) | 15.00 | escape, x off-grid |
| (123.43, 135.89) | (140.97, 135.89) | 17.54 | escape, x off-grid |
| (123.43, 110.49) | (123.43, 135.89) | 25.40 | vertical at off-grid x |
| **(123.43, 135.89)** | **(123.19, 135.89)** | **0.240** | **the fragment** |

`123.19 = 97 × 1.27` (on-grid); `123.43` is off-grid by **0.24 mm**.
The 0.24 mm fragment is a micro-jog bridging the off-grid escape column
(x=123.43) back to the on-grid label/junction node (x=123.19).

In the **file**, IO1 has only **3** segments: `snap_wires` quantizes both
endpoints of the 0.24 mm jog to x=123.19 → the jog becomes **zero-length** →
`parse_wire_segments` drops it (it discards degenerate segments).
**Snap-simulation confirmed: IO1 4 → 3 after snap; this is the whole count drop.**

### IO2 — coordinate normalization only (count unchanged, 3→3 → +0)

| a | b | len | file equivalent |
|---|---|---|---|
| (146.05, 110.49) | (156.845, 110.49) | 10.795 | → 10.16 |
| (156.845, 110.49) | (156.845, 125.73) | 15.24 | (x snaps 156.845→157.48) |
| (156.845, 125.73) | (167.64, 125.73) | 10.795 | → 11.43 |

`156.845` is off-grid by a **half-grid (0.635 mm)**. `snap_wires` moves it to
157.48, re-splitting the two horizontals from **10.795/10.795 into 10.16/11.43**
— exactly the "10.79 vs 10.16/11.43" the kickoff names. **No count change** (all
3 stay nonzero), so IO2 is cosmetic drift, not the xfail driver.

**Net:** the xfail is driven SOLELY by the **IO1 0.24 mm fragment**. IO2 is a
second, independent off-grid symptom with no count impact (but the same root
mechanism).

---

## 3. Root cause

Two distinct off-grid sources feed `geometry.wires`, and **`route_nets` never
snaps router output to the connection grid** (`routing.py:397`,
`out.wires.append(WireSeg(a=r.points[j], b=r.points[j+1], …))` — points are
appended verbatim). The 1.27 mm snap happens ONLY at file-emit time
(`serialize.py:1276-1283`, `snap_wires=True`), so the in-memory geometry the
faithful gate reads is the UN-snapped source and the file is the snapped result.

- **IO2 (half-grid):** the 2-bend detour channel in `_candidates`
  (`routing.py:90-91`) uses the **midpoint** of the two endpoints
  (`mx = (a[0]+b[0])/2.0`). When the endpoints are an ODD number of grid units
  apart, the midpoint lands on a half-grid → x=156.845. That column propagates
  into `geometry.wires` unmodified.
- **IO1 (0.24 mm + the fragment):** the escape column x=123.43 is a small
  lead-gap/clamp-derived offset (NOT a clean half-grid; 0.24/1.27 ≈ 0.19), and a
  0.24 mm horizontal jog is emitted to reconnect it to the on-grid node at
  x=123.19. Snap collapses that jog to zero.

**Part anchors are NOT the cause.** All 7 part anchors are on-grid
(`item4_origin.out`): U1 (142.24, 102.87) = 112×1.27 / 81×1.27, etc.
`offgrid_connectivity_points` reports ONLY the IO1/IO2 wire endpoints as
off-grid — nothing from `parse_spec` / placement anchors.

### Bisect correction (important)

The kickoff attributes this to "PR SR-53's t5a `pcb_writer`/`parse_spec`-adjacent
changes." That is **imprecise and partly wrong**:

- PR SR-53's `pcb_writer.py` diff (15944e8→fe540e8) is entirely in **PCB pour /
  outline** code (`_axis_corridor`, `_straight_cut_outlines`, `_bay_outlines_at`,
  `_slot_outlines`, `_emit_pour_specs`). It does **not** touch `parse_spec`,
  `default_symbol_for`, `PartSpec`, or any anchor/grid logic the sch_gd geometry
  pipeline consumes. parse_spec produces only on-grid anchors here (verified).
- The merge commit `34bf6cb` that the bisect landed on merged **PR SR-49**
  (`fe540e8`) too — which DID rework the sch_gd geometry layer heavily
  (`routing.py` −402, `placement.py` +298, `port_label.py`, `wire_cleanup.py`,
  `serialize.py` +89). The 35→37 flip came from **that routing/placement
  rework** shifting the IO escapes onto the off-grid midpoint channel +
  lead-gap jog — not from the PCB pour code.

So "fix at source" means the **router / escape geometry**, not parse_spec.

---

## 4. Fix plan

### Option A — snap router output on-grid at the geometry source (RECOMMENDED)

Snap free wire corners to the 1.27 mm grid when `WireSeg`s are created in
`route_nets` (and the sibling appenders `routing.py:606/715/795`,
`glue.py:967`) — exactly the rule `serialize`'s `snap_wires` already applies,
but applied to the in-memory geometry so geometry == file. Mirror
`_snap_endpoint`'s pin-tip exemption so a wire never shears off an off-grid pin
(none here — all IO pins are on-grid).

- **Effect on the gate:** the 0.24 mm IO1 jog collapses to zero in-memory too,
  IO2's channel snaps to 157.48 in-memory too → `emitted_segments` reproduces
  the file's 36 → **xfail flips green, delete the xfail marker**.
- **Cleanest because:** it removes the off-grid geometry at its origin (the gate
  surface and the artifact become genuinely identical, not reconciled after the
  fact), and it makes `offgrid_connectivity_points` empty for the in-memory
  geometry, not just the file. It also fixes the IO2 10.795-split cosmetics
  in-memory.
- **Blast radius — MODERATE, corpus-wide.** `snap_wires` already runs at emit,
  so the ARTIFACT (and every emit/selection golden, which are taken off the
  serialized file) is **byte-unchanged** for fixtures where snap is a no-op or
  already idempotent. BUT moving the snap earlier means any in-memory consumer
  that reads `geometry.wires` BEFORE serialize (scorers, the crossing term,
  wire-hygiene detectors, the registry selector's lex) now sees snapped coords.
  On four_sided that REMOVES the phantom 0.24 mm segment and the half-grid IO2
  column from those in-memory measurements — which can shift a lex tuple and
  therefore a lever SELECTION (locked by `test_registry_selects_recorded_combo`,
  so a pick change FAILS loudly rather than drifting silently). **Requires:** a
  full registry sweep + selection-golden regen if any pick moves, and a render
  review of four_sided (the IO1/IO2 escapes redraw slightly). Run the faithful
  param + golden_harness FIRST after the change (the kickoff's own post-sync
  rule).

### Option B — normalize the in-memory geometry the way serialize does, INSIDE the gate only

Have `emitted_segments` (or `segments_match_file`) apply the same
`snap_wires`/zero-length-drop normalization before counting, so the gate
measures the snapped segment set without changing what the pipeline stores.

- **Effect:** xfail flips green; nothing else in the pipeline sees a different
  number.
- **Blast radius — MINIMAL.** Touches only `wire_hygiene.py` (the gate helper).
  No selection/golden/scorer impact, no render change. Cheapest, safest, fastest.
- **Downside:** it papers over the real defect. The off-grid 0.24 mm jog + the
  half-grid IO2 column STILL EXIST in `geometry.wires`, so every OTHER in-memory
  consumer (scorers, crossing term, the other wire-hygiene detectors) keeps
  reading the off-grid geometry. The faithfulness invariant becomes "the gate
  reconciles itself to the file" rather than "the gate sees what ships" — which
  is exactly the property the test docstring claims to enforce. It also leaves
  the cosmetic 0.24 mm jog + half-grid kink in the rendered escape (a real, if
  tiny, legibility nit the user could see).

### Recommendation

**Option A** is the correct fix (it deletes the defect, not just the symptom)
**but** it must be done as its **own slice with golden/render discipline** — it
moves in-memory geometry corpus-wide and can shift selections. If the goal is
narrowly to flip this one strict xfail green with zero selection risk this
session, **Option B** is the safe stopgap; file Option A as the durable
follow-up. Given the kickoff's stated bar ("the gate sees what ships" as an
ENFORCED property), A is the faithful answer — B technically satisfies the test
while weakening the very invariant it guards.

A pragmatic hybrid: ship **A scoped to `route_nets`** (snap router-produced free
corners on-grid, pin-tips exempt) as the source fix, since the off-grid coords
are 100% router-channel/lead-gap artifacts and snapping them is what serialize
already does to the artifact — the artifact is unaffected, only the in-memory
surface converges to it.

---

## 5. Confidence

**HIGH** on the mechanism and the diverging segments:
- Counts reproduced (37/36) by the exact test path.
- Frame-aligned diff isolates the divergence to IO1 (+1) and IO2 (cosmetic).
- Snap simulation proves IO1 4→3 under the serializer's own `_snap` is the whole
  count drop; IO2 stays 4/3→3.
- `offgrid_connectivity_points` + on-grid part anchors prove the source is router
  geometry (midpoint channel `routing.py:90` + a lead-gap jog), NOT parse_spec.

**HIGH** that the bisect's "parse_spec/pcb_writer" attribution is wrong — PR SR-53's
pcb_writer diff is pour-only; the geometry shift rode in on PR SR-49's
routing/placement rework via the same merge commit. (Not independently
re-bisected commit-by-commit — based on reading both parents' diffs of
`34bf6cb`; HIGH on "not parse_spec", MEDIUM on "specifically PR SR-49's routing
rework" without a per-commit bisect.)

**Blast radius** estimate for Option A is reasoned from the architecture (the
selector lex reads in-memory geometry; the slice-6 lock turns any pick drift
into a hard failure), not measured by a full sweep this session.
