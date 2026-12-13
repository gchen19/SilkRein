# Phase 17 session 14 — dogleg inner exits, BAT link, probe honesty (2026-06-12)

Continues session 13's timeboxed-out leads
(`design/phase17_freerouting_closure_plan_2026-06-10.md`): drive the BQ25622
golden capstone's true-unconnected floor (2) toward the datasheet's
everything-connected layout. Experiment harness:
`kicad_mcp/scratch/exp_dogleg_20260612.py` (replicates the capstone
build→stamp→route flow with per-probe tracing; artifacts under
`kicad_mcp/scratch/dogleg_20260612/`).

Env note: this box HAS jdk25 at `~/.local/opt/jdk25` — the default-suite
freerouting skips only mean `FREEROUTING_JAVA` isn't exported. Jars at
`~/.local/opt/freerouting/` (1.9.0 + 2.1.0).

## Round 1 — baseline + trace (floor 2)

Residue decomposed by the probe trace, two distinct failure modes:

- **PMID pad 17**: via rungs 2 AND 3 probe clean, but every straight In2
  exit (`chain`, `near`) shorts — the session-13 "no clean straight exit
  survives the via forest" case, exactly.
- **BAT pad 8 ↔ C7.1**: never attempted — BAT had NO `inner_link` wide-net
  in `bq25622_golden.json`, and FR can't track-attach a 0.4 mm mid-row pad.

## Round 2 — L-doglegs + BAT inner_link (floor 2, no change)

- `_link_pieces(first_leg_corner=…)`: dogleg the via's exit leg through one
  axis-aligned corner; variants `dogleg-v` (via.x, near.y) / `dogleg-h`
  (near.x, via.y) after straight chain/near fail.
- `{"net_role": "BAT", "inner_link": true}` appended LAST in wide_nets
  (slot priority: established nets keep their slots).

Measured: **both L corners short too** (the corners sit in the same barrel
shadow). BAT pad 8: **every axial via rung shorts** — slot exhaustion;
SW16's accepted via sits at (147.773, 105.537), 0.95 mm straight up BAT8's
exit axis = session 13's "shared corridor slot", confirmed by coordinates.

Geometry (via lattice dump): the barrel row at y≈103.59 (VBUS@146.97,
GND@148.17) leaves a 1.2 mm gap — a 0.5 mm track at 0.15 clearance needs
1.4 mm. The open channels sit ~1 mm to either side of the direct line. A
single L cannot reach them; a Z (lateral jog → parallel run → rejoin) can.

## Round 3 — Z channel-threads + lateral via rungs (PMID ✅, but floor 2→3!)

- `dogleg-z±0.8/±1.6`: two-corner first leg, jog perpendicular to the leg's
  dominant axis, run parallel, rejoin.
- `_inner_link_rungs` lateral side-steps (±0.45/±0.85 at two axial depths)
  for the slot-exhaustion case.

Measured: **PMID pad 17 closed by `dogleg-z+0.8`** (first Z variant).
BAT 8: all 15 rungs (axial + lateral) short — at 0.4 mm pad pitch with
0.6 mm barrels, the lateral channels are pad columns; structurally
saturated, not probe-shy.

**But the route came back 3 unconnected:** the accepted PMID barrels void
the In1/B.Cu GND fill enough to STRAND a GND field via from U1 pad 15
(plane fragmentation), and FR's displaced SW B.Cu track ended stranded.
The probe was **unconnected-blind**: `_errors_near` checks DRC errors near
spots; a candidate that closes its own link while fragmenting a plane
net-masks to "OK". (The skill's own lesson: island fill fragments count as
unconnected_items.)

## Round 4 — unconnected-delta probe guard

`_ok` now tracks the board's top-level unconnected count: an ACCEPTING
probe must strictly REDUCE it (closes ≥1 connection, fragments nothing);
the via-rung pre-gate must not raise it. One extra bare-board probe at
generator start. Also: probe spots now cover every candidate segment
(endpoints + midpoints) — a Z-leg can short mid-run > tol from any named
anchor.

Result: see below (run in flight at time of writing).

## Round 4 measured + the In2 insight

Round 4 (guard): identical acceptance set to round 3 — at stamp time the
Z-thread genuinely reduces the unconnected count; the strands only form
once FR's copper lands. Floor still 3 with jar 2.2.4. Jar A/B on the same
stamped board: **1.9.0 also 3** but a different mix (GND strand gone; PMID's
2nd cap C2.1 left with a dangling In2 fragment instead). 1.9.0 needs
`xvfb-run` on this box (pre-2.x GUI legacy) — wrapper via `java_path`.

Dangling-fragment sweeper prototype (`scratch/sweep_dangling_20260612.py`):
- endpoint-only connectivity is WRONG for FR routes (T-junctions/mid-segment
  taps) — first version swept 17 stamped strategic vias;
- `locked` is NOT a reliable "ours" marker: some stamped vias carry only the
  name-form net. Rule that works: keep locked OR name-form-net groups (SES
  import always writes id-form via pcbnew);
- DRC on a copied board without its `.kicad_pro`/`.kicad_dru` sidecars
  fires phantom clearance errors (default 0.2 mm rules) — probe artifact.
- With the honest rules: **swept 0** — the SW B.Cu fragment touches a pad
  (genuine partial route, not scrap).

**Root cause behind the SW/GND churn: the SW pour is a WHOLE-BOARD plane on
In2** (no `shape` in the recipe → "plane"), so every foreign inner link cuts
a clearance channel through the switch node's copper, and accumulated cuts +
FR copper sever pad 16's patch. The datasheet keeps SW copper minimal (EMI)
and calls In2 "SW+sig" — routing shares the layer with a COMPACT SW region.

## Round 5 — SW pour → compact island (datasheet-faithful)

`"shape": "island"` on the SW pour (ae21ec2 per-pad-cluster islands):
matches the datasheet's compact switch-node copper, frees In2 for links +
FR routing, and removes the fragmentation fragility. Result: below.

## Round 5 measured — NO-GO (4 unconnected)

The compact SW island SPLIT the strategic F.Cu SW zones (priorities 3/4):
the In2 whole-plane had been silently BRIDGING them through their vias.
Reverted. Full ledger:

| round | config | floor | residue |
|---|---|---|---|
| 2 | L-doglegs + BAT entry | **2** | PMID 17, BAT 8 |
| 3/4 | + Z-threads (+ guard) | 3 | BAT, GND strand, SW fragment |
| 5 | + SW compact island | 4 | + split F.Cu SW zones |

## Verdict

- **Z channel-threads: measured NO-GO as default** — dogleg-z+0.8 closes
  PMID 17 probe-clean, but the In2 copper displaces FR into two new
  post-route strands (net 2→3, both jars ≈ same). Stamp-time oracles can't
  see router displacement. Kept as `generate_inner_links(dogleg_z=True)`
  opt-in with the measurement cited inline.
- **SW island: measured NO-GO** — reverted (the In2 plane doubles as the
  F.Cu SW islands' bridge; compacting it needs a deliberate bridge-via
  design first, a future lead).
- **KEPT (shipped)**: unconnected-delta probe guard (acceptance must
  strictly reduce the board count — closes the plane-fragmentation blind
  spot for ALL future candidates), per-segment midpoint probe spots,
  L-dogleg exit variants + lateral via rungs (never-force, neutral here,
  more geometry for other packages), BAT inner_link recipe entry (honestly
  probed every build; documents the gap; closes nothing today).
- **BQ floor stays 2** (PMID 17 no-exit + BAT 8 slot saturation) — now with
  the failure modes measured to via-position precision rather than
  suspected.

## Future leads (ranked, from the measurements)

1. The GND pad-15 strand under Z-threads was 2.2.4-specific (1.9.0 cleared
   it) — jar pinning per board density remains the cheapest post-route
   lever; 1.9.0 needs `xvfb-run` headless.
2. SW-island + deliberate island-bridge vias (close the F.Cu split, then
   retry Z-threads with the freed In2) — the real datasheet-faithful
   endgame for In2 "SW+sig".
3. BAT 8 needs either a placement-level lead (C7 aligned to a free exit
   channel) or HDI rules — every standard-rules slot is measured taken.

## Post-route copper pours — CAPABILITY CONFIRMED (2026-06-12, post-merge)

Q: can we generate a copper pour AFTER Freerouting? **Yes, measured**: an
F.Cu GND flood stamped textually onto the routed round-6 board (file's own
zone dialect, name-form net, `island_removal_mode 0`), then `refill_zones`
→ **0 DRC errors, unconnected unchanged (2)**. KiCad fill is subtractive
(voids around routed copper), so post-route pours are DRC-safe by
construction; FR never sees them as obstacles — both measured DSN zone
pathologies (whole-outline obstacle walls, island fragments) simply don't
apply. `island_removal_mode 0` auto-drops fill fragments instead of minting
unconnected items. This is the classic "pour ground last" human workflow.
No product tool yet — stamped textually; board at
`scratch/dogleg_20260612/bq.routed.postpour.kicad_pcb`.

## Round 7 — lead #2 via post-route pour (SW island AFTER routing)

Build with NO In2 SW plane at all (In2 free for FR), strategic stamps as
usual, route, then post-pour: compact SW island on In2 spanning every SW
via/pad + the F.Cu GND flood. Harness
`scratch/exp_postpour_sw_20260612.py`. Result: below.

## Round 7 measured — floor 2/0, but the residue MOVED (big)

No In2 SW plane + post-route pours (compact SW island on In2 spanning the
SW anchors + F.Cu GND flood): **2 unconnected, 0 errors** — equal floor,
different residue:

- **BAT pad 8 CLOSED for the first time in the arc** — its inner link landed
  (`rung5 near: OK`: via at (147.77,107.49) + via on C7.1 + In2 track). The
  whole-board SW In2 plane was what had been blocking BAT's exit track —
  its "slot exhaustion" was partly POUR-induced.
- **SW pad 16 re-opened**: its old acceptance was via-only-into-own-pour;
  with no pre-route pour the unconnected-delta guard rightly rejects a bare
  via (closes nothing at stamp time), so pad 16 got no via and the
  post-route island had nothing to bond at the pad. Residue pair = pad 16 ↔
  FR's dangling SW B.Cu fragment.
- PMID 17 unchanged.

The missing concept is exact and small: a **planned pour** — the generator
must accept a via-only rung landing inside a pour outline the caller will
stamp POST-route (no-increase gate instead of strict-decrease; the closure
materialises at pour time).

## Round 8 — planned_pours

`generate_inner_links(planned_pours={net: [outline,…]})` implemented; the
experiment computes the SW island outline pre-route from the SW pad bbox
(+1 mm), passes it as planned, and pours that exact outline post-route.
Expected: SW16 via accepted (planned pour) → island bonds it → floor 1
(PMID only). Result: below.

## Round 8 measured — floor 2/0; planned_pours implemented but SHORT-CIRCUITED

Premise correction first: dropping the recipe-level SW pour did NOT empty
In2 — **two compact SW In2 islands remain**, emitted by the wide_nets
`inner_layer: true` path (E5's SW drop), independent of recipe `pours`. So
rounds 7-8 really measured **whole-plane → compact islands**, and THAT is
what closed BAT 8 (the whole-board SW plane had been blocking its exit).

`generate_inner_links(planned_pours=…)` (no-increase gate for via-only
rungs inside a pour the caller stamps post-route) is implemented and
default-inert — but on this board it never fires: every SW pad-16 rung
lands inside an EXISTING island → `in_own_pour` short-circuits to the
STRICT gate, which **honestly rejects** the via with `unconnected 14->14`:
the island is FLOATING (no second bond), so bonding pad 16 to it closes
nothing. The guard is doing exactly its job.

**SW pad 16's closure prerequisite, now precise:** bond the island's other
side FIRST (an L1-side via into the same In2 island — the wide-net via
generator emitted only ONE SW via, in the far island), then pad 16's via
strictly reduces the count and is accepted, and the island serves both.
That is a wide-net-via sequencing/coupling question — next session's lead,
ahead of the previous queue.

## Session 14 extended ledger (rounds 7-8)

| round | config | floor | residue / notes |
|---|---|---|---|
| 6 (shipped) | whole SW plane | 2 | PMID 17, BAT 8 |
| 7 | compact SW islands + post-route pours | 2 | PMID 17, SW 16 — **BAT closed (first time)** |
| 8 | + planned_pours | 2 | same as 7; planned path short-circuited by own-pour |

Post-route pour capability (measured, round 7 prelude): F.Cu GND flood on a
routed board → 0 errors, no unconnected change. The "pour ground last"
workflow is available; `island_removal_mode 0` drops fill fragments
silently.

## Round 9 measured (branch phase17-s15-sw-island-bond) — planned_pours FIRES; slot cascade bites

In2 SW islands stripped entirely (`_strip_zones_on_layers({"In2.Cu"})`) so
nothing short-circuits the planned path; ONE merged SW island (all-SW-pads
bbox + 1 mm) poured post-route.

- ⭐ **`SW pad16 rung2: via-only (planned pour)` — the mechanism works
  end-to-end**: pad 16 got its via at stamp time, the post-route island
  bonded it, pad 16 is OUT of the residue.
- **But floor 3/0**: BAT reopened + C8 (the BACKSIDE BTST cap pad — an In2
  island can never serve it) became the SW residue; PMID unchanged.
- Via-diff r8 vs r9 found the exact cascade: SW16's planned via took
  (147.77, 105.54) → SYS displaced 0.4 mm to BAT's old slot (148.17,
  107.49) → BAT starved 15/15. Musical chairs at 0.4 mm pitch / 0.8 mm via
  spacing — wide_nets order = slot priority, and SW was probing BEFORE the
  scarcer nets.

## Round 10 — scarcity-ordered slots

wide_nets reordered VBUS, PMID, **BAT, SYS, SW** (scarcest contender first;
SW pad 16 is now the MOST flexible — every rung passes the planned-pour
gate anywhere in the island — so it yields and probes last). Result: below.

## Round 10 measured — stamp-greedy wins, route-time disaster (6/0)

BAT closed at rung2 (corridor undisturbed) AND SW16 planned-pour at rung5 —
best stamp-time set of the arc — but **SYS starved**, and SYS starvation is
catastrophic: its caps are island-walled (FR can't rescue) → 3 SYS pairs +
an SDA ripple + a GND-flood pair = **6 unconnected**. The corridor is a
fixed-capacity resource; ordering only chooses WHO starves, and the cost is
wildly asymmetric:

| order (contenders) | starved | post-route cost |
|---|---|---|
| r8: SYS→BAT (SW blocked) | BAT, SW16 | 2 |
| r9: SW→SYS→BAT | BAT (+C8) | 3 |
| r10: BAT→SYS, SW last | SYS | 6 |

## Round 11 — order by post-route RESCUE-ABILITY

The asymmetry IS the principle: nets FR cannot rescue go first (SYS 3+,
then BAT 1); nets served by planned pours yield (SW last, nearly free
anywhere in the island). Order VBUS, PMID, SYS, BAT, SW. Result: below.

## Round 11 measured — 2/0 with the BEST composition of the arc

Rescue-ability order (VBUS, PMID, SYS, BAT, SW): **all five contenders
landed at stamp time** — SYS rung2 chain, BAT rung5 near, SW16 rung5
planned-pour — and FR closed C8. First time every wide net is fully wired.
Residue = PMID 17 (known no-exit) + **GND pad 15**, the new starvation
victim (ground probes last by construction in the generator; its ladder
slots were consumed). Count equals the shipped floor (2) with strictly
better composition: the opens are one IC ground pin (mid-ring-walled, F.Cu
flood can't penetrate 0.4 mm gaps) and PMID.

## Slot-capacity conclusion (rounds 8-11, four equilibria)

The under-IC corridor at standard rules has capacity ~5 barrel slots for 6
claimants (VBUS, PMID-attempts, SYS, BAT, SW16, GND15). Ordering chooses
WHO starves; starvation cost is asymmetric (SYS 3+ pairs island-walled,
BAT 1, GND15 1, SW16 ~0 under a planned pour). Sub-2 floors need capacity,
not ordering: placement-level exit-corridor separation or HDI rules — the
session-13/14 conclusions, now with the constraint quantified.

**Status**: rounds 9-11 are EXPERIMENT-LEVEL (strip + planned + post-pour +
ordering in `scratch/exp_sw_bond_20260612.py`); the shipped capstone flow is
untouched (its floor 2/0 verified this session). Productizing = migrate the
golden recipe to the post-route-pour flow (E5/E6 grader semantics + capstone
updates) — a dedicated session.

## Round 12 measured — ⭐ FLOOR 1 (first sub-2 of the program)

Ground-first probing (generate_inner_links now inserts the IC ground net at
the FRONT of the probe order — its via is the cheapest claim: one barrel, no
exit track, accepted at any clean spot): **1 unconnected / 0 errors**.
Residue = the PMID pad-17 exit alone. GND15 landed at rung2; SYS, SW16
(planned pour) landed; **BAT closed by Freerouting itself** — its ladder
starved but with In2 free the router did its own job. Ordering was NOT
zero-sum after all: ground-first removed a claimant from the contention
window entirely.

## Productization (session 16, branch phase17-s16-postpour-product)

- `stamp_zone_pours` / `stamp_zone_pours_file` (autorouter/fixed_wiring.py):
  post-route pour stamping in the board's own dialect (id-form + net_name,
  or name-form post-SES); + unit tests incl. refill-bonds.
- `planned_pour_outline` (recipes/hot_loop.py): the merged net-pads bbox —
  feed to planned_pours AND stamp verbatim post-route.
- Ground-first probe order in generate_inner_links (round 12).
- NEW freerouting capstone `test_post_route_pour_flow_reaches_floor_one`:
  locks the whole flow (strip In2 → vias → planned inner links with
  rescue-ability order → route → pour island+flood → refill) at ≤1/0.
- Old capstones re-validated with ground-first (their flow probes ground
  first now too).
- The full recipe-schema migration (post_route flag on pours/wide_nets,
  E5/E6 grader semantics) remains the next dedicated session; this PR ships
  the flow as product functions + the strongest gate in the program.

## Round 13 — placement density (the datasheet-comparison lead)

The cross-comparison sheets (renders/phase17_s16_floor_one/
datasheet-compare-2026-06-12/) reduce the remaining datasheet distance to
ONE class: placement density — the DS top layer is tight local power pours
hugging the pin ring; ours routes through wider corridors, the same
looseness that bounds PMID 17. First knob: `rel_anchor_gap_mm` 0.5 → 0.25
on the floor-one flow (tighter has never been measured; 1.0 was measured
superseded in s13). Result: below.

## Rounds 13-14 measured — the last connection becomes a FILL problem

- **Round 13** (`rel_anchor_gap_mm` 0.5 → 0.25): floor 1 held, PMID
  unchanged — its blocker is not the companion gap. Placement tightening at
  the anchor level is NOT the lever (warnings unchanged, no regressions).
- **Round 14** (post-route PMID island on F.Cu, the datasheet's CPMID move,
  priority 5 over the flood): ⭐ **the pad-level airwires CLOSED** — the
  pour attaches pad 17 AND C1.1. The residue transforms into the island's
  own fill split in two (island_removal_mode 1 reports it): the pad-17
  patch threads between barrel voids; the cap-region fill stops at the
  forest edge.
- Outline iteration on the routed board (east/west/ring extensions, ~10 s
  each, no re-route needed): all still split — the patch is enclosed on
  F.Cu.
- Via-pair bridge probes through B.Cu (3 candidates, clearance-prefiltered
  against barrels+pads): ALL short — the corridor is volumetrically
  saturated (In2 link tracks pierce the via pockets; FR's B.Cu C8 route
  crosses beneath). Post-route bridging is measured OUT at standard rules.

**Sharpened next mechanism — fill-channel reservation (build-time):** the
PMID island needs a ≥0.55 mm F.Cu corridor (fill min_thickness 0.25 + 2×
0.15 clearance) from the pad-17 patch to the cap region, preserved while
the via ladders and FR consume the corridor. Concretely: a PMID
"fill-channel" keepout region that generate_inner_links' probes and the
DSN export treat as occupied, so the slot shuffle routes around it. This
is the precise, measured form of the placement-density gap: one reserved
channel ≈ datasheet CPMID continuity ≈ floor 0.

Status: floor stays 1/0 (capstone unchanged); rounds 13-14 experiment-level.

## Round 15 measured — fill-channel reservation v0 NO-GO (2/0, worse mix)

Keepout strip (tracks/vias not_allowed, copperpour allowed) over the
round-14 fill gap, stamped at build time: the PMID island fill STILL splits
(the reserved rectangle approximated round-14's fragment geometry; this
build's pinch points lie elsewhere, and vias placed just OUTSIDE the strip
still pinch the fill with their clearance voids) — and the keepout's
all-layer DSN wall displaced FR into a NEW BTST strand (C8.2 ↔ U1.1).

Third independent confirmation of the user's calibration: post-route and
keepout patches at corridor depth TRADE residues; the corridor geometry —
PLACEMENT — is the root cause. Freerouting cannot compensate, and neither
can copper surgery after the fact.

**Arc close.** Floor stands at 1/0 (PR SR-57 capstone). The mainline moves to
phase 18 — datasheet-style placement
(design/phase18_datasheet_placement_kickoff_2026-06-12.md): P1 pad-column
alignment, P2 ring-tight gaps, P3 pour-first power nets, P4 placement-
fidelity grader. P1+P2 attack the corridor at its source and may obsolete
both the fill channel and parts of the slot shuffle.
