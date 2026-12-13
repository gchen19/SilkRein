# Kickoff — why does bq25622 leave ~34 nets unconnected? (route-flow investigation)

**Written 2026-06-16.** Entry point for the next session. Came out of tuning
`intent_gap_mm` for the hand-authored corpora (`design/intent_gap_tuning_2026-06-16.md`):
tps25810 wired at gap 0.5, but **bq25622 does not route to floor 0 at ANY gap** —
and the data says this is a *routing-flow* problem, not a placement or gap one. This
is the remaining open thread after the trace-distance / L1-rotation arc shipped.

## What shipped just before this (context)
On `phase19-krt-closure-kickoff` (pushed):
- `c94ad59` edge-of-pad trace distance (`footprint_geom.pad_edge_gap`); suite M3 +
  gaps edge-based.
- `e58c808` **inductor balanced orientation** — L1 → 90° via the full-grid bridge
  path (closes SR-64 for the inductor); caps/taps keep their datasheet axis.
- `a87cb17` result renders; `d25788d` **tps25810 wired at intent_gap_mm 0.5**, bq
  deferred. Contract: `design/placement_solver_contract_2026-06-15.md`.

## The finding (the motivation)
`m5_routability` (the recipe's route flow: pin/SW escapes + return vias →
Freerouting → local power pours → DRC) on bq25622, FR 2.2.4 + JDK 25:

| mode | m5 (unc+drc) | unconnected | drc |
|---|---|---|---|
| D1 (default placement) | 40 | 34 | 6 |
| intent, tight | 40 | 37 | 3 |
| intent, gap 1.0 / 1.5 / 2.0 | 38 / 36 / 36 | 35 / 33 / 33 | 3 |

**~34 of the ratlines are left open regardless of placement or gap.** Intent
clearly *improves the placement* (M1 2.92→1.39, M2 2.64→2.06) — so the ceiling is
**downstream of placement**. (tps61235 and tps25810 both reach floor 0 / m5 = 0 in
the same flow, so the flow works in general.)

## The surprise that narrows it
bq is **not** a 2-layer / no-escape board — the easy explanations are already ruled
out:
- The emitted board is **4 copper layers**: `F.Cu / In1.Cu / In2.Cu / B.Cu`.
- `generate_sw_escape` **does** produce an escape (1 segment); `hot_loop_nets` =
  `[VBUS, PMID, GND]`.
- The circuit is **small**: 12 parts, **11 nets** (`BAT BTST GND PMID REGN SCL SDA
  SW SYS VBUS VPULL`), IC = WQFN-HR18 (`RYK`, 22 pads incl. thermal).

So leaving **34 ratlines** open on an 11-net / 4-layer board is a **systematic
failure**, not "the router gave up on a few hard nets." Something in the bq route
setup is wrong. bq is also the **only** corpus recipe with `keepout` set (`"keepout":
true`) and with `local_power_pours: false`.

## Hypotheses, most-likely first
1. **The DSN export or a keepout blocks almost everything.** bq's `keepout` (the
   only one in the corpus) may be over-broad, or the 4-layer DSN (In1/In2 + the
   WQFN-HR thermal pad) may be malformed so FR can route almost nothing. *Most
   consistent with "34 of ~36 ratlines open."*
2. **Layer / net-class assignment.** On the 4-layer stack, if GND fills In1 and a
   power net In2 and the signal/control nets (SCL/SDA/REGN/BTST) have nowhere to
   escape on F/B, the router stalls. Check the emitted net classes + which layers
   each net is allowed on.
3. **FR silently errored or hit a wall**, returning a partial result with
   `det.ok = True`. Need the FR session log / `.ses` to see what it actually did.
4. **FR pass budget** (`m5_routability` uses `passes: 25, threads: 1, timeout 300s`).
   *Least likely* — 34/36 open looks like "never started," not "didn't finish."

## First moves (cheap → decisive)
1. **Capture the residue + FR log.** Run one bq route and print
   `det["residue"]` (the m5 detail already collects the first 6 unconnected
   descriptions) + keep the FR `.ses`/session log and the `.dsn`. One
   `m5_routability` call with `out_pcb=` set; read the routed board + DRC report.
   *This alone likely names the culprit.*
2. **Open the `.dsn` / routed `.kicad_pcb`** (render or KiCad GUI) — is copper being
   laid at all? Are whole layers unused? Is the keepout covering the board?
3. **Toggle the keepout off** in a one-off build and re-route — if m5 collapses to
   ~0, the keepout is the cause (fix its extent / make it `via_only`, cf. the
   `via_keepout` primitive `acd957e`).
4. **Inspect net classes + layer permissions** in the emitted `.kicad_pro` /
   `.kicad_pcb` for bq (the 4-layer netclass integration is Phase 14d Thread C).
5. Only if 1–4 are clean: bump FR passes / threads, or try FR with the GUI on a
   saved DSN to watch where it stalls (freerouting SKILL.md).

## Definition of done
bq25622 routes to **floor 0** (m5 = 0) in `m5_routability` from the D1 baseline.
*Then* `intent_gap_mm` becomes meaningful — re-run the gap sweep
(`scratch/_tune_intent_gap_20260616.py` already covers bq) to pick the smallest
floor-0 gap, wire `intent_ref` + `intent_gap_mm` into `bq25622.json`, add bq to
`_M5_WIRED` in `tests/test_placement_suite.py`, and handle any between-pins/proximity
test cascade as was done for tps25810 (`_d1_recipe()`).

## Pointers
- Data + repro: `design/intent_gap_tuning_2026-06-16.md`,
  `scratch/_tune_intent_gap_20260616.py` (FREEROUTING_JAVA=…/jdk25/bin/java).
- Route flow: `placement_suite.m5_routability`; escapes
  `recipes/generate_sw_escape` / `generate_return_vias`; the recipe
  `kicad_mcp/authoring/recipes/library/bq25622.json` (note `keepout`,
  `local_power_pours: false`, `wide_nets`).
- bq corpus: `tests/datasets/hand_authored_references/bq25622/` (spec + GOOD board +
  `derived_reference.json`); genuine-part tests `tests/test_bq25622_genuine.py`.
- Prior bq routing context: `LIMITATIONS.md` Phase 19; the bq genuine recipe work
  (`project_phase17_session7_genuine_parts_20260608` memory).
- The freerouting do/don't guide: the `freerouting` skill (SKILL.md).
