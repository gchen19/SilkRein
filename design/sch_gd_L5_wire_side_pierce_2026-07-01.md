# sch_gd L5 wire-side — `wire_through_own_power_body` (Phase-A + design, 2026-07-01)

Successor to the L5 negative result (kickoff §12, git `82a6abcc`): glyph RELOCATION can't clear
the pierces; a working L5 needs a **wire-side** lever + scorer-violation-based attribution.
Tracking: SR-102. Target kind: `wire_through_own_power_body` (42 hard, the corpus's biggest mass).

## Phase-A diagnosis

**The pierce (scorer, `boundary_score.py` :1002-1014 / `_glyph_pierce_run_pen` :474-508):** a wire
runs `>0.5 mm` INTO a power symbol's triangle body (both `run` and `pen` exceed
`_GLYPH_PIERCE_MIN_MM=0.5`). Body direction = anchor→box-centre; the glyph box is the symbol bbox
clipped to `±3.4 mm` of the anchor. Same-net is NOT exempt — the own connection wire IS the offender.

**Concrete instances (tps546c25 ×4, tps7h4012 ×4, localized):** every one is a **GND glyph pierced
by GND-net wire(s)**, `run` 0.86–3.40 mm, `pen` 1.27–3.40 mm. Two of tps546c25's are ONE GND glyph
pierced by TWO wires (an anchor junction where GND wires meet, both threading the body).

**Why `glyph_pierce_refine` (production, default-on) leaves them (`power_glyph_refine.py` :342-499):**
it is ROTATION-only — re-faces a glyph so its stub runs `+outward` (away from the pin). It skips a
glyph already at face-pin rotation whose stub still pierces (`if want == rot: continue`, :469), and
reverts any re-face that raises another gated kind (:497). The residual 42 are structural: rotation
can't route the connection clear of the body.

**Attribution (critical):** the pierce `Violation.items = (a.uuid, b.uuid)` is in POOL-INDEX order,
NOT kind order. Resolve each uuid → `Obstacle.kind` via the pool to identify glyph vs wire; and
resolve the wire's SEED (`pwrstub/*` / `flagstub/*` = the symbol's own stub; `wire/{i}` = a routed
net wire) to choose the fix: reroute the glyph's own stub vs reroute a routed GND wire.

## Golden-safety (the hard constraint)

**18 of the 42 pierces are on committed goldens** (four_sided_chip 4, bus_with_third_consumer 2,
crystal_load_caps 2, i2c_bidir_ports 2, indicator_not_anchored 2, dual_ic_star_ground/
dual_ldo_power_tree/mosfet_gate_drive/regulator_with_fb_and_indicator/signal_bus_crossing/
signal_chain_3block 1 each). The lever MUST NOT touch them (`.canon.sch` byte-identity). The
**24 non-golden** pierces are freely attackable: adp5052 4, tps546c25 4, tps7h4012 4, tps61088 3,
lt3045 2, tps59124 2, lm2662/max38641/tlv70033/tps546c23/tps65263 1 each.

**Mechanism (default-OFF combo lever, rebuilt from scratch — the prior shell was fully reverted):**
- Add `l5_pierce_lever: bool = False` to `_run_once` (`glue.py` :283), forward in the 2 re-entry
  calls (:486, :495), keep OUT of both `selection.py` candidate tuples (:30-38, :64-91) so the
  auto-selector never picks it. Goldens' `.combo.json` don't list it → their emits are unchanged.
- Enroll `"l5_pierce_lever": true` only in the 11 non-golden fixtures' `combo` in
  `legibility_floor_baseline.json`; re-ratchet their counts.

## Proposed lever (final-frame wire-side reroute)

The key lesson from the just-failed re-score annotation escape: **a score-gated geometry pass must
score the frame its metric is measured on.** The floor measures the `serialize_to_file` final frame
(destack + relocate_crossing_stubs + center). So the pierce reroute must run THERE, not on
`_run_once` intermediate geometry (the prior L5 attempt's frame was pre-final).

`_relocate_crossing_stubs` (`serialize.py` :351, final-frame, `relocate_crossing_stubs` kwarg)
already reroutes power STUBS clear of foreign-wire crossings by re-enumerating
`_pwr_stub_candidates` against a frozen occupancy and picking the closest collision-free candidate.
**Plan:** add a pierce trigger + reroute alongside it, gated by a geometry marker the combo flag
sets (so it stays combo-gated / golden-safe even though it lives in serialize):
1. `l5_pierce_lever=True` in `_run_once` sets `geometry.l5_pierce_reroute = True`.
2. A pass (extend `_relocate_crossing_stubs` or a sibling `_relocate_pierced_stubs`) runs when that
   marker is set: for each power symbol whose OWN stub pierces its glyph body
   (`_glyph_pierce_run_pen` on `ps.stub` × `_power_glyph_box`), re-enumerate `_pwr_stub_candidates`
   (incl. the reverse/perpendicular `outward_order` exits) and accept the closest candidate whose
   stub does NOT pierce AND collides with nothing — same frozen-occupancy acceptance
   `_relocate_crossing_stubs` already uses. For a pierce by a ROUTED foreign GND wire (not the own
   stub), reroute is out-of-scope for step 1 (flag PLACEMENT-BOUND; a later step can add wire-side
   rerouting of `geometry.wires`, which no serialize pass does today).
3. Accept gate (§3 contract, final-frame): the fixture's legibility tier tuple strictly drops AND
   no golden touched (guaranteed by the combo gate). Because the marker is off for goldens, they are
   byte-identical for free.

**Open risk (from the negative result):** if most residual pierces are the OWN stub at an ALREADY
face-pin rotation, moving the glyph POSITION (not rotation) may still not clear a structurally
forced approach — the pierce may be genuinely placement-bound (needs the part moved, SR-79). Phase-B
step 0 must first classify each of the 24: own-stub-reroutable vs foreign-wire vs placement-bound,
by resolving the wire seed and trying the candidate set on a couple fixtures before building the pass.

## Phase-B step-0 classification (2026-07-01) — the piercing wire is USUALLY a ROUTED FOREIGN wire

Resolved each piercing wire's emit seed (`pwrstub/*`=own stub, `flagstub/*`=flag stub,
`wire/{i}`=routed net wire) on 4 non-golden holders (13 pierces):

| fixture | own-stub (GND) | routed wire (net) |
|---------|:--:|---|
| tps546c25 | 2 | 2 (FB) |
| tps7h4012 | 2 | 2 (COMP, GND) |
| tps61088  | 0 | 3 (SS, SS, ILIM) |
| lt3045    | 0 | 2 (PG) |

**Only 4/13 are the power symbol's own stub. 9/13 are ROUTED signal wires** (FB/COMP/SS/ILIM/PG)
threading a GND glyph body — exactly the case the prior negative result found glyph relocation
cannot escape (foreign wire doesn't follow the glyph, but the safety gate finds no clear glyph
candidate; the area is filled). So a glyph-relocation lever (`_pwr_stub_candidates` reroute, even
final-frame) addresses at most the ~4 own-stub cases plus whichever foreign pierces happen to have
a clear glyph candidate — marginal.

**USER DECISION (2026-07-01): attempt the FULL wire-router lever** — reroute the offending
`geometry.wires` segment off the glyph body (detour around the `_power_glyph_box`), not move the
glyph. No serialize pass mutates `geometry.wires` today; this is new routing territory. Must:
resolve pierce→(glyph box, wire segment) via the scorer violation + pool kind; detour the piercing
segment around the body box preserving endpoints (connectivity) and adding no new crossing/overlay;
gate on a FINAL-frame legibility-tier strict drop; golden-safe via the default-OFF `l5_pierce_lever`
combo flag. Phase-B step-0b (next): dump the piercing-segment topology (endpoints, entry/exit edges,
whether it terminates at the anchor vs passes through) to design the detour.

## Phase-B wire-router — NEGATIVE RESULT (2026-07-01, reverted)

Built the full golden-safe scaffold + a first wire-router: `l5_pierce_wire` combo flag in
`_run_once` (kept out of the selection candidate tuples), a `geometry.pierce_reroute` marker, and a
FINAL-frame serialize pass `_reroute_pierced_wires` (after `_relocate_crossing_stubs`, same pre-centre
frame) that, for each wire segment piercing a glyph body, tries a perpendicular "bump" detour around
the scored body box and accepts the first side that clears a frozen occupancy (bodies / glyphs / pins
/ power stubs / foreign wires) AND re-pierces no glyph — a purely GEOMETRIC gate (mirroring
`_relocate_crossing_stubs`, which sidesteps the re-score frame trap).

The mechanism is sound end-to-end (marker set, pass fires, pierce detected, detour generated, gate
evaluated). But it **clears 0 of 24 non-golden pierces** across all 11 holders. Two walls:

1. **Congestion (the dominant one).** The ILIM pierce on tps61088 (a long horizontal foreign wire
   through a GND glyph) has BOTH bump sides blocked: bump-up (collide=3) hits the glyph's own stub +
   pin; bump-down (collide=1) hits a neighbour. Every one of the 24 is similarly boxed in — a simple
   perpendicular detour has nowhere to go. This is exactly the root cause the prior glyph-relocation
   negative result cited ("the foreign wire follows / the safety gate blocks / the area is filled").
2. **Detection gap.** The pass detected only 1 of tps61088's 3 scorer pierces — the placer-side glyph
   box (`power_symbol_bbox` clipped to ±3.4) diverges from the scorer's obstacle-pool `_power_glyph_box`
   (the same placer-box-vs-scorer divergence that bit the annotation escape). A correct version must
   attribute pierces from the scorer's own violation items, not recompute the box.

**Conclusion — L5's residual pierces are PLACEMENT-BOUND.** Two independent local levers have now
failed on them: glyph relocation (prior) and wire-bump detour (this session), both defeated by
congestion. Clearing them needs either (a) a full **obstacle-avoiding wire router** (multi-bend paths
that route around the neighbours a single bump hits — research-grade, and the detour must still be
pierce/crossing-clean), or (b) **part relocation** (SR-79 — move the host part so the glyph + its
connections have room), which is the more likely real fix given the congestion is structural. A
future attempt should (1) attribute pierces from the scorer violation items (fix the detection gap),
(2) decide own-stub (glyph/stub reroute) vs foreign-wire (glyph relocate OR wire route) per pierce,
and (3) accept that the congested majority likely won't yield without moving parts. Reverted; the
scaffold design above (combo flag, marker, final-frame geometric-gated pass) is the right shell to
reuse. Corpus floor unchanged at 75.
