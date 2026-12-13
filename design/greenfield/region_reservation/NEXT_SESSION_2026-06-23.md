# Next session — implement region-reservation Slice 1

> **STATUS 2026-06-23 — Slice 1 DONE (uncommitted, worktree `~/SilkRoute-greenfield`).**
> `canvas.py` (`Canvas` + `sync_from_geom` + `free_band`) added; the three below-cluster consumers
> (cut-SW buck output fan, `_railanode_remote_anchor`, K1 free lane) routed through it. The cut-SW
> buck now records its rail output decaps and fans them in a `free_band` band BELOW the IC
> (`motifs._buck_cut_sw_cap_band`), tied to the rail by name. New toy `build_buck_cutsw.py`.
> **Result:** u3 +VSYS-bus `wire_through_foreign_pin` 5→0 (L1.1/C8.1 cleared) + `inter_net_wire_overlap`
> gone; u3 lethal 8→5, netlist-whole, unconn=1; u3 clutter tightened (over_pin 2→1, value 3→2).
> All floors green (erc 10/11, clutter, oracle), golden harness 18 pass/17 expected-missing-canon,
> all 13 toys netlist-whole, u3/u4/u5 eyeballed clean.
> **Key gotcha solved:** do NOT *consume* the buck out-caps from the decap plan — removing them
> re-slots the dense u3 spread and collides the +BATT decap C6 onto a GND glyph (net merge, all
> variants). Keep them in the decap list for lane accounting; the placers `skip_draw` them and the
> buck band draws them. The plan's cut-SW net fields are INVERTED (`sw_net`=rail/+VSYS,
> `vout_net`=external SW).
>
> **STATUS 2026-06-23 — Slice 2 STARTED (commit `fd49ab6`).** Added `Canvas.is_free` /
> `first_free` (the queries Slice 2/3 build on) + `motifs._place_net_label_clear` (orient a net
> label OUTWARD, slide it off any body via is_free). Routed the cut-SW SW-node label through it →
> u3 hard 6→5, soft 4→3 (`label_inside_body` + `label_over_pin_text` on the inductor cleared),
> clutter tightened (in_body 1→0, over_pin 1→0). All green.
> **IMPORTANT re-assessment:** the residual u3 LETHALS (`wire_through_body` ×2, `wire_through_foreign_pin`
> ×3, `wire_through_own_power_body` ×2) are NOT an occupancy step-out fix — they are STAIRCASE LEGS
> crossing sibling R bodies / GND glyphs because `place_single_edge_spread` packs the whole edge
> into ONE column of lanes (a leg from an outer appendage runs at its pin-Y straight through inner
> siblings whose ~5 mm bodies span that Y). Stepping a lane out makes the leg LONGER, not clearer.
> The real fix is **Slice 3** = up-front per-edge demand reservation → a 2-COLUMN appendage layout
> (give the saturated left edge room), using the `is_free`/`first_free` foundation now in place.
> This is the "fan the left side out properly" task. NEXT = Slice 3.
>
> **STATUS 2026-06-23 — Slice 3 DESIGNED, not implemented (see `SLICE3_DESIGN_2026-06-23.md`).**
> Diagnosis sharpened it past "2-column": u3's left edge is **3.75× oversubscribed** — 10
> appendages need ~76 mm of clean vertical room on a 20.3 mm pin span. That's a genuine **2D
> fan-out** (the long-standing "wired 2D spreader", greenfield `NEXT_SESSION_2026-06-18` #1), not a
> lane tweak. Verified that Slices 1–2 mechanisms cannot clear it (no clear Y near any pin; every
> left pin carries an appendage). Slice 3 = demand-estimate + saturation gate + `place_edge_fan`
> channel router on the is_free/first_free foundation. It is the "largest; optional" slice — a
> focused multi-iteration build with net-merge risk; gated to saturated edges so u2/u4/u5 + the
> byte-stable synthetics are untouched. Recommend building it as its own effort.
>
> **Slice 3 FIRST PASS attempted + reverted (commit `2e693d3` docs).** Built `place_edge_fan`
> (nested centre-deepest channel router) + saturation gate; it broke u3 netlist (shorts=5) via a
> pass-ordering interdependency — the fan spreads into the buck (SYS) + bootstrap (BTST) zones,
> which run AFTER the spread and land on top → merges; the buck band wants the spread first
> (circular). **Hard lesson: up-front per-edge RESERVATION is a prerequisite, not optional.** Order
> for the next build: (1) reserve every motif's region up front, (2) make each placer
> reservation-aware via `is_free`, (3) THEN wire the fan. Reverted to green Slice-2. Full writeup +
> revised algorithm in `SLICE3_DESIGN_2026-06-23.md`.

**Read first:** `SPEC_2026-06-22.md` (this dir). This file is the actionable kickoff.

## State (verified 2026-06-22)
- Worktree `~/SilkRoute-greenfield`, branch `greenfield-sch-motifs`,
  HEAD `6f92430`, **clean + synced to origin**.
- Machine: NO `python` on PATH. Use
  `~/SilkRoute-greenfield/kicad_mcp/.venv/bin/python`. Run from `kicad_mcp/`.
- All four solar clusters netlist-whole; `erc_floor` reports `complete: 10/11` (u2/u4/u5
  COMPLETE, u3 unconn=1 = J7's DNP). Golden harness 18 synthetic byte-identical (the 17
  "fails" are pre-existing missing-canon corpus env noise — expected).

## The task: Slice 1 = `free_band` allocator
Goal: the three passes that each grab "the open band below the cluster" — independently
recomputing `ymax` — go through ONE shared reservation, so they never collide. This is the
minimal fix that lands the **u3 buck-output decap fan** (the relayout the whole review round
was chasing) without the collision that broke the last attempt.

### Why the last attempt broke (don't repeat)
I tried having the cut-SW buck claim the +VSYS output decaps and fan them at a FIXED offset
`body_bottom + 7.62`. On the isolated `build_bq` toy it was netlist-whole, but on u3 it gave
**4 shorts**: that band is exactly where K1's free lane (J7) and the remote status-LED chains
also land, and they compute their Y from the live `ymax` while my fan used a fixed offset →
overlap. Reverted in `6f92430`. The fix is the shared allocator, not a different offset.

### Build it
1. **`Canvas` (new, ~80 lines).** Put it in `experiments/greenfield_sch/` (e.g. `canvas.py`)
   or inline in `auto.py`. Slice 1 needs only:
   - `occupied: list[Box]` + `reserved: list[Box]` (Box = `(x0,y0,x1,y1)`, geom-local mm).
   - `sync_from_geom(geom, parts, cat)` — ingest part-body bboxes (reuse
     `auto._placed_bodies`) + wire-segment boxes + label boxes.
   - `free_band(below_y, *, height, x_span)` — return the band whose top is `max(below_y,
     lowest reserved/occupied bottom)`; **reserve it** before returning so the next caller
     gets the band below it. This is today's `ymax`-chain made order-independent.
2. **Route the three below-cluster consumers through `free_band`** (all in `auto.py`):
   - K1 free lane — `auto.py:~1299` (`y_lane = ymax + 17.78`).
   - `_railanode_remote_anchor` — `auto.py:~772` (`y_lane = ymax + 10.16`).
   - the cut-SW buck output-cap fan — re-apply the reverted change (it's in commit `88eff93`'s
     diff / the STATUS doc), but get its row from `canvas.free_band(...)`. Recogniser edit:
     `auto.py` cut-SW branch `~447` (claim `_out_caps_on(rail_net)`); draw edit:
     `motifs.py buck_output_stage` cut-SW path (~1286, before `return head`).
3. Order matters only for who-gets-which-band; `free_band` makes it safe. Create the `Canvas`
   once in `auto_build` (alongside `geom`) and `sync_from_geom` before the first `free_band`
   call (after `_place_anchor`, before K1).

### Target / done-when
- u3: the +VSYS output decaps fan in a clean reserved band below the IC;
  `wire_through_foreign_pin` in the +VSYS bus → 0 (check via the diagnose dump pattern in the
  STATUS doc round-3 notes). All clusters netlist-whole; u3 unconn stays 1.
- Add a gold-free toy `build_buck_cutsw.py` (mirror `build_bootstrap_cap.py`) that self-asserts
  the cut-SW output fan is recognised + netlist-whole + 0 lethal.

### Verify (every change)
```
cd kicad_mcp
.venv/bin/python ../experiments/greenfield_sch/erc_floor.py        # netlist-whole, 10/11
.venv/bin/python ../experiments/greenfield_sch/clutter_floor.py
.venv/bin/python ../experiments/greenfield_sch/oracle_floor.py
.venv/bin/python -m pytest tests/test_golden_harness.py -q          # expect 18 pass / 17 missing-canon
# eyeball: render u3/u4/u5 at dpi=150 into renders/schematic/<date>/ (lex is BLIND to legibility)
```
- Golden byte-identity should HOLD: synthetics have ≤1 below-cluster consumer, so their
  `free_band` == today's `ymax` → unchanged bytes. If a synthetic's bytes move, the band math
  diverged from the old `ymax` for the 1-consumer case — fix that, don't re-baseline.
- ⚠ `auto_build_best` now runs `electrical` (kicad-cli) to verify netlist-whole per variant
  (commit `9e8b5c9`), so the clutter/oracle floors + toys are SLOWER than before. Run the
  golden harness + long things in the background.
- Floors are RATCHETS (debt may only shrink). The u3 clutter `value_overlap` is currently 3
  (re-baselined for the exit-label round); a clean buck fan may let you tighten it.

## Context: what shipped this session (don't redo)
Tier-2 legibility ladder + review rounds, all on this branch:
- E2 `pin_bridge` (u5 R6), E3 `bootstrap_cap` (u3 C4), E1 status-LED indicator placement
  (u3 D5/D6/R29/R30, incl. the remote-anchor lane + `led_rail_pin` polarity fix).
- Review round 2: exit-port labels for off-cluster IC pins (u5 CC1/CC2 etc.) + the
  **netlist-whole `auto_build_best`** fix (never choose a build whose nets merged); u4 output-cap
  bus fan; → u2/u4/u5 COMPLETE.
- Review round 3: u3 PG double-label dedup (`b0adff4`); buck-region diagnosed; this spec.
- R27 (u5) is NOT floating — it's the FAULT-indicator series-R whose LED (D4) is off-cluster.
- Memory: `project_cluster_erc_repair_20260622.md` has the full thread.

## After Slice 1
Slice 2 (`is_free` backs the edge lane placers — kills the residual u3 left-edge label/body
grazes by rejecting a lane that crosses L1) and Slice 3 (up-front demand reservation → 2-col
edge) are in the spec. Gate Slice 3 on whether 1–2 leave u3 legible enough — eyeball, don't
chase the lex.

## SESSION FINDINGS 2026-06-22 — render-review items triaged (no code landed; tree clean/green)
Investigated all four render-review items + Slice-3 readiness (4 parallel scoping agents). Each
hit a real blocker; baseline restored green (erc 10/11, golden 18-pass, clutter/oracle). Detail:

- **Item 1 (u2 EN) — ATTEMPTED, REVERTED.** Built an `is_free` guard on the SPURIOUS exit-port
  branch (`auto.py` ~1235; `canvas.sync_from_geom` before the ports loop; reject a candidate that
  hits a neighbour's `{body,wire,glyph}`). It WORKED visually — EN got its own clean lane off the
  C9/C10 fan (render `renders/schematic/2026-06-22/u2-en-{before,after}/`), ERC stayed whole,
  synthetics byte-identical. BUT it REGRESSED the u2 clutter ratchet `label_over_pin 0→1` — NOT on
  EN: moving EN changed a variant's lex, which FLIPPED `auto_build_best`'s selection, shifting the
  whole u2 layout so the **INACT** exit label (`TPS61235P_INACT`, the unmodified non-spurious path)
  landed on the INACT pin text. Two lessons: (a) the guard needs PIN-NAME-TEXT awareness (pin text
  isn't in the Canvas, so `is_free` slid EN onto it elsewhere in early tries too), and (b) ANY
  exit-label change perturbs measure-and-choose and can flip the chosen variant — the fix must be
  selection-stable. The original EN-into-decap was only AESTHETIC (clutter all-0), so trading it for
  a SOFT defect is a net gate regression. Reverted.

- **Item 3b (u4 C23) — VERIFIED NON-BUG; NO CHANGE.** The extraction is CORRECT: `Net-(C23-Pad1) =
  {C23.1, R13.2, U4.6=EN}`, C23.2=GND, value 0.1µF, and C23's own extracted purpose is *"0.1µF input
  filter on U4's enable pin."* The OUT (+3V0) decaps are the SEPARATE 22µF C21/C22. The user's
  "C23 should be on OUT" is contradicted by the data AND the part's role. ACTION: user to reconcile
  against the real schematic — likely a misremember; do NOT move C23 to OUT without new evidence.

- **Item 4 (u5 D4) — DONE (user: "build the placement now").** `cluster_assignments.json` put D4 on
  `cluster_u6`; it belongs on `cluster_u5` with its series-R R27 (chain `+3V0 → D4 → R27 →
  FAULT_N(U5.1)`; `cluster_u6` is built by no floor). Fixed the assignment, AND built the is_free
  drive-net routing that places it cleanly:
  - **Root cause of the 3 lethals:** the rail-anode took the LOCAL L-jog path; U5's right edge is
    packed so the clear column is far out (x≈216), and the horizontal leg from FAULT(U5.1) to it ran
    44.5 mm straight ACROSS the 3 pull-bank/decap fan-drop wires (`inter_net_wire_crossing`).
  - **Fix 1 (`auto.py _railanode_local_clear`):** also reject a local lane whose connecting leg
    crosses a foreign net's wire (reuses `motifs._segs_cross_existing`) → falls back to the REMOTE
    by-name bind (short stub + drive_net label at each end, no long wire). Lethals 3→0.
  - **Fix 2 (`auto.py auto_build_best`):** fold "status LED floats" INTO the hard term (a floating
    part IS a defect ≈ one hard) so a clean placement wins even when binding costs ONE cosmetic hard
    — while a placement that genuinely crowds (u3: +11 lethal) still loses on lethal. Eyeball-grounded.
  - **Residual:** the FAULT drive-label grazes the dense 100K pull-bank value (0.63 mm², one
    `label_over_annotation`) — the FAULT pin is boxed by its own IC body (inner sides) + the bank
    (outboard), so no clean stub direction exists without rerouting the bank (Slice-3 territory).
  - **Result:** D4 placed as the R27→D4→+3V0 indicator chain, netlist whole, **oracle u5 floating
    2→1** (R27 leaves the floater set too), erc whole, golden 18 byte-identical, all toys pass.
    Clutter u5 `value_overlap` re-baselined 5→6 (the one graze) — a documented tradeoff for the
    floating win. Render `renders/schematic/2026-06-22/u5-d4-placed-final/`.
  - NB the data fix lives in BOTH worktrees' `solar_charger/cluster_assignments.json` (the validate
    script HARDCODES `~/SilkRoute/solar_charger`, so the main worktree's copy must stay
    in sync for tests to read it). Consider making that path relative.

- **Item 3a (u4 OUT) — pin-crowding FIXED; wide-cluster remains.** The concrete defect was the
  EN-filter C23 (the ONLY control_cap corpus-wide) at gap 2.54 — its body sat in the ADJACENT
  OUT/RSEL pin leads (2× `body_over_foreign_pin` HARD) and its rail wire grazed the 0.1uF value.
  Fixed with `auto._control_cap_gap`: step the control-cap out until its body (UNION its pins — the
  scorer's extent reaches the pin row, body_bbox alone misses it) clears the anchor's other pin
  leads. Applied at BOTH control_cap loops (spread path ~942 + non-spread ~1108). C23 → gap 5.08,
  **u4 lex (0,4,12,3)→(0,1,12,2)**, netlist whole, **clutter u4 value_overlap 1→0** (tightened),
  golden 18 byte-identical (only u4 has a control_cap, so nothing else moves). Render
  `renders/schematic/2026-06-22/u4-c23-gapfix/`.

  **OUT-fan-spread (2026-06-23 — investigated, simple paths RULED OUT, redesign needed):**
  - WHY the decaps are far right: `_rail_cap_column` runs in `buck_output_stage` BEFORE the
    control-cap loop, so its blocking scan sees C23 (and C21/C22) at their STALE BOARD poses
    (C23 ~23 mm out, not its final ~5 mm) and shoves the lane start to 30.5 → C21/C22 at x≈109.
  - Tried (reverted): exclude the placed caps from the scan + reorder control-caps BEFORE the buck
    so the fan sees C23's final pose → C21/C22 pull in to x≈91/99. **But the eyeball shows this
    CRAMS them into the C23/R12/R13 pile** (+4 cosmetic `wire_over_pin_text`). The far-right spread
    was AVOIDING the oversubscribed right edge (EN-filter + OUT-decaps + RSEL-R all on it) — pulling
    them in just re-crowds. Render `renders/schematic/2026-06-23/u4-out-reorder/` (worse). So the
    decaps need a DIFFERENT clear area, not compaction on the same edge.
  - The remaining `cluster_bbox_overlap` HARD is **NOT decap-driven** — it's the TESTPOINT ROW
    (TP1–TP6 span x≈23→127, the full 104 mm width) + a two-box ('cluster' vs 'cluster_u4') detector
    artifact. Compacting the decaps leaves it unchanged. So the OUT-fan work won't clear that HARD;
    a TestPoint-row compaction (or the box detector) is the lever for it.
  - REAL FIX for the user's "decaps crowd + wire-back-not-clean": fan the OUT decaps into a genuine
    clear area (below the IC body, y>167 / or by the inductor's +3V0 output at top) with a clean
    wired tie-back — a `buck_output_stage` crowded_vout redesign (blast radius u4-ONLY: `_rail_cap_
    column` is hit by no synthetic/cluster/toy but u4, so it can be reshaped freely + verified on
    u4 + the buck toys + golden). The cap-hangs-DOWN geometry + the blockers make the tie-back the
    hard part; place the bus where the drop from VOUT is unobstructed. Multi-iteration; own effort.

- **Item 2 (Slice 3 fan) — NOT STARTED.** Sub-slice 3a (reservation pass) carries a byte-safety
  risk: `Canvas._lowest_bottom` counts reservations (canvas.py 109), so any up-front reservation
  above the K1 lane shifts `free_band`'s K1 result and moves u3 bytes. The 3a estimates must be
  redundant with what's already placed (reserve the staircase implicitly, side-place bootstrap/
  indicator) — verify byte-identity per sub-task.

**Synthesis:** items 1, 4, and the Slice-3 fan ALL need the same missing capability — `is_free`
routing that (i) is aware of PIN-NAME TEXT and (ii) is selection-stable under measure-and-choose.
That shared foundation is the highest-leverage next investment; build it once, then 1/4/3c fall out.

## Render-review scoped items (user, 2026-06-23) — for the next kickoff
Reviewed `renders/schematic/2026-06-22/slice1-2-review/`. Four items, beyond the Slice-3 fan:

1. **u2 — EN visually tied to the VIN decap C9 (aesthetic).** `EN` (U2.7) is a degree-1 net
   `Net-(U2-Pad7)`; its exit stub/label routes into the VIN decap cluster (C9/C10 on `+VSYS`), so
   EN *reads* as connected to the decap even though it's electrically its own pin. FIX: give a
   control/exit pin that shares (or sits beside) a supply-decap's space its OWN clean lane/label —
   don't route it through or onto the decap fan. (Generalises: a pin's stub must not land on a
   neighbouring motif's body/wire — a reservation/`is_free` concern, Slice 2/3 adjacent.)

2. **u3 — the fan must fan UP and DOWN (Slice-3 algorithm).** The first-pass fan used ONE centred
   column; the real free space is ABOVE the top pin and BELOW the bottom pin. Split the saturated
   edge's appendages into an up-group and a down-group. Captured in `SLICE3_DESIGN_2026-06-23.md`
   §D point 2b.

3. **u4 — OUT decap fanout + C23 net.** (a) The OUT (`+3V0`) output decaps (C21/C22 22µF) still
   crowd and the fan's wire back to the OUT rail isn't clean — resolve the fanout + rail wire
   (the full-bridge `_rail_cap_column` / wired-bus path). (b) **C23 is on the EN net**
   (`Net-(C23-Pad1) = C23.1 / R13.2 / U4.6=EN`) but per the solar-charger schematic it should be on
   **OUT** — verify and fix (likely the cluster EXTRACTION / spec, not the placer). NB earlier notes
   called C23 "the EN filter cap"; the user (who has the real schematic) says OUT — reconcile.

4. **u5 — the TPS25810 motif is missing the FAULT LED (D4).** `R27.1`'s net is literally
   `Net-(D4-Pad2)` (470 Ω series-R on `TPS25810_FAULT_N`), but **D4 is not in the cluster parts** —
   it was dropped in extraction, so R27 dangles (the u5 unconn). Per the solar-charger schematic,
   ADD D4 (the FAULT indicator LED) connected to R27 → R27→D4→rail/GND indicator chain. This is a
   cluster-extraction completeness fix (then the indicator recogniser places it).

Items 1, 3b, 4 are cluster-DATA/extraction or aesthetic-routing fixes (not the Slice-3 fan); 2 is
the fan. 3a is the existing full-bridge output-fan cleanup. Triage/sequence at kickoff.
