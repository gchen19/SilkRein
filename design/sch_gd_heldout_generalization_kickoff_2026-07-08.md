# Next-session kickoff — sch_gd routing-at-scale (epic SR-188)

**Status 2026-07-08:** the held-out generalization corpus is built and has *proven*
the sch_gd motif solver does not survive real designs. The next activity is to attack
the shared root cause: **routing collapses at scale (SR-197), which drags correctness
down with it (SR-196) and, with big synthesized symbols, crashes placement (SR-195).**

Start here. Everything below is verified (extractor faithfulness confirmed against
source boards; reproductions run by hand).

> **UPDATE 2026-07-08 (session 2) — SR-195 + SR-196 SHIPPED (local commits on this
> branch, UNPUSHED):**
> - **SR-195 placement crash guard** (`aed85167`): `solve_layout` now detects
>   spring divergence (coord past `_DIVERGE_MM`=1e5 mm) and falls back to the
>   seed placement + a final non-finite sanitizer — it is now TOTAL. **kit
>   (NaN) and interf_u (OverflowError) both build now.** Byte-identical
>   (`emit_golden_fast` 17/17); `placement_suite` 54 pass; gated by
>   `tests/test_placement_divergence.py` (fast, synthetic `k_spring` overshoot).
> - **SR-196 netlist-safe unconnected pads** (`044eb2a4`): a single-pin
>   `unconnected-(...)` net now emits a `(no_connect)`, not a label — the slid
>   label + stub was landing on `Net-(J1-Pad11)`'s collapse bus and fusing J1
>   pads 8/10/11/12. **sonde_u now round-trips `netlist_ok=True`, ERC 0/0**
>   (bonus: 53→37 labels). Byte-identical goldens; gated by
>   `tests/test_unconnected_pin_no_connect.py`. No fixture uses the convention.
> - **Remaining primary lever = SR-197 (routing at scale, front (a)).** SR-196's
>   *specific* short is closed, but the general routing collapse (0 wires / all
>   labels at density) is still open and is the real generalization work.
> - Refreshed scorecard rows: bq25622 ✅ / esp_prog ✅ (unchanged, no
>   regression), sonde_u ✅ netlist_ok, interf_u builds (slow SR-197), kit builds
>   (slow SR-197). tigard not re-run.

---

## 1. Where we are

- **Epic SR-188** — validate motif-solver generalization beyond the ≤30-part tuning corpus.
- **Corpus + extractor DELIVERED** on branch `feat/sch-gd-heldout-corpus` (pushed,
  commit `cb18bd29`, off main `fe61804a`, additive-only):
  - `kicad_mcp/kicad_mcp/authoring/sch_gd/pcb_to_spec.py` + `kicad_mcp/scripts/pcb_to_spec.py`
    (`extract` / `validate` / `corpus` CLI) — `.kicad_pcb → sch_gd spec`, reuses KRT
    `kicad_parser.parse_kicad_pcb`. 19 tests in `tests/test_pcb_to_spec.py`.
  - `kicad_mcp/tests/datasets/held_out/` — 6 KRT boards as `spec.json` + `provenance.json`
    (+ `fidelity: full|placement-only`), `README.md` (HARD RULE: never tune a lever or
    record a golden on these — they are the test set).
- **`kicad_demos`** copied to `~/SilkRoute/kicad_demos/` (341 MB, gitignored,
  18 projects / 115 sch). Ships the **hand-drawn schematics for `kit-dev-coldfire-xilinx`
  and `interf_u`** — human references for the two hardest boards.

## 2. The result — held-out scorecard (verified)

| board | parts | built | ERC | netlist_ok | diag (L,H,S,C) |
|---|---|---|---|---|---|
| bq25622 | 12 | ✅ | 0 | **True** | 0,0,11,12 |
| esp_prog | 18 | ✅ | 0 | **True** | 0,7,38,48 |
| sonde_u | 25 | ✅ | 0 | **False** ⚠ | **16**,12,57,69 |
| interf_u | 25 | 💥 OverflowError | – | – | – |
| tigard | 92 | ✅ | 55 | False | 0,15,3,0 |
| kit | 160 | 💥 NaN | – | – | – |

Three failure modes past ~20 parts, filed as bugs:
- **SR-195** — placement crashes: kit `ValueError: NaN` at `glue.py:984 _snap_grid`
  (spring solver diverges to NaN coords); interf_u `OverflowError` (120-pin synthesized symbol).
- **SR-196** — silent WRONG netlist at 25 parts (sonde_u): ERC-clean but electrically incorrect.
- **SR-197** — runtime blowup: 25 s @ 12 parts, 462 s @ 92 parts; the auto-select sweep is
  unusable at scale (it multiplies per-pass cost by the candidate count).

## 3. Verified root cause of SR-196 — and why the three findings are ONE root

Investigated sonde_u end-to-end:
1. **Extractor is faithful.** Read the source `sonde_u.kicad_pcb` with KRT's parser:
   J1 (a DSUB-25) really has pads **8/11/12 on one net** (`Net-(J1-Pad11)`, a genuine
   3-way connector short) and pad **10 genuinely unconnected**. So the miswire is a real
   emitter defect, not extraction. (bq25622/esp_prog round-trip `netlist_ok=True`.)
2. **The emitted 25-part schematic has ZERO wires** — all 42 nets fell back to **labels**
   (53 labels, 0 wires, 0 no-connects). At density the per-net router finds no clear
   route, so the label fallback (`glue.py` ~L1298, "emit a LABEL rather than a wire that
   would … short a foreign pin") fires for *every* net.
3. **Label-name connectivity is then fragile and wrong:** the real 3-pin net renders 0×
   (dropped), the adjacent unconnected pad 10 is absorbed, and kicad-cli bonds J1 pads
   **8,10,11,12** into one net.

**Conclusion: SR-196 is a downstream symptom of the routing collapse (SR-195/SR-197), not an
independent bug.** When routing gives up and labels everything, connectivity on a dense
connector produces dropped-net and adjacent-pin-bond shorts.

## 4. The next activity (do this)

**Attack SR-197 — routing at scale — as the primary lever; SR-196 folds in.** Two fronts:

**(a) Make routing actually produce clear wires at density.** The per-net router
(`layer1_geometry/routing.py`, `BendMinRouter`) is net-local and gives up to a label
when no candidate clears all obstacles. On a real board almost every net gives up.
Investigate: candidate generation (`_candidates`) only offers straight + ±15 mm offset
detours; at density all are blocked. A global/channel-aware router or a shared-wire-graph
approach is likely needed. See `design/sch_gd_channel_aware_rail_router_scope_2026-06-06.md`
(S3 WIP) — pick that thread back up.

**(b) Backstop: make the label fallback netlist-SAFE.** Even when a net must be a label,
the emitter must not corrupt connectivity:
   - never drop a multi-pin net's labels (the 3-pin J1 net rendered 0×);
   - never place a label/pin-stub that bonds an adjacent FOREIGN pin;
   - emit explicit `(no_connect ...)` on genuinely unconnected pins (there were 0).

**Also (separable, SR-195):** guard the placement solver against NaN/inf — `_snap_grid`
and the `solve_layout` writeback must assert-or-clamp non-finite coords, and the spring
solver needs stability at 100+ nodes / large half-extents (144-pin symbols).

**Gate the fix** with a new `netlist_ok` regression on a ≥25-part full-fidelity fixture
(`sonde_u`), plus re-run the held-out scorecard (§5) and confirm the corpus stays
byte-identical (`test_emit_golden_fast`).

## 5. Environment + reproduction (cold-start)

- **Branch:** `feat/sch-gd-heldout-corpus` (pushed). A worktree with a built venv exists
  at `~/SilkRoute/.claude/worktrees/agent-a55fa591f7e7e80a1` (switched onto
  this branch). If gone, make a fresh worktree off the branch + its own venv
  (`python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"`, ~1 min).
- **Reproduce sonde_u (single pass, ~88 s):** use `_run_once(spec)` — NOT `run_on_spec`,
  which triggers the slow auto-select sweep (SR-197). Serialize once to a file and analyze
  from the cached `.kicad_sch` to avoid rebuilding. Cached artifact from this session:
  `<scratchpad>/sonde_default.kicad_sch` (may be gone next session — rebuild if so).
- **Validate any board:** `.venv/bin/python scripts/pcb_to_spec.py validate <board>`
  (build → erc → netlist compare → diagnose, subprocess-isolated + wall-timeout).
- **Extract fresh:** `.venv/bin/python scripts/pcb_to_spec.py corpus` regenerates
  `tests/datasets/held_out/`.

## 6. DO NOT

- **Do not** re-attempt the two-tier obstacle router change in `routing.py` — it is
  **inert**: the caller labels any non-clear route, so the router's fallback pick is never
  emitted as a raking wire. The lever is upstream (produce clear wires) or downstream
  (netlist-safe labels), not in the router's fallback ranking.
- **Do not** trust `run_on_spec` timing as the per-pass cost — it runs the whole sweep.
- **Do not** tune a lever or record a golden against held-out fixtures (they are the test set).

## 7. Pointers

- Issues: **SR-188** (epic), SR-190 (corpus, delivered), SR-191 (harness, first cut), SR-192
  (label bulk — deprioritized behind correctness), SR-193 (on-grid placer), SR-194 (golden
  unify), **SR-195/SR-196/SR-197** (the scale bugs — start with SR-197).
- Memory: `project_sch_gd_heldout_corpus_20260708` (full detail + scorecard).
- Prior routing scope: `design/sch_gd_channel_aware_rail_router_scope_2026-06-06.md`.
