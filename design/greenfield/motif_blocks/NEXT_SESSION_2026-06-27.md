# Greenfield motif-blocks — next-session kickoff (2026-06-27)

**Read first:** `MOTIF_BLOCKS.md` (the two top banners) + `A2_vconf_routing_result_2026-06-26.md`
(the full session-8 writeup). Branch `greenfield-sch-motifs`, HEAD `3ba87bc`, **pushed**.
Sandbox: `experiments/greenfield_sch/`. Run from `kicad_mcp/`:
`.venv/bin/python ../experiments/greenfield_sch/_eval_corpus.py [oracle]`.

## Where it stands (session 8 shipped, all pushed)

The vconf-crossing lethal mass is **down 57%**: corpus **lethal 14→6, hard 7→10**, netlist-whole,
**default path byte-identical**, toy gate PASS. What got there:

1. **Netlist-aware oracle** (`_oracle.py`) — the real safety ship. `score_placement(netlist_spec=)`
   gates a dominant in-process `netlist_broken` term; `build_cluster` backstops the winner with
   kicad-cli (falls back to default if broken). The search is now improvement-or-no-op against the
   REAL gate, not just the geometric lex. Protects every knob.
2. **A2 family REFUTED** (route_vconf 2-D router, deferred-copper, A2b gravity half-split) — kept as
   default-off regression knobs. The lethal mass is perpendicular wire CROSSINGS (netlist-whole), not
   shorts/saturation; routing detours make collinear SHORTS instead. Fix is PLACEMENT.
3. **Geometric net-id** (`_geo_foreign_wires`/`_leg_net_pins`) — replaces the unreliable `wire.net`
   name check; correct foundation, used by the relocation placer.
4. **⭐ Block-relocation placer, GLOBAL** (`route_vconf="relocate"`, `_relocate_vconf_legs_global`) —
   jointly assigns every vconf leg's vertical lane to minimise total (shorts, crossings, pierces),
   leg-vs-leg included; exhaustive per edge-group (≤20k) else ICM. **Eyeball-CONFIRMED win** (U5
   control nets route clean down the right edge; U3 (7,1,5,13)→(4,1,5,13), hard+cosmetic UNCHANGED).
   `_seg_touch` separates collinear/T (short) from perpendicular (lethal-but-whole). Oracle-gated.

## NEXT — in payoff order

> **Session-9 update (2026-06-27):** items #1, #3, AND the U5 residual lethal are **ALL DONE** — U5 is
> now lethal-free (oracle `(0,1,8,19)`). (#3) U4's 3 `label_over_annotation` → band captions to the
> clear left gap. (#1) U5's 3 `wire_through_own_power_body` → RE-ORIENT the pierced glyph
> (`_reorient_pierced_glyphs`): the serializer draws the `+5V` text along `outward`, so turning the glyph
> perpendicular to the corridor wire clears it. (residual lethal) U5's `inter_net_wire_overlap` →
> SNAP relocation lane candidates to the emit grid (`lane_x = _snap(...)`): two legs were scored as
> distinct lanes but serialized onto the same grid line. **Default corpus 14/7 → 14/4; oracle 6/10 →
> 5/4.** The ONLY oracle lethals left are U3's 4 out-of-scope-buck crossings; the 4 HARDs are all the W6
> `cluster_bbox_overlap` seam.

**NEW TOP ITEMS (session 10):**
- **U3's 4 LETHAL crossings** — the last lethals in the corpus. Per the A2 result + session-8 notes
  these are the U3-LEFT out-of-scope buck (SW / +3V0 perpendicular crossings); memory flagged them
  "out-of-scope buck", so confirm whether they're in-scope to fix or a fixture artifact before investing.
- **W6 `cluster_bbox_overlap` (×4, the only HARD class left, every cluster)** — STRUCTURAL: the
  fanned-block cluster bbox overlaps the IC cluster bbox. Seam-stitching (the W6 backlog item); not cheap.

1. ~~**Close the U5 residual by moving the BODY**~~ — **DONE session 9.** Two parts: (a) the HARDs via
   `_reorient_pierced_glyphs` (relocate-path post-pass — turn a corridor glyph perpendicular to its
   wire, not a block-slot move); (b) the residual LETHAL via lane-snap (`_snap(lane_x)` in the global
   solver's candidate loop, so the model matches the grid-snapped artifact). U5 relocate
   `(1,4,8,20) → (0,1,8,19)`, eyeball-confirmed, default byte-identical. The block-slot-candidate idea
   was NOT needed — kept in reserve.
2. **Widen the lane grid / verify other clusters.** `_LANE_FRACS` is 7 points. ⚠ NOTE session 9: the U5
   residual was NOT a grid-density problem but a model↔artifact SNAP bug (lanes scored unsnapped, emitted
   snapped) — fixed by snapping the candidate `lane_x`. A denser grid is now LOWER value; the snap also
   means denser fractions just dedupe to the same grid lines. Still worth running the relocate oracle on
   the toy + any new fixtures to confirm no regression.
3. **A3 hard defects** (the other lever, independent of vconf): 4 `cluster_bbox_overlap` (STRUCTURAL —
   the fanned-block cluster overlaps the IC cluster bbox; a W6 seam-stitching concern, may not be cheap)
   + ~~3 U4 `label_over_annotation`~~ **DONE session 9** (band output-cap captions pinned into the clear
   left gap via `annotation_hints`; `_crowded_vout_cap_band` in `motifs.py`). The `cluster_bbox_overlap`
   one (each cluster carries it) is now the only A3 HARD left — it's the W6 seam concern, NOT cheap.
4. **Consider promoting `route_vconf="relocate"` toward default** once the body-move closes the hard
   regression — right now it's oracle-gated/default-off. Would need a golden re-baseline.

## Guardrails (unchanged, do not violate)

- Every candidate SCORED via the netlist-aware oracle (full production lex + netlist). No eyeballing
  the pick — but ALWAYS open the PNG to sanity-check (the session-8 lesson: the greedy relocation was
  a lex-win but eyeball-trade; the global form is a real win — the render is what told them apart).
- DEFAULT path BYTE-IDENTICAL (verify toy gate + non-oracle corpus 14/7).
- Don't re-tune global `_GAP`/`_STEP` (refuted session-4) and don't reopen the A2 routing family
  (refuted three ways — it's placement, not routing).

## Key files (`experiments/greenfield_sch/`)

- `motif_blocks.py` — `_relocate_vconf_legs_global` (+`_leg_lane_cost`/`_legs_pair_cost`/`_seg_touch`/
  `_leg_around_segs`), `_geo_foreign_wires`/`_leg_net_pins`/`_foreign_pin_pts`, `route_deferred_legs`,
  `fanout_place` (the `route_vconf` stash + `lane_order="conflict_outer"`).
- `_oracle.py` — `score_placement(netlist_spec=)` + `_netlist_broken`.
- `_eval_corpus.py` — STRATEGIES list (relocate candidates) + kicad-cli backstop in `build_cluster`.
- Renders: `kicad_mcp/renders/schematic/2026-06-26/relocation/` (U5 default vs global).
