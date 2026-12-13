# Next-session kickoff — tps65263 spoke SHIPPED (placement done); routing residual is the frontier

**Branch:** pcb-pipeline-dev. **Supersedes:** `placer_next_session_kickoff_2026-06-28-silk.md`.
**Read first:** this + `design/rank_wrapping_2026-06-29.md` + `design/tps65263_routing_residual_2026-06-29.md`.

## Push state
**origin/pcb-pipeline-dev = `097922a8`** (HEAD), everything PUSHED, working tree clean.
Untracked & not mine, leave alone: `solar_charger/Components/tps22917.pdf`, the
`references/KiCadRoutingTools` submodule working-tree dirt (parallel session). Don't
commit a KRT bump without the two-step co-dev flow. A parallel session pushes to this
branch too — `git pull` / rebase before committing.

## What shipped this session (item #1 = tps65263 per-channel SPOKE — CLOSED on the placement side)
7 commits `8aeb5d9e`→`097922a8`:
| commit | what | measured |
|---|---|---|
| `8aeb5d9e` | rank-wrap lever — wrap an overflowing `side_hint` row into deeper radial RANKS instead of cramming past the corners; opt-in `BoardPlacerConfig.rank_wrap_overflow` | tps65263 knot → clean cross/spoke, silk 0 |
| `52b16caa` | per-rank **cumulative** depth (not global `2·max(u_half)`) | tighter spoke, less board growth |
| `df1c0d1d` | **role-aware** rank ordering (`_RANK_ROLE_PRIORITY`: resistor 0 innermost … inductor/output 4 outermost) | KRT failed nets: interleave 2 (broke FB1/FB2) → role-aware 0 |
| `ed2bb4ce` | FR ground-truth verdict | RELAX 13 = SPOKE 13 unrouted, both clean ⇒ **routability-NEUTRAL** |
| `097922a8` | **recipe re-hint** — ch1/ch2 FB/COMP/SS were hinted N but their pins are E/W; re-hint to E/W (match ch3) | resistors 5-8mm → 2mm from pins; **FR residual 13 → 11** stable, clean |

**GATED to the multi-rail recipe** (`_route_plan` sets `rank_wrap_overflow=True` only when
`rec._multi_rail_note`, i.e. tps65263) because un-gated it regressed bq25622 side-fidelity +
a tps59124 short (non-local legalizer reflow). Gold-safe by corpus `(at xyz)` hash (only
tps65263 changes). Tests: `test_rank_wrap.py` (4) + 37 tps65263-touching tests pass.

## Standing lessons (this session)
- **Judge a placement lever by `diagnose_routability`/FR, NEVER eyeball+DRC alone.** The blind
  interleave spoke looked great + was DRC-clean while silently breaking FB routing.
- **KRT 0-failed ≠ FR win.** KRT routes worse than FR; it's a signal, not proof. Confirm with FR.
- **Off-the-shelf routing-remediation flags are PER-PACKAGE-tuned.** `wide_net_escapes` /
  `inner_links` (BQ-tuned) REGRESS tps65263 (13→29, +7 shorts). Never enable blind.
- **Diagnose a routing failure GEOMETRICALLY first** (companion→pin distance). The COMP/SS/FB
  "congestion" was actually a recipe data bug (companion on the wrong edge).
- The spoke is routability-NEUTRAL — its value is eyeball/legibility/manufacturability-floor
  (item #1's stated goal), not a route improvement. Don't oversell it.

## NEXT — the genuine frontier (priority order)
1. **The 11-unrouted residual = wide power-net IC-pad escapes** (LX1/LX3, VIN, VOUT1/2/3 — FR
   routes the track but can't make the fine-pitch attachment to the IC pad). This is
   per-package routing research: tps65263-specific escape geometry (narrow stub or via-in-pad),
   **DRC-oracle-filtered against the spoke** so it doesn't short (the BQ dogbone does). Validate
   each candidate by the FULL build→route→refill→count loop — a stamp-clean probe is blind to
   router displacement (session-14 BQ lesson). Verify on a QUIET box (load <1, `pgrep -af
   'freerouting|fr_bench'` empty — [[feedback_no_concurrent_freerouting]]); FR ~3 min/route.
2. **SS caps still ~6mm out** (role `decouple`→rank 1 on the now-fuller E/W edges). Minor; the
   SS net is GND-side. Bump `SS` priority or give it its own edge only if it ever blocks routing.
3. **Re-confirm the 11 across FR jar 1.9.0 vs 2.2.4** before deep investment — 1.9.0 routes some
   dense nets 2.2.4 refuses (freerouting skill).
4. **Or pivot off tps65263 entirely** — its placement is done and the residual is hard routing
   research. The other no-gold corpus boards (adp5052 multi-rail, tps546c23 BOOT) may have
   cheaper placement wins. adp5052 also overflows (4 edges) but is NOT gated for rank-wrap yet
   (no `_multi_rail_note`); if its signal nets route fine, leave it; if not, consider the same
   re-hint + gate audit.

## Harnesses (gitignored `kicad_mcp/scratch/`)
- `_residual_detail.py` — route tps65263 spoke + dump every unconnected item by net (the residual breakdown).
- `_fr_ab.py` / `_fr_count_only.py` — FR A/B relax-vs-spoke / N-sample residual count (sequential, no concurrent FR).
- `_routability_ab.py` — KRT `diagnose_routability` A/B (read-only, fast, no FR).
- `_signal_geom.py` — companion→pin distance per failing signal net (the wrong-edge-hint diagnostic).
- `_fr_remediation.py` — tries `wide_net_escapes`/`inner_links` (both REGRESS — don't re-run blind).
- `_hash_placed_corpus.py` — corpus `(at xyz)` hash for the gold-safety no-op proof.

## Verify commands
- Placement spoke eyeball: `renders/pcb/2026-06-29/tps65263_roleaware_2026-06-29/`.
- Gate proof: tps65263 wraps, others relax — `scratch/_check_gate.py`.
- Tests: `cd kicad_mcp && .venv/bin/python -m pytest tests/test_rank_wrap.py tests/test_pad_short_guard.py tests/test_ref_silk_deoverlap.py -q`.
- FR (quiet box only): `.venv/bin/python scratch/_fr_count_only.py 3`.
