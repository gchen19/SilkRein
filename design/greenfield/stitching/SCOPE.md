# Cluster stitching — scoping doc (DESIGN ONLY, do not implement yet)

**Status:** scope/plan for review. Written 2026-06-21 after the E-A1/E-A2/E-3a + reconcile
work landed (`origin/greenfield-sch-motifs` `6bb7903`) and the per-cluster renders reviewed
clean. Decision pending: build vs. defer.

## 1. Goal
Go from **legible isolated clusters** (what greenfield produces today) to a **complete,
legible, connected multi-sheet schematic** of a real design — emitting the inter-cluster
connections with the right label scope (power symbol / global label / hierarchical sheet pin /
local) *depending on the chosen schematic hierarchy*. solar_charger is the testbed: 12 clusters
that should reassemble into the original board's connectivity.

## 2. The data reality (measured, not assumed)
From the extraction + cluster assignments (`_validate_solar_clusters_2026-06-20.py` →
`CLUSTERS`/`EXTRACTED`):
- **12 clusters:** `u1`(MCU/controller hub), `u2`(TPS61235 boost), `u3`(BQ25622 charger),
  `u4`(MAX38641 buck), `u5`(TPS25810 USB), `u6`,`u7`,`u8`, `j1`,`j2`,`j5`,`j6`(connectors).
- **39 of 114 nets are cross-cluster** (the stitch points). They classify cleanly:

  | Tier | Span | Examples | Target primitive |
  |---|---|---|---|
  | Global power | 3–12 clusters | `GND`(12), `+3V0`(10), `+5V`(4), `+VSYS`(4), `+BATT`(3), `VBUS`, `+VDC`, `+3V0_Display` | **power symbol** (already PowerSym in IR) |
  | Named inter-sheet signal | 2–3 clusters | `BQ25622_{STAT,CE,PG,QON,INT,I2C_*}`, `TPS25810_{FAULT_N,LD_DET_N,UFP_N,CC_POL,CHG_EN,CHG_HI_EN}`, `DISPLAY_*`, `FT6336U_*`, `TPS61235P_*` | **global label** (flat) or **hierarchical label + sheet pin** (hierarchical) |
  | Local | 1 cluster (75 nets) | per-motif nets | plain wire / `emit_label` |
  | Split-net artifact | cross-cluster `Net-(X-PadN)` | `Net-(D4-Pad2)`, `Net-(U2-Pad7)`, `Net-(J8-Pad*)` | **name & merge** (same bug the reconcile barrier fixed for u3, globally) |

- **Topology = star around `u1`.** Almost every named signal net has one node in `u1` and one
  in a peripheral cluster. This makes the hierarchical model natural: `u1` is the root-ish hub;
  peripherals are leaf sheets whose interface = their stitch nets.

## 3. What ALREADY exists (do NOT rebuild)
- `sch/emit.py`: `emit_global_label`, `emit_hierarchical_label`, `emit_label` — all three label
  scopes emit correctly today.
- `sch/hierarchy.py` `build_multi_sheet_project` (Phase 4b-3): partitions a CircuitSpec by
  sheet, computes `_cross_sheet_nets`, emits the root `(sheet …)` blocks + per-sheet
  hierarchical/global labels per `NetSpec.net_style`. Power nets already treated as globally
  connected (no hier label needed). Default R9 = globals (no root-sheet pin plumbing).
- `project_writer.py`: sub-sheet UUID/`(sheet …)` plumbing in the `.kicad_pro` + root `.kicad_sch`.
- `authoring/__init__.py` `build_project`: already splits overflowing designs into sub-sheets
  and calls `build_multi_sheet_project`.
- `sch_extractor.py`: already classifies each net's style ("hierarchical"|"global"|"local",
  `_STYLE_RANK`) when READING a schematic — the reverse of what we need, but the rules transfer.

## 4. The actual gap
1. **sch_gd ↔ multi-sheet divorce.** The legible per-cluster layout (`auto.auto_build_best` +
   `serialize`, the whole greenfield motif stack) is NOT wired into `build_multi_sheet_project`
   (which uses the older 4a placer). Each sub-sheet should be a sch_gd-placed cluster.
2. **Partition is capacity-based, not semantic.** Today sheets split on overflow; we want
   one sub-sheet per *cluster* (the assignment map already exists).
3. **Forward scope classifier.** The extractor classifies on read; we need a forward rule:
   given a stitch net + its span + name, choose power-sym / global / hierarchical / local.
   §2's table IS the rule; needs codifying + a flat-vs-hierarchical mode switch.
4. **Exit-port → interface mapping.** `build_subspec`'s cut already yields exit ports (nets
   reduced to in-cluster nodes). Those are exactly each sheet's interface; map them to sheet
   pins (hierarchical) or matching global labels (flat).
5. **Global split-net reconcile.** Generalize `reconcile_split_pin_nets` (currently u3-local)
   to the whole board so the `Net-(X-PadN)` cross-cluster artifacts merge to their named nets
   before stitching.

## 5. Design
### 5a. Net-scope classifier (forward) — `classify_net_scope(net, span_clusters, mode) -> Scope`
- `GND` and `+`-prefixed / power-flagged nets → **POWER_SYM** (regardless of mode).
- span == 1 → **LOCAL**.
- span ≥ 2 and `mode == "flat"` → **GLOBAL_LABEL** (lighter; no root-pin plumbing — matches the
  4b-3 R9 default that already works for solar_charger).
- span ≥ 2 and `mode == "hierarchical"` → **HIER_LABEL** on each sheet + **sheet pin** on root.
- `Net-(X-PadN)` spanning clusters → run global reconcile first; if it resolves to a named net,
  reclassify; if genuinely a 2-node inter-cluster net, treat as its tier by span.
- Decision lives in the IR/assembly layer, consumed by the existing emit_* primitives.

### 5b. Hierarchy mode (the "depending on schematic hierarchy" axis)
- **flat:** every sheet is a page; cross-sheet nets are GLOBAL labels + power symbols. Simplest,
  already the working 4b-3 default. Good first target.
- **hierarchical:** root sheet holds `(sheet …)` boxes for each cluster; interface nets become
  sheet pins ↔ hierarchical labels. More faithful to how a human drew solar_charger; more
  plumbing (root-pin slot layout — `_emit_root_sheet_block` already has the scaffold).

### 5c. Assembly pipeline
`board spec → global reconcile → per-cluster cut (build_subspec) → per-cluster sch_gd place
(auto_build_best+serialize) → classify stitch nets → emit each sheet (cluster layout + interface
labels) → emit root (flat: just pages; hierarchical: sheet boxes + pins) → project_writer`.

## 6. Slice plan (each shippable + gated; renders + eyeball every slice)
- **S0 — global reconcile + stitch-net census (no emission).** Generalize
  `reconcile_split_pin_nets` board-wide; assert the 39 stitch nets resolve to the 3 clean tiers
  (no leftover cross-cluster `Net-(X-PadN)`). Gate: census matches §2; u3-local reconcile
  unchanged.
- **S1 — two-cluster flat stitch.** Smallest real case: `u5`(TPS25810) ↔ `u1`(its 6 signals) +
  shared rails, FLAT mode (global labels + power syms). Gate: netlist of the stitched pair ==
  the union of those two clusters' nodes in the original extraction; render both pages, eyeball
  the global labels line up; no new lethals beyond each cluster's known debt.
- **S2 — classifier + all-flat board.** Codify `classify_net_scope`; emit all 12 clusters flat.
  Gate: full-board netlist == original solar_charger netlist (the real correctness bar — every
  inter-cluster connection reconstructed); per-sheet floors == the standalone-cluster floors
  (stitching must not regress in-cluster legibility).
- **S3 — hierarchical mode.** Root sheet with `(sheet …)` boxes + sheet pins for the named
  signal tier; power stays global. Gate: KiCad opens the hierarchy; netlist still matches;
  root-sheet readable (sheet boxes don't overlap, pins ordered).
- **S4 — interface legibility.** The stitch labels are new clutter surface — extend the
  clutter/oracle floors to score cross-sheet label placement (global-label crowding at sheet
  edges; sheet-pin ordering). Likely reuse the port-label tier (`LabelGlyph.is_port`, Scope D).

## 7. Verification (the bar)
- **Correctness:** stitched full-board netlist == original solar_charger extracted netlist
  (node-set equality per net, after reconcile). This is the non-negotiable gate — stitching is
  only "done" when it reproduces the real connectivity.
- **Legibility:** each sub-sheet's clutter/oracle floor ≤ its standalone value (no regression
  from stitching) + a new cross-sheet interface floor (S4).
- **Eyeball:** render every sheet + the root; global labels/power syms/sheet pins land where a
  human would draw them. Open the PNGs (don't trust floors — they don't gate netlist, the u3
  lesson).

## 8. Open questions / risks
- **u1 hub size.** u1 touches ~all signal nets; its sheet interface is large. Does the sch_gd
  placer lay out u1 legibly with ~20 interface labels? (Validate early — it's the crux sheet.)
- **Data-blocked clusters.** u3/u5 stay netlist-broken standalone; does stitching (real
  cross-sheet nets) actually *fix* their unconnected pins (the cut was the cause)? Plausibly S2
  improves them — worth measuring. If so, stitching subsumes the reconcile barrier.
- **flat vs hierarchical default.** flat is working-today + simplest; recommend flat first (S1/S2),
  hierarchical as S3 once correctness is proven.
- **Scope of the split-net reconcile.** Board-wide reconcile could over-merge; keep the
  conservative anchor-pin match from the u3 version, just unscoped.
- **Corpus:** clusters have NO hand references → can't calibrate stitched-sheet legibility to a
  human ceiling. A thin slice of the "better corpus" direction (hand-draw 1–2 stitched sheets)
  would calibrate S4. Cross-link to that direction if pursued.

## 9. Recommendation
Build **S0 → S1 → S2 (flat)** first — that reaches *a correct, connected, legible full-board
schematic* and proves the marriage of sch_gd placement + 4b-3 assembly. Defer S3 (hierarchical)
and S4 (interface floor) until flat correctness is banked. Estimated S0–S2 is the bulk of the
value; S3/S4 are polish/faithfulness.
