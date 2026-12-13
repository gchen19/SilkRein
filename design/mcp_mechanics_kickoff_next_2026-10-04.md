# MCP mechanics — kickoff for the finish (SR-1852), 2026-10-04

**Read this before picking up any remaining SR-1852 item.** It supersedes the working order in
`design/mcp_mechanics_kickoff_2026-09-30.md`. That doc's §1 (why), §2 (bench), §4 (done means)
and §5 (traps) still hold, and its §2c has the full post-Tier-0 table. This doc covers four things:
- what is left;
- the order to work in;
- what is already known about each item;
- the traps that cost time in the 10-02 → 10-04 sessions.

## 1. Where it stands

**Merged**
- Tier 0, all three:
  - SR-1853, posed decaps held (PR SR-1869);
  - SR-1821, a `place` that shorts two pin tips is declined, and the net-merge gate sees off-wire label stacks (SR-1873);
  - SR-1854, `result["draw"]` and its warnings (SR-1876).
- Tier 1, partly:
  - SR-1861, unit-aware pin tips (SR-1882);
  - SR-1862, multi-unit auto-expand (SR-1910);
  - SR-1863, per-sheet PWR_FLAGs (SR-1909).
- PCB, all of it, by other agents: SR-1794, SR-1796, SR-1804, SR-1824, SR-1864, SR-1895.
- Infra:
  - SR-1795, server provenance and the `server_staleness` stamp (SR-1911). The live MCP server now runs from `~/SilkRoute-mcp`, a detached checkout on `origin/main` updated by cron; see `kicad_mcp/docs/mcp_deployment.md`.
  - SR-1800, a stale strict xfail on main (SR-1894).

**Bench on `main`** (`experiments/mechanics_bench_1852/`, kickoff §2c):
- netlist exact 9/9; fused nets 0; ERC errors 0;
- **posed parts moved: 0 on every fixture**. Before: 4 fixtures, up to 192 mm.
- Re-routed boards (rp2040 ×3, daq_node): **0 sub-fab vias, 0 foreign signals on plane layers, 0 DRC errors**. Unconnected: 3 / 0 / 11 / 6.
- **Parity is unchanged** (141 / 137 / 10 / 141 / 2 / 75 / 74 / – / 19). That's the biggest correctness gap left.

**PR SR-1867, the bench itself:** if it hasn't merged when you read this, merge it first; the bench and both kickoff docs live there. The bench now reads `build_project`'s own `result["draw"]`. The old pose pass took the emit translation over posed refs only, so a lone posed part's move always read as 0. `inner_plane_segments` now counts only **foreign-net** tracks on a plane layer.

## 2. Remaining work, in order

### Step 0 — merge what's waiting (another agent's PRs; check before re-doing any of it)
| issue | PR | note |
|---|---|---|
| SR-1855 post-pose hygiene rewrites posed wires | SR-1881 | its own text says the "decline half" is still open |
| SR-1856 second chain `to` the same part withdraws the first | SR-1886 | |
| SR-1859 `series`/`shunt_*` assume a centred origin | SR-1880 | |
| SR-1860 `to` into the anchor's own part declines | SR-1879 | |

- **Merge conflicts:** these PRs, and any new fixture, regenerate `kicad_mcp/tests/datasets/draw_corpus/README.md` and edit `kicad_mcp/scripts/build_draw_corpus.py`. Each one merged after the first conflicts there. To resolve: keep both fixture blocks in `build_draw_corpus.py`, re-run it, `git add` the corpus dir, then run `test_draw_corpus.py`.
- **Ownership:** these PRs belong to `agent-e15fdb02`. Check `python .github/claim.py status` and the PR before touching them.

### Step 1 — SR-1918: restore the KRT pin (small, do it early)
- **What happened:** `main`'s `references/KiCadRoutingTools` gitlink was reverted from v0.22.1 (`c57d7190`, SR-1775) to v0.22.0 (`e5e766a3`) by `da162d7c`, an unrelated evals squash (PR SR-1916). SR-1609 (`640e269c`) ported functions to v0.22.1.
- **Fix:** set the gitlink back to `c57d7190`, run `.github/provision_krt.py`, then run the SR-1609 port tests and a `pytest -m freerouting` slice for the KRT backend.
- **Guard:** add a CI check that a PR changing the gitlink says so. Either it names KRT or "repin" in its title, or it fails when the new pin is an ancestor of the old one.
- **Same trap in your own branches:** a branch cut before a repin carries the old pointer. Before any squash, check `git diff --stat origin/main HEAD -- references/KiCadRoutingTools` and confirm it's empty. SR-1867 nearly did this.

### Step 2 — SR-1797: parity-exact by default (the main remaining correctness item)
- **Symptom:** `kicad-cli pcb drc --schematic-parity` flags every single-sheet build. There are two causes:
  1. **`net_conflict`.** Local labels make KiCad name the net `/NAME` on the schematic, while the PCB carries `NAME`. A wired, unlabelled net becomes `Net-(U1-SW)` vs `SW`. `single_sheet_global_labels=True` already removes every `net_conflict` (on the buck: 20 → 4).
  2. **`footprint_symbol_field_mismatch`.** Spec hint fields (`Role`, `Subsystem`, …) are written as symbol properties but not as footprint fields.
- **Why it's still opt-in:** with the flag on, the buck's legibility lex went (0,1,9,5) → (0,4,11,3) when measured. The wider global-label glyph collides: `label_on_connector_strip` ×2, `label_inside_body`, `label_over_pin_text`. SR-1293 fixed the label *model*, but the default never flipped.
- **Two approaches; measure both before choosing:**
  - (a) Default `single_sheet_global_labels` on, and fix the extent cost in placement and label slide.
  - (b) Keep local labels, and have the **PCB writer** emit the schematic's `/NAME` and `Net-(…)` names. This is cheaper on legibility, but every net-name consumer must agree: recipes' `width_overrides`, net classes, `.kicad_dru` rules.
- **Fields:** drop the spec-only fields from the symbol, or copy them to the footprint. Copying is the safer choice for BOM/fab consumers; check `export_fab_package`.
- **Gate:** 0 parity items on the SR-1792 specs and on the bench fixtures without the flag.
- **This is a default change: goldens move.** Run the **full** gate train (`kicad_mcp/scripts/sch_gd_gate_train.sh`), and re-record goldens **through the gate** (memory `feedback_regen_goldens_from_the_gate_not_the_sweep`). Coordinate with SR-1817 if a lever default flips.

### Step 3 — Tier-1 leftovers (after Step 0 lands, because they touch the same `user_pose.py`)
- **SR-1858** — `place` relative to a chain-posed part resolves against its **pre-chain** position, and chain outcome depends on list order.
  - **Minimum:** decline loudly ("leader R6 is posed by draw[k] …").
  - **Better:** resolve such a `place` after its leader's chain.
  - **Also:** document the order rule in `kicad_mcp/docs/draw_grammar.md`. Order-caused declines now surface in `result["draw"]`.
- **SR-1857** — a pose can't both draw a net and name it, and a partial-net pose falls back to per-pin labels.
- **SR-1866** — labels on left-facing pins are drawn back over the pin text. The global half is a lever default, `label_outward_justify`, which moves goldens, so coordinate with SR-1817. Every bench fixture pins `label_outward_justify: True` as a workaround.
- **Each child adds a minimal repro** to the draw corpus (`kicad_mcp/scripts/build_draw_corpus.py`). It must be red on `main` before the fix: check it out at `origin/main` in a scratch worktree, copy the fixture in, and confirm it fails.

### Step 4 — SR-1793 (priority:high): the scorer prices rail T-taps LETHAL
- This isn't a mechanics defect, but it's the ruler every pose gate and lex report uses.
- **Wide blast radius:** it changes scores, so selection, the registry locks and goldens can all move. Full train.
- Read memory `feedback_a_serialize_change_leaks_into_internal_score_gates` first.

### Step 5 — SR-1865: latency, on an IDLE box only
- `rp2040_min__E_haiku` still takes 671–708 s at load 6–9. Its declines trigger whole-pipeline re-runs (SR-1556 and SR-1821 re-entry, plus selection).
- **Profile per stage:** `legibility_refine` has no wall budget.
- Record `uptime` beside every timing. Loaded numbers swamp the effect, about 20× in SR-1810.

### Step 6 — the pre-registered arm-E re-run (the finish line, kickoff §4.2)
**Prerequisites:**
- (i) Steps 0–2 merged, or at least SR-1797.
- (ii) PRs **SR-1805 and SR-1826 merged**. They hold `experiments/authoring_ab_1792/prompts/arm_E.md` and `harness/compose_r3.py` / `analyze_r3.py`; as of 10-04 both are OPEN.
- (iii) The live MCP server restarted onto current `main`: `server_info` reports `behind_main` near 0, and no `server_staleness`.

**Then:**
- File the pre-registration issue: hypothesis, cells, judge panel and reading, as in kickoff §4.2.
- Run E for Fable / Opus / Sonnet / Haiku on rp2040_min, afe4ch and daq_node.
- Judge against the committed A outputs.
- Don't touch SR-1814's sealed-set run. It's another agent's pre-registered run on the pre-fix pipeline.

### Not in this arc
- **Freerouting 2.3.0.** The `krt_then_fr` arm is skipped on every board: FR 2.2.4 recurses forever on a DSN with fixed wiring (upstream freerouting#759, fixed in 2.3.0). Pointing `FREEROUTING_JAR` at 2.3.0 is an environment upgrade worth its own issue if routing coverage matters.
- **The 09-30 routing baseline's "108 plane-layer segments"** counted own-net plane tracks too, so it isn't comparable to the new column.

## 3. Traps paid for in the 10-02 → 10-04 sessions
- **CI's `lint` job runs TWO ratchets.** Run both before every push:
  - `python .github/lint_ratchet.py --vs-base origin/main` (ruff, per rule; it may not grow);
  - `python .github/size_ratchet.py --vs-base origin/main` (oversized modules may not grow by more than +20 lines; oversized functions, and the `build_project` docstring, by 0; and no function may cross 400 lines).

  Plain `ruff check` passing proves neither. SR-1873 and SR-1876 each failed twice on these.
- **A new MCP tool must be listed in `evals/tool_groups.json`.** Check with `python evals/report.py --check-tool-groups`.
- **CI smoke only runs tests affected by the diff,** so `main` can carry undeclared reds (SR-1800: a strict xfail went XPASS after SR-126). Before believing a red is yours, re-run the failing test at `origin/main` in a scratch worktree.
- **The gate train is box-wide and FIFO behind a flock.** A full train from another agent can hold it for more than 2 h at load 40. Use the `gate-train-windows` skill (WSL2 on windows-box, its own lock); a fast tier took about 24 min there.
- **Background waits die at 2 h.** Detach long jobs with `nohup … &`, then poll.
  - `setsid bash x.sh` forks when the caller leads its process group, so an "exit 0" is only the launcher.
  - `pgrep -f <pattern>` matches your own polling shell.
- **KRT is per checkout.** Every new worktree needs `.github/provision_krt.py` before `--route`, or `best` silently degrades. Re-provision after any merge that moves the pin.
- **The live MCP server only reloads on restart.** Its tools stamp `server_staleness` once the cron has pulled newer `main`. Never `git switch` inside `~/SilkRoute-mcp`.
- **`gh pr edit` can fail** on the Projects-classic deprecation, and a `&&` chain then silently skips the merge. Use `gh api -X PATCH repos/…/pulls/N -F body=@file`, and confirm `state == MERGED` after every merge.
- **Box load affects routing results.** Compare routing columns only across 2 or more runs, or on the direction of a large change.

## 4. Coordination
- **Claims:** `python .github/claim.py claim <n>` before starting.
  - SR-1852 itself (the bench and kickoff branch) is held by `agent-a444e2c7` until SR-1867 merges, then released.
  - The open Tier-1 PRs belong to `agent-e15fdb02`.
- **The bench takes about 15–30 min without routing, and 1–1.5 h with `--route`,** serialized on the shared FR lock `~/tmp/claude-1000/authoring_ab_1798_fr.lock`. Run:
  `PYTHONPATH=<tree>/kicad_mcp kicad_mcp/.venv/bin/python experiments/mechanics_bench_1852/bench.py [--only ID …] [--route] --out DIR`
