# Session handoff — sch_gd Findings A/B/C + orientation merge (2026-06-05)

Reference for the next session. Companion: `design/schematic_writer_architecture_
2026-06-04.md` (the how-it-works map — read its §8 for the open-work list).

## TL;DR

Worked through the Phase B human-review findings (`design/phase_b_human_review_
findings_2026-06-03.md`). Landed **Finding A** (net-aware collinear gate + the
signal_bus fix), **deferred Finding B.1** (load-bearing synthetic net), landed
**Finding C** (decap direct-wire, fully clean via feeder-consolidation), wrote
the architecture doc, then **merged the orientation branch onto placement-wip**
so the unified head carries orientation + the hop + all detectors.

## Branch / commit state

- **`sch-gd-placement-wip`** — the unified head. HEAD = **`3d1b41c`** (the merge).
  - PUSHED through `7170622`. The merge `3d1b41c` is **LOCAL, NOT pushed** (awaiting go-ahead).
  - Worktree: `~/sch-gd-review`.
- **`sch-gd-orientation`** — `ce0d4a6`, fully PUSHED. Now subsumed by the merge;
  keep for reference. Worktree: `~/sch-gd-orientation`.

Key commits on placement-wip (oldest→newest):
| commit | what |
|---|---|
| `fb6f5d9` | Finding A pt1 — net-aware `collinear_wire_overlap_different_net` detector + EXP-D gate |
| `92f5dd7` | Finding C kickoff doc |
| `0592f2d` | Finding C slice 1 — `scorecard._decap_glyph_only` + ratchet `{four_sided:4, mcu:3}` |
| `6d82f30` | Finding C slice 2 — `decap_power_hop` lever (route-gated cap→IC-pin wiring) |
| `7ddf53b` | Finding C slice 2b — feeder-consolidation (collinear-clean) |
| `7170622` | architecture doc |
| `3d1b41c` | **merge** sch-gd-orientation (orient lever + Finding A pt2) — NOT pushed |

On `sch-gd-orientation` (merged in): `3571892` (orient chooser) + `ce0d4a6`
(Finding A pt2: orient gate scores diff-net collinear → signal_bus 2→0).

## Findings status

### Finding A — net-aware collinear short — ✅ DONE
- **pt1 (detector, `fb6f5d9`):** `collinear_wire_overlap_different_net` in
  `layer1_geometry/wire_hygiene.py`; gate `test_exp_d_no_collinear_overlap_diff_net`
  ratchets signal_bus at 2 (gold=0 corpus-wide).
- **pt2 (fix, `ce0d4a6`, now merged):** the orient gate (`_orient_metrics`/
  `_accept` in glue.py) scores diff-net collinear; accepts the Cmcu/Cdac→270°
  flip → **signal_bus 2→0**. Lever-only, default-off.

### Finding B.1 — oscillator per-leg net tag — ⛔ DEFERRED (do not re-attempt as-is)
The synthetic `XTAL:U1` net is **load-bearing**: giving the two legs their real
distinct nets exposes the oscillator to the net-keyed lever-selector + cleanup
and flips crystal_rotated to a worse placement (`wire_through_body 0→2`). It's
**preventive** (`xnet=0` today, no actual masked crossing) and doesn't fix the
user's real U1.8 complaint (= the placement-bound F2 residual = Finding B.3).
Reverted. A real fix needs protecting template-owned wires from the whole
net-keyed pipeline — out of scope for the benefit.

### Finding C — decap direct-wire — ✅ DONE (four_sided fully clean)
`decap_power_hop` lever in `glue._rail_power_net`: wires each decoupling cap to
its nearest same-net IC power pin; **route-gated** (clean route + no collinear
overlap with an existing wire); **feeder-consolidation** suppresses the hopped IC
pin's glyph (cap keeps its glyph; IC fed via IC→hop→cap→cap-glyph→rail).
- four_sided: `glyph_only 4→0`, collinear `5→0`, no rakes, ERC unchanged.
- mcu: `glyph_only 3→1`, collinear `3→0`.
- Default-off byte-identical. Detector `scorecard._decap_glyph_only` + ratchet.
- ⭐ Slice-3 "pair with orientation" hypothesis was **REFUTED**: the same-net
  residual was a hop-WIRE-on-glyph-STUB doubling (dedup_collinear is blind to
  stubs), fixed by feeder-consolidation, NOT orientation. The route-gate is what
  kills the DIFFERENT-net shorts.

## Verification (merge is fully gated)

All on the merged branch `3d1b41c`:
- `test_connection_aware_orient` + `test_sch_gd_scorecard` + `test_corpus_erc` = **80 passed**.
- `test_sch_gd_scaffold` (EXP-D) + `test_grid_snap` + `test_pool_from_geometry` = **258 passed**.
- Both levers default-off byte-identical (9 orient off-identity tests pass).

## Renders (evidence)

- `kicad_mcp/renders/phaseC-feeder-hop-20260604/` — four_sided/mcu default vs hop.
- `kicad_mcp/renders/merged-orient-hop-20260605/` — signal_bus/opamp default vs
  orient; four_sided default/hop/orient+hop; mcu default/hop (+ crops). Eyeballed:
  opamp orient clears the pin-column rakes; four_sided caps wire to pins + feeder
  glyph (gold pattern).

## Recurring lessons (the through-line)

1. **`WireSeg.net` is a scoring annotation, not connectivity** (KiCad bonds by
   coordinate) — but scorers/cleanup key on it, so changing a wire's net silently
   changes selection/placement. (B.1's load-bearing synthetic net.)
2. **Power-symbol stubs are NOT `geometry.wires`** — `dedup_collinear` + the
   net-aware geometry detectors can't see wire-vs-stub overlaps; only the file
   detector can. Fix at the glyph level (consolidation), not wire-dedup. (C 2b.)
3. **The route-gate kills different-net shorts; feeder-consolidation kills
   same-net doubling. Orientation addressed neither** — don't reach for it when
   the lever is route/glyph management.
4. **Detector-first**: land a gold-vs-ours metric + ratchet before the fix.
5. **Default-off + byte-identical** is the safety contract for every new lever.

## Next-step candidates (pick up here)

1. **Push the merge** `3d1b41c` (awaiting user OK) — makes placement-wip the
   unified head.
2. **Promote the decap hop**: drive mcu's last `glyph_only` residual to 0 (a cap
   with no clean-hoppable IC pin — needs a placement/feeder tweak), then make the
   hop default-on or lever-selected and tighten `_DECAP_GLYPH_ONLY_CEIL`→{}.
3. **Promote the orient lever**: blocked on its O(N²) emit-and-score gate — needs
   the in-memory honest-pool re-score (`build_pool_from_geometry` +
   `IncrementalScorer` exist). Once it's cheap, add to `_AUTO_LEVER_CANDIDATES`
   so opamp/four_sided/signal_bus wins are selected by default.
4. **QFN internal pin-label crowding** (visible in four_sided renders — the IC
   body's pin names overlap). A placement/label problem, orthogonal to C.
5. **Finding B.3** — the F2 placement-bound residual (crystal_rotated U1.8 GND
   stub × XTAL bus) — the user's actual oscillator complaint; needs re-placement.
6. **Finding D** — analog idioms (opamp inverting-amp arrangement) + decap-bank
   consistency (dual_ldo).
7. **Metric north-star** — the lex tuple is a ratchet, not a legibility objective
   (Spearman −0.16); `gold_oracle_tiers` recalibration (`sch-gd-metric-
   recalibration`, default-off) is the lead.

## How to run (environment)

- Venv: `~/SilkRoute/kicad_mcp/.venv/bin/python` (has deps).
- Run against a worktree: `PYTHONPATH=<worktree>/kicad_mcp <venv-python> …`
  (e.g. `PYTHONPATH=~/sch-gd-review/kicad_mcp`).
- Corpus: `kicad_mcp/tests/datasets/hand_authored_references/<fixture>/{spec.json,
  hand_wired.kicad_sch}`. 8 fixtures.
- ⚠ The orient gate is O(N²) → `test_connection_aware_orient.py` ~14 min;
  `test_sch_gd_scaffold.py` ~30 min. Budget for slow gates.
- ⚠ `run_on_spec(spec)` bare = auto-selects levers (slow); pass any explicit
  lever kwarg to bypass selection (single-candidate, byte-identical).
