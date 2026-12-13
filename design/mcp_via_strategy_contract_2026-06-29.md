# MCP via-strategy contract — HDI/microvia via-in-pad escapes (2026-06-29)

**Branch:** pcb-pipeline-dev. **Companion to:** `tps65263_routing_residual_2026-06-29.md`.
**Driver:** the via-in-pad escapes (multi-rail wide-net `via_in_pad_fanout` + external-FET
`gate_escape`) stamp **microvia-class** vias (0.30 mm Ø / 0.15 mm drill) that violate the
`jlcpcb_4layer` standard-via profile (min Ø 0.60 / drill 0.30 / annular 0.13). Question
raised: *through the MCP, how does the consumer learn the board needs microvias vs. get the
option to use standard vias?*

## What shipped (pieces 1+2 — the user-facing contract)

The escapes were previously **auto-enabled** (gate-escape on any recognized external
half-bridge) and **invisible** — the consumer saw only raw annular/drill/via_diameter DRC
violations, with no opt-out and no label. Now:

1. **Standard vias are the default.** `build_project` gained `hdi_via_escape: bool = False`
   (exposed on the MCP tool). When off, BOTH microvia levers are suppressed
   (`via_in_pad_fanout=""`, `gate_escape=False`) — a master switch — so an MCP consumer
   gets a standard-4-layer-manufacturable board by default. tps59124 default: **0 microvias,
   no via-spec DRC errors** (was 12 auto-stamped microvias).
2. **Explicit opt-in.** `hdi_via_escape=True` re-enables the escapes (gate-escape then
   auto-recognizes a half-bridge; `via_in_pad_fanout` honors the caller's mode).
3. **Honest structured signal.** When an escape fires, `result["layout_recipes"]` carries
   `requires_hdi: true` + `microvias_stamped: N` (helper `_mark_hdi_report`). So the agent
   can tell the human: *"routes fully but needs an HDI/microvia process (extra cost), or
   rebuild without `hdi_via_escape` for standard vias with N more unrouted nets."*
4. **Documented** in the MCP `build_project` docstring (server.py).

Tests: `test_gate_escape.py` updated (default→no stamp; HDI→stamp + `requires_hdi`),
`max38641_build.py` + `test_vip_wide_escape.py` updated for the opt-in; 18 build-dependent
contract tests green. The gallery (`render_nogold_wiring._route_plan`) sets
`hdi_via_escape=True` for all bucks so the corpus routes WITH the escapes (gate-escape
tps59124 13→11, wide-vip tps65263 11→6→5 preserved).

## Piece 3 — DONE (microvia typing, both escapes), 2026-06-29 PM-4

Both via-in-pad escapes now stamp a **laser microvia** (`(via micro …)`, KiCad's bare-token
form — verified against PCB_VIA::Format, NOT `(type micro)`) spanning **F.Cu↔In1.Cu**, and
the HDI board emits matching microvia design rules in its `.kicad_pro`, so the boards are
genuinely DRC-clean under realistic fab limits instead of carrying 39 (tps65263) / 12
(tps59124) phantom standard-via violations.

- **Infrastructure:** `_via(micro=)` emits the bare `micro` token + adjacent span;
  `stamp_fixed_wiring(via_micro=, via_layers=)` threads it; `board_spec.FabProfile` gained
  `min_microvia_diameter_mm`/`min_microvia_drill_mm` (jlcpcb_4layer/6layer = 0.20/0.10);
  `board_spec.hdi_design_rules(board)` builds the `.kicad_pro` `design_settings.rules`
  (microvia min-geometry + a 0.075 mm microvia annular floor + microvia-compatible via-Ø),
  emitted by `build_pro(design_rules=…)` ONLY for HDI boards (standard `.kicad_pro`
  byte-identical → golds safe).
- **3a (wide-vip, tps65263):** micro F.Cu↔In1.Cu (In1 free — recipe pours GND on B.Cu).
  FR-revalidated ×3: **5/5/5 unrouted, DRC clean, viaSpec(HDI)=none** — routability-NEUTRAL
  vs the old through-via, but now manufacturable (39 via-spec errors → 0).
- **3b (gate-escape, tps59124):** the contract doc's earlier premise — *"tps59124's In1 is the
  GND plane, so a microvia can't help"* — **was WRONG.** tps59124's recipe pours GND on B.Cu
  only (its own `pour_specs`), so In1 is FREE, same as tps65263. The gate-escape now stamps
  micro F.Cu↔In1.Cu too (guarded by a `_poured_layers` In1-free check so a future In1=plane
  half-bridge falls back to the through-via). FR-revalidated ×3: **8/8/8 unrouted, DRC clean,
  viaSpec(HDI)=none** — manufacturable (12 drill_out_of_range → 0), and ≤ the prior
  through-via residual (~11). Routing on the free In1 layer beats escaping across the B.Cu
  GND pour.

The original (now-superseded) piece-3 analysis follows for the record.

## (Superseded) What is NOT done (piece 3) — and why it's a design fork, not a mechanical edit

The plan also called for stamping the escape vias as `(type micro)` + modeling microvia
rules in the fab profile so the DRC reads them under the correct (HDI) rules instead of as
standard-via violations. Investigation found this is **not a clean drop-in**:

- A 0.15 mm drill is **below the mechanical drill minimum (0.30 mm)** — so these vias can
  only be **laser microvias**, and in KiCad a microvia **must span a single adjacent layer
  pair** (e.g. F.Cu↔In1.Cu), never a full F.Cu↔B.Cu through-via.
- The **wide-vip** (tps65263) escape works as a microvia: tps65263's recipe pours only GND
  on B.Cu, so **In1.Cu is free** — a F.Cu↔In1 microvia drops the wide net onto a routable
  inner layer. ✅ micro-typeable (needs FR re-validation: the via reach changes from B.Cu to
  In1.Cu).
- The **gate-escape** (tps59124) escape currently uses a F.Cu↔**B.Cu** through-via to reach
  a free layer for the gate/PGND nets, because tps59124's **In1.Cu is the GND plane** (the
  standard 4-layer pour). A microvia could only reach In1 (the GND plane) → the gate net
  would have nowhere to route → **breaks the escape**. Worse: its current 0.15 mm drill on a
  F→B span is itself a **manufacturability fiction** (laser drill can't span F→B; mechanical
  drill can't be 0.15) — it routes in the simulator but is not buildable as drawn.

So piece 3 is genuinely board-dependent: micro-type the wide-vip (In1 free) + FR-revalidate;
and for the gate-escape, the deeper question is *how to escape the gate nets to a genuinely
free, reachable layer with a manufacturable via* (a free inner signal layer, or stacked
microvias, or accept buried-via HDI) — a routing-research sub-project, not a token edit.

## Recommendation / open decision

Pieces 1+2 already deliver the contract's essence: the consumer is **informed** (`requires_hdi`)
and **defaults to standard vias** with an explicit HDI opt-in — i.e. no MCP consumer is
silently handed an unmanufacturable board anymore. Piece 3 (DRC-clean-under-microvia-rules)
splits into: (a) micro-type the wide-vip on tps65263 (tractable, FR-revalidate); (b) rethink
the gate-escape's layer target so it's a manufacturable via (research). Recommend doing (a)
next and scoping (b) deliberately; the pre-existing gate-escape F→B 0.15 via should be
flagged as a known manufacturability defect regardless.
