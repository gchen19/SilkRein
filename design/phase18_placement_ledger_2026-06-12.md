# Phase 18 — datasheet-style placement ledger (2026-06-12)

Drives the kickoff brief
(`design/phase18_datasheet_placement_kickoff_2026-06-12.md`): make the placer
produce datasheet-style geometry so the downstream routing/pour flow can reach
floor 0. Slice order P1 (pad-column alignment) → P2 (ring-tight gap) → P3
(pour-first power) → P4 (fidelity grader).

Baseline reproduced before any change:
`test_post_route_pour_flow_reaches_floor_one` PASSES (floor 1, 152 s,
2026-06-12). Residue = PMID pad 17 only.

Env: `FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java`,
`KICAD_BUNDLED_PYTHON=~/.local/opt/AppDir/bin/python3.11`. A/B harness:
`kicad_mcp/scratch/exp_p1_align_20260612.py` (placement-only pad-offset +
side-fidelity dump); render `kicad_mcp/scratch/render_p1_align_20260612.py`
→ `renders/phase18/p1-align-2026-06-12/`.

## P1 — pad-column alignment

### Mechanism

New companion flag `align_pad: true` plumbed schema → binder → compiler →
`Constraint` → `_RelAnchor` (board_placer). In the per-IC-edge row pack
(`_apply_relative_anchors` Pass 2) an aligned companion's box becomes the
single point `t_centre` (face pad ON the pin's column) instead of a free
target the symmetric push-apart slides off-column.

Three design decisions forced by the measurements:

1. **One holder per pin.** The binder fans a companion spec out to *every*
   cap on the net (PMID `decouple` → C1 *and* C2), but a pin has one
   column. Per `(ic_ref, pin)` only the best-ranked aligned cap
   (min `(order, ref)`) holds the column; its same-pin siblings leave the
   lateral row and **stack radially behind it** on the same column
   (CPMID1 tight on the pin, the bulk cap behind — the datasheet's own
   "bulk farther than decouple" pattern). Keeping a sibling in the row
   forced a corner-clamp conflict that relaxed the bulk cap into the
   adjacent octant and broke the s11 side-fidelity floor (measured).
2. **Tiered infeasibility.** The bounded pack tries (column + corner
   clamp); on failure drops the corner clamp first (alignment is the
   datasheet copper strategy, the clamp is the cosmetic side read), then
   the equality (back to soft targets, warned), then legacy push-apart.
3. **Freeze the holder.** A soft anchor let the legalizer nudge the held
   cap ~0.3 mm off-column. The column holder (+ its IC) is frozen so the
   pose survives legalize. (`align_pad` on a non-locked anchor now also
   pins the pair, same as a hard `lock`.)

### Round 1 — flag C1 (PMID decouple) + C4 (SYS output)

Golden recipe: `align_pad: true` on the PMID order-0 decouple and the SYS
output companions.

Placement-only A/B (companion connecting-pad → its IC pin, mm):

| probe              | OFF dx,dy        | ON dx,dy         |
|--------------------|------------------|------------------|
| C1.1 → U1.17 PMID  | -0.775, -2.100   | **+0.000, -2.100** |
| C2.1 → U1.17 PMID  | +1.725, -2.050   | +0.024, -6.001 (stacked behind C1) |
| C4.1 → U1.9  SYS   | +3.475, -2.950   | +2.726, **+0.000** (on pin row) |

C1's PMID pad lands exactly on pin-17's column; C4's SYS pad lands on
pin-9's row. **Side fidelity held 7.5/8.0** (no octant regression — the
stack + clamp-relax keep every cap on its hinted side).

Side effect: C2's radial stack pushes the bulk cap ~6 mm north, growing the
board bbox (visible in the ON render). Whether this matters is a full-loop
question (router has more room but a longer PMID-bulk run).

Fast suites green: `test_board_placer*`, `test_board_constraints`,
`test_side_fidelity`, `test_layout_recipe_*`, `test_recipe_grader`,
`test_tps25810_recipe`, `test_tps61235_recipe`, `test_bq25622_genuine`
(non-FR) — 168 passed.

**Full-loop floor: 1 → 3 (REGRESSION).** Residue gained a SYS track on
In2.Cu (unconnected) + 2 more. Placement-only looked clean (C4 on pin row,
side fidelity held) but the full loop regressed — the canonical
"stamp-time probes can't see router displacement" trap. Root cause
hypothesis: C4's SYS pad forced onto pin-9's row moved the SYS inner-link
landing into a spot FR can't close; SYS is the island-walled fragile net
the rescue-order protects (kickoff: "starving SYS costs 3+ pairs"). Two
variables changed at once (C1 + C4) — isolate.

### Round 2 — C1 (PMID) alignment ONLY (freeze pair) → floor 2

Reverted `align_pad` on the SYS output companion; kept it on the PMID
order-0 decouple. Full-loop floor **1 → 2**:

```
unc: Via [SW] on F.Cu - B.Cu          ← NEW strand (BTST boot cap C8 path)
unc: Pad 1 [SW] of C8 on B.Cu         ← NEW strand
unc: Track [PMID] on F.Cu, 1.95 mm    ← the baseline residue, STILL OPEN
unc: Pad 17 [PMID] of U1 on F.Cu      ← the baseline residue, STILL OPEN
```

Two decisive facts:
1. **PMID pad 17 does NOT close even with C1 on its column.** The residue
   is an F.Cu *track* through the saturated corridor (the round-3/4 router-
   displacement bound) — C1's lateral position is irrelevant to it. P1's
   floor upside is ZERO in this flow.
2. **New SW/C8 strand.** Cause: `align_pad` froze the pair (C1 **and U1**).
   Baseline golden anchors are soft (`hard_anchors=False`) so U1 is never
   frozen; pinning U1 displaced the backside SW path.

### Round 3 — freeze C1 only / no freeze → side-fidelity regression

- Freeze C1, not U1: C1 drifts to dx +0.20 (U1 not pinned → legalizer
  nudges U1, the column moves), side fidelity 7.5 → **7.0** (C4 want E got
  NE). FAILS the s11 floor.
- No freeze at all: identical — C1 dx +0.22, side fidelity 7.0.

Root cause of the C4 drift, found here: the binder fans the PMID
**decouple** spec to *every* cap on the PMID net (`_companions_on_net`
prefix-filters by "C", returns C1 AND C2; "first recipe wins" means the
decouple spec claims both). So C2 (the bulk cap) inherits `align_pad` too
and gets radial-stacked ~6 mm north — growing the board and perturbing the
global legalize enough to push C4 off its E octant. Alignment-by-placement
cannot target one cap on a multi-cap net without reworking the fan-out.

## P1 VERDICT — NO-GO (reverted)

Pad-column alignment via placement is a **NO-GO** on the BQ golden recipe:

- **Zero floor upside** — PMID pad 17 is a track-through-corridor residue;
  moving its cap onto the pin column does not close it (measured round 2).
  The kickoff's "alignment ⇒ pour stub ⇒ residue gone" only holds once the
  connection is a POUR — that is P3, and P3 doesn't need the cap aligned
  first (it pours from wherever the pads sit).
- **Real downside** — the crowded N edge + the decouple→all-caps fan-out
  forces C2 into a radial stack, which destabilises the global legalize:
  side fidelity 7.5 → 7.0 (HARD s11 floor break) and a SW/C8 strand under
  the pair-freeze needed to hold the column.

Reverted all P1 code (schema/binder/compiler/constraints/board_placer) +
the recipe flag; baseline restored (side fidelity 19 passed; floor-one
flow byte-identical to HEAD). Pivot straight to **P3 — pour-first power
nets**, which is the actual lever on PMID pad 17.

Instruments kept (gitignored scratch): `exp_p1_floor_20260612.py` (the
reusable full-loop floor+net probe + corridor geometry dump),
`exp_p1_align_20260612.py` (placement-only pad-offset + side-fidelity),
`render_p1_align_20260612.py`, `exp_pmid_slot_20260612.py` (inner-link
rung trace).

## Residue geometry — EXACT characterization (baseline, floor 1)

The floor-1 residue (`Track [PMID] on F.Cu 2.45 mm` + `Pad 17 [PMID] of
U1`) decomposes to a **3-adjacent-pins / 2-via-slots corridor block**.
Coordinates from the routed baseline (`exp_p1_floor` dump, KiCad y-down):

```
pad U1.18 VBUS (146.972, 104.396)   pins 18/17/16 are U1's NORTH edge,
pad U1.17 PMID (147.373, 104.587)   0.4 mm pitch, caps to the north
pad U1.16 SW   (147.773, 104.587)
pad C1.1  PMID (146.597, 102.487)   NW of pad 17 (dx -0.78, dy -2.10)
pad C2.1  PMID (149.097, 102.537)   NE of pad 17 (dx +1.72, dy -2.05)

via SW   (147.773, 103.588)  ← 1.0 mm N of pin 16, in the corridor
via VBUS (146.972, 103.587)  ← 1.0 mm N of pin 18, in the corridor
via GND  (148.173, 105.537)  ← S of the pin row (toward IC centre)
via BAT  (147.072, 105.816)  ← S of the pin row
NO PMID via anywhere near pad 17 — PMID starved the corridor.
```

The mechanism, exactly:
- VBUS and SW each claimed a corridor inner-link via 1 mm north of their
  pins. Those two vias sit at x = 146.97 and 147.77 — **flanking PMID's
  column (147.37) with a 0.2 mm edge-gap** (0.80 mm centres − 0.60 mm via
  Ø). No F.Cu copper crosses it: a 0.5 mm track needs 0.80 mm, a pour
  needs 0.55 mm (min_thickness 0.25 + 2×0.15). This is why round 14's
  PMID pour split and every track exit shorts.
- PMID got **no inner-link via of its own** — the corridor holds 2 slots
  for the 3 adjacent N-edge pins, and VBUS+SW took them.
- Both diagonal F.Cu exits from pad 17 are clipped: the NW line to C1.1
  passes 0.03 mm from the VBUS via centre; the NE line to C2.1 passes
  0.44 mm from the SW via (0.70 mm needed). Pad 17 is boxed.

This supersedes the prior arc's "corridor volumetrically saturated" with
the precise constraint: **PMID needs a via slot that physically does not
exist between two 0.6 mm barrels at 0.4 mm pin pitch.** Closing it to
floor 0 requires changing that local topology — not a copper/track/pour
patch (all measured out) and not lateral cap alignment (P1, measured out).

## Slot-economy proof (the headline finding)

Two diagnostics nail down the constraint exactly:

**Return-via congestion REFUTED.** `gnd_stitch_vias` 2→1 (halves the ~14
return vias to ~7): floor stays **1**, the SW/VBUS corridor vias unchanged
to the µm. The return forest is NOT PMID's blocker — the two inner-link
corridor vias are.

**Slot reassignment — PMID is closeable, but only by starving a peer.**
Dropping `inner_link` from VBUS frees its corridor slot:
```
floor 2 — PMID now CLOSED (its inner-link fired: vias at pad17, C1.1,
          C2.1 + In2 tracks), but VBUS (pad18↔C3) AND BAT (pad8↔C7)
          now starve.
```
So the corridor holds a fixed budget and the nets compete:
- **SW** must inner-link (switch node → In2) — non-negotiable, takes 1 slot.
- Exactly **one** of {VBUS, PMID} can take the other north-corridor slot.
- The loser cannot be rescued by Freerouting: the SW via + the remaining
  corridor via box its F.Cu/In2 exit (the 0.2 mm gap blocks FR too).
- Baseline picks **VBUS-in / PMID-out → floor 1** (PMID alone).
  Flipping to **PMID-in** starves VBUS *and cascades to BAT* (VBUS's lost
  top-side route overloads FR onto BAT) → **floor 2**.

**Baseline floor 1 is the OPTIMAL equilibrium of this slot economy.** Floor
0 is unreachable without changing *which pins compete* for the 2-slot north
corridor — and VBUS(18)/PMID(17)/SW(16) are physically adjacent on the
package's north edge at fixed 0.4 mm pitch. The corridor width is set by
the pin pitch, not the board size, so no amount of spreading adds a slot.

> **Tooling note (cross-team, 2026-06-12):** `diagnose_routability(pcb_path)`
> (read-only KRT backend on the `autorouter-bench-krt` worktree) reports
> exactly this as `placement_bound` — it independently named U1.15/17/9 at
> 1–2 s/run. The manual slot-economy diagnosis above (geometry dump + the
> gnd-vias/NOLINK reassignment routes) is what that tool automates. Future
> residue triage: run `diagnose_routability` FIRST, then design the
> experiment — it would have replaced this session's hand-bisection FR
> loops. See the freerouting skill's "Routability diagnostics" section.

## Phase verdict (P1-driven re-scope)

The micro-levers the kickoff proposed are now all measured out against this
constraint:
- **P1** (lateral pad-column alignment): NO-GO — zero floor upside (PMID is
  track-through-corridor, position-independent) + side-fidelity/SW
  regressions. Reverted.
- **P2** (ring-tight gap): prior arc round 13 measured neutral (gap 0.25);
  the blocker is the corridor slot, not the companion gap.
- **P3** (pour-first power): prior arc round 14 measured the PMID pour
  *splits* at the same corridor vias (0.2 mm < 0.55 mm pour min).

Crucial geometry correction: **pad 17 has NO F.Cu escape.** It is hemmed
EAST by pad 16 (SW) and WEST by pad 18 (VBUS) — its own package neighbours
— so it can only exit north (the blocked 0.2 mm corridor gap) or south (an
In2 via toward the IC interior). Cap *relocation* cannot give pad 17 a
top-side path; the connection MUST be the south-via + In2 route, and that
route only completes when PMID wins an interior via slot (proven by
novbuslink, where PMID's south via at (147.373, 105.537) fired once a peer
vacated). So "datasheet-style placement of the caps" does not close this
pad — the constraint is the interior via packing, not the cap positions.

What floor 0 actually needs (ranked, none clean):
1. **Thin the interior via packing so PMID, VBUS, and BAT all fit.** The
   interior is an FR-dependent packing puzzle (the routed BAT via at
   (147.072, 105.816) sits 0.41 mm from PMID's south slot). Reducing
   inner-link/return vias near the north pins *might* open room — but
   `gnd_stitch_vias` 2→1 was neutral, and the inner-link vias are each
   load-bearing (their nets starve without them). No free via to cut found.
2. **Via-in-pad on pad 17** (drop straight to In-layer at the pad) — needs
   via-in-pad fab rules (this stackup's min via is 0.6/0.3, tripping
   annular rules in-pad) + a free inner lane (In2 is SW's, In1 is PGND).
3. **6-layer stack** — more inner routing lanes give all three north pins
   exits. But the genuine BQ25622 layout is 4-layer; this is the explicit
   "no layer crutch" the capstone forbids.
4. **Accept floor 1** as the shipped capstone (current state, PR SR-57).

## Local power pours — SHIPPED (the datasheet Fig 11-2 top layer)

The user redirected Phase 18 to overall connected-geometry fidelity. The
datasheet top layer (Fig 11-2) is a PGND flood with LOCAL POWER POURS carved
out around each cap+pin cluster (CVBUS/CPMID/CSYS/CBAT), not thin traces — and
local pours don't need routing channels, so they sidestep the tightness-vs-
routability wall entirely (they're stamped POST-route).

Method (parallel per-net probes, `scratch/lpp_*_20260612.py`): route the
floor-one baseline ONCE (shared artifact), then fan out a stamp+refill test per
power net on copies (~10-30 s each, no re-route — the post-route iteration
trick). Each net's local F.Cu pour at priority 5 over the GND flood,
island_removal_mode 1 so a split is REPORTED.

Per-net result (floor baseline = 1, PMID residue):

| net  | floor | errors | verdict |
|------|-------|--------|---------|
| VBUS | 1 | 0 | clean ✓ |
| SYS  | 1 | 0 | clean ✓ |
| BAT  | 1 | 0 | clean ✓ |
| REGN | 1 | 0 | clean ✓ |
| PMID | 1 | 0 | **fragments** (Zone split ×2) — excluded |
| **VBUS+SYS+BAT+REGN combined** | **1** | **0** | clean ✓ |

PMID fragments exactly as round 14 measured (its pin-17 patch is walled off
the cap region by the VBUS/SW corridor vias — the floor-1 residue). The other
four pour one connected island each and coexist. Render
`renders/archive/renders-legacy-2026-06-20.zip → phase18/local-pours-2026-06-12/combo_top_F_Cu.png` shows the red PGND
flood with the four local power islands carved out — the Fig 11-2 pattern.

**Productized:** `hot_loop.local_power_pour_specs(circuit, pcb, nets, …)` emits
the pour-dict list (planned_pour_outline per net at priority 5, F.Cu,
island_removal_mode 1). Capstone
`test_bq25622_genuine.py::test_local_power_pours_datasheet_top_layer`
(freerouting) locks it: floor ≤1, 0 errors, the four pours present + connected
(no fragmentation). PMID excluded by the principled filter (the corridor net).

**Recipe-driven (declarative).** A `local_power_pours: [net_roles]` field on
`LayoutRecipe` (schema → `roles_referenced` → binder
`BoundRecipe.local_power_pour_nets`) makes the Fig 11-2 top layer a recipe
declaration, not capstone code. `bq25622_golden.json` declares
`["VBUS","SYS","BAT","REGN"]` (PMID deliberately omitted — the corridor
fragmenter); the capstone now reads `bound.local_power_pour_nets`. Any future
datasheet recipe gets the local-pour top layer by listing its clean power
roles. Default `[]` ⇒ byte-identical (no local pours). Binder resolves roles →
nets, recording an `Unresolved("local_power_pour", role)` for any that don't
bind. Verified: binds to exactly the 4 nets, 0 unresolved; 80 non-FR
recipe/grader/side-fidelity tests green.

## Recommendation (superseded — local pours shipped)

The kickoff's premise — that *placement* micro-levers
(P1/P2/P3) close PMID pad 17 — is now measured FALSE; the residue is an
interior-via-packing limit of the 4-layer / 0.4 mm-pitch / 0.6 mm-via
configuration, not a placement defect. None of levers 1-3 is a clean win
and each trades a real property (return inductance / fab rules / layer
count). This is a genuine direction call for the user: invest in one of
1-3, or accept floor 1 and redirect Phase 18 toward the datasheet fidelity
of the *connected* geometry (the user's "placement isn't lining up"
comment is about the overall look, which floor 1 does not block). Surface
before committing a multi-round build.
