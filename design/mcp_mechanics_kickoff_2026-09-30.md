# MCP mechanics — kickoff for the tuning arc (SR-1852), 2026-09-30

> **Next session: start with `design/mcp_mechanics_kickoff_next_2026-10-04.md`** — it has the remaining work, in order, and supersedes §3 below.

**Read this first if you are picking up any SR-1852 child.** It covers:
- what the evidence says;
- what "done" means;
- the deterministic bench every child is measured on;
- the order to work in;
- the traps that have already cost time.

## 1. Why this arc exists (one paragraph, with the evidence)
Three blind A/B rounds (SR-1792 ledger; SR-1798 / PR SR-1805; SR-1810 / PR SR-1826; mixed-model judges) and an independent run on the sealed set (SR-1814) agree:

- **Ranking (Fable 5.1, Opus 5.5, Sonnet 5.5):** agent writing KiCad directly (A) > agent decides the layout and the MCP does the mechanics (arm E) > the MCP's automatic layout.
  - A beat E in 14/14 cells.
  - E beat automatic layout in 17/18.
  - `design/authoring_approach_evidence_2026-09-29.md` holds the whole ledger.
- **The E agents' layouts were good.** They lost on **mechanics**:
  - poses moved or silently declined;
  - wires rewritten after posing;
  - net names lost;
  - fused nets reported `ok: true` (SR-1821);
  - signals routed on plane layers (SR-1824);
  - builds too slow to iterate.
- **Weak callers:** Haiku 4.5 can't author alone, and through the MCP it got a correct schematic but no board.

**The goal of this arc:** the tools honour an agent-specified layout exactly, report every deviation, and are fast enough to iterate. Then re-run arm E.

**Out of scope:** tuning *autonomous* layout (selector, levers, placement search, auto-placer). SR-1817 holds those 36 issues.

## 2. The bench — `experiments/mechanics_bench_1852/`
The fixtures are the nine arm-E agents' final layouts from SR-1810: a spec with `draw` poses, a constraints sidecar locking every footprint, and the exact `build_project` kwargs that agent used. No LLM runs, so every number is deterministic on a commit.

```bash
# from the repo root; ~10 min idle without routing, hours with --route (serialized on the shared FR lock)
PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python experiments/mechanics_bench_1852/bench.py [--only ID ...] [--route] [--out DIR]
```

### Columns (full definitions in the `bench.py` docstring)
- **Correctness:** `netlist_exact`, `fused_nets` (ERC `multiple_net_names`), `erc_errors`.
- **Parity:** `parity`, from `--schematic-parity`.
- **Pose fidelity:**
  - `poses` / `declined`, from the `user_pose` Diagnostics records;
  - `moved_refs` / `max_move_mm`: posed parts whose **emitted** position is off the held one after the best common translation.
- **Board:** `fp_off` (footprints off their locked position), `crtyd` (courtyard overlaps).
- **Latency:** `build_s`.
- **With `--route`:** `unconnected`, `inner_plane_segments` (SR-1824), `subfab_vias` (SR-1864).

### Baseline, `origin/main` @ d053bdbe, idle box
| fixture | netlist | fused | parity | poses/declined | moved (max mm) | crtyd | build s |
|---|---|---|---|---|---|---|---|
| rp2040_min__E_fable | ✓ | 0 | 141 | 76 / 0 | 0 | 0 | 27 |
| rp2040_min__E_opus | ✓ | 0 | 137 | 49 / 0 | **14 (131)** | 0 | 20 |
| rp2040_min__E_sonnet | ✓ | 0 | 10 | 36 / 0 | **7 (141)** | 0 | 34 |
| rp2040_min__E_haiku | **✗** | **1** | 141 | 15 / **6** | 1 (113) | 0 | **387** |
| afe4ch__E_fable | ✓ | 0 | 2 | 35 / 0 | 0 | 0 | 18 |
| afe4ch__E_opus | ✓ | 0 | 75 | 30 / 0 | 0 | 0 | 23 |
| afe4ch__E_sonnet | ✓ | 0 | 74 | 30 / 0 | **3 (192)** | 5 † | 14 |
| afe4ch__E_haiku | — (build refused: constraints file missing `version`) | | | 1 / 5 | | | 69 |
| daq_node__E_fable | ✓ | 0 | 19 | 94 / 1 | **9 (89)** | 0 | 352 |

- † The five courtyard overlaps are the agent's own locked coordinates, not a tool defect.
- **Every moved part is a capacitor** (SR-1853).

### 2b. Routing baseline (`--route`, `engine="best"`, same commit; `baseline/d053bdbe_route/`)
| fixture | unconnected | signal segments on In*.Cu | sub-fab vias | route s |
|---|---|---|---|---|
| rp2040_min__E_fable | 5 | — (2 L) | **2** | 39 |
| rp2040_min__E_opus | 19 | — | **3** | 96 |
| rp2040_min__E_sonnet | 9 | — | 0 | 47 |
| afe4ch__E_fable | 0 | — | 0 | 19 |
| afe4ch__E_opus | 0 | — | 0 | 17 |
| afe4ch__E_sonnet | 0 | — | 0 | 17 |
| daq_node__E_fable | **82** | **108** (SR-1824) | **4** (SR-1864) | 347 |

- **Routing is not fully repeatable.** The SR-1810 agents got different unconnected counts on the same layouts (for example 1 vs 5 on rp2040_min__E_fable). Compare routing columns only across ≥ 2 runs, or on the direction of a large change.
- **The 2-layer RP2040 boards are the routing-difficulty lane**: a 0.4 mm QFN-56 fanned out to two long headers. The afe4ch boards route cleanly every time.

### Limitations, so no one over-reads the bench
- **These are the agents' *final* layouts, and they already contain workarounds:**
  - `role: "filter"` to dodge the decap pass;
  - entry reordering;
  - one `to` per part;
  - `label_outward_justify` pinned.

  So the bench **understates** SR-1853, SR-1856, SR-1858 and SR-1866. Every child should add a *minimal repro fixture* under `fixtures/` (a spec + kwargs entry in `fixtures.json`) that fails before its fix. SR-1856's mechanism isn't even located yet, so its repro fixture comes first.
- **The pose pass is only valid for single-sheet specs.** It runs `_run_once` with the pinned levers, which is the shipped solve because every fixture is above the 30-part selection gate. It is skipped for multi-sheet specs.
- **`moved_refs` cannot see a wire rewrite.** SR-1855 needs a new column, `posed_wires_rewritten`; its issue specifies it.

## 2c. Status, 2026-10-04 (`main` @ fe4a2721 for the schematic columns; @ f91902a1, with SR-1895 and KRT v0.22.1, for routing)
**Merged:** Tier 0 — SR-1853 (PR SR-1869), SR-1821 (SR-1873), SR-1854 (SR-1876); SR-1861 (SR-1882); SR-1795 (SR-1911); and, by other agents, SR-1794 SR-1796 SR-1804 SR-1824 SR-1864 SR-1895.

| fixture | netlist | fused | parity | poses/declined | moved | unconnected | sub-fab vias | foreign on plane |
|---|---|---|---|---|---|---|---|---|
| rp2040_min__E_fable | ✓ | 0 | 141 | 76 / 0 | **0** | 3 | **0** | — (2 L) |
| rp2040_min__E_opus | ✓ | 0 | 137 | 49 / 0 | **0** (was 14) | 0 | **0** | — |
| rp2040_min__E_sonnet | ✓ | 0 | 10 | 36 / 0 | **0** (was 7) | 4 † | 0 † | — |
| rp2040_min__E_haiku | **✓** (was ✗) | **0** (was 1) | 141 | 14 / 7 | **0** | 11 | **0** | — |
| afe4ch__E_fable | ✓ | 0 | 2 | 35 / 0 | 0 | 0 † | 0 † | — |
| afe4ch__E_opus | ✓ | 0 | 75 | 30 / 0 | 0 | 0 † | 0 † | — |
| afe4ch__E_sonnet | ✓ | 0 | 74 | 30 / 0 | **0** (was 3) | 0 † | 0 † | — |
| afe4ch__E_haiku | — (constraints file missing `version`) | | | 1 / 5 | | | | |
| daq_node__E_fable | ✓ | 0 | 19 | 94 / 1 | **0** (was 9) | 6 (was 82) | **0** | **0** (38 own-net plane tracks) |

- † routed at fe4a2721, before SR-1895; the other routing cells at f91902a1.
- Haiku's 7 declines are its own layout's errors (missing `override`, `U1` for `U1#u1`, the J3 `place` that would short GPIO2/GPIO25); `build_project` now names each in `result["draw"]` and `warnings`.
- `engine="best"` ships the Freerouting arm on all four re-routed boards: the KRT arm is fab-vetoed (that copper carried daq_node's 0.45/0.3 vias), and `krt_then_fr` is skipped (Freerouting 2.2.4 recursion on fixed wiring, upstream #759, fixed in 2.3.0).
- **Bench changes:** the pose columns now come from `build_project`'s own `result["draw"]` (the shipped run, drift taken against every part — the old posed-refs-only frame read a lone posed part's move as 0); `inner_plane_segments` counts only FOREIGN-net tracks on a plane layer (`plane_own_net_segments` is the legitimate rest — the 09-30 "108" counted both).

**Left against §4:** parity (SR-1797, unclaimed — a default change: full train + golden regen); Tier 1 PRs SR-1879 SR-1880 SR-1881 SR-1886 SR-1909 SR-1910 awaiting merge; SR-1857 / SR-1858 after SR-1856; SR-1866, SR-1793, SR-1865; SR-1918 (KRT pin reverted on `main`). Then pre-register the arm-E re-run — the live MCP server now tracks `main` (SR-1795, `docs/mcp_deployment.md`).

## 3. Children, in working order
**Tier 0 — make failure visible and stop the silent shorts. Do these first; they unblock everything.**
| # | what | bench column |
|---|---|---|
| **SR-1854** | `build_project` reports nothing about `draw` poses | new `draw` block in the result |
| **SR-1821** (priority:high) | two labels on one point fuse nets, `ok: true` | `fused_nets`, `netlist_exact` |
| **SR-1853** (priority:high) | decoupler pass moves posed caps up to 192 mm | `moved_refs` |

**Tier 1 — pose fidelity: the tool does what the layout says.**
| # | what |
|---|---|
| SR-1855 | hygiene / repair passes rewrite posed wires |
| SR-1856 | second chain `to` the same part withdraws the first (mechanism unconfirmed; repro first) |
| SR-1857 | a pose can't draw and name a net; partial-net poses fall back to per-pin labels |
| SR-1858 | `place` relative to a chain-posed part uses its pre-chain position; order dependence |
| SR-1859 | `series`/`shunt_*` assume a centred symbol origin |
| SR-1860 | `to` into the anchor's own part always declines |
| SR-1861 | multi-unit phantom pins |
| SR-1866 | labels on left-facing pins drawn over the pin text (lever defaults off) |

**Tier 2 — correctness defaults a naive caller hits.**
| # | what |
|---|---|
| SR-1797 | sch↔PCB parity fails by default (incl. spec hint fields as symbol properties) |
| SR-1862 | auto-expand a once-listed multi-unit IC to the per-unit form |
| SR-1863 | per-sheet PWR_FLAGs on cross-sheet signal nets |
| SR-1794 | default args stack every footprint at (100, 50) |
| SR-1796 | 2-layer stitching vias with one GND layer |
| SR-1793 (priority:high) | scorer prices rail T-taps LETHAL. Not a mechanics defect, but it is the ruler the pose-stage gates and every lex report use. |

**PCB — board mechanics.**
| # | what |
|---|---|
| SR-1804 | placer courtyard symmetric about the footprint origin (header phantom) |
| SR-1824 | autoroute puts signals on inner plane layers (FR and KRT) |
| SR-1864 | cooperative KRT finish adopted on unconnected alone; keeps sub-fab vias, overwrites the rules files |

**Latency and infrastructure.**
| # | what |
|---|---|
| SR-1865 | profile per stage on an idle box; declines drive the outliers (387 s at 6 declines vs 20–34 s); `legibility_refine` has no wall budget |
| SR-1795 | the live MCP server runs whatever branch the primary checkout is on — fix before any arm-E re-run through the MCP surface |

## 4. Done means
1. **Bench:**
   - `fused_nets` = 0, `netlist_exact` everywhere;
   - `moved_refs` = 0 and no unexpected `declined`, on the existing fixtures **and** on each child's repro fixture;
   - `parity` = 0 without `single_sheet_global_labels`;
   - with `--route`: `inner_plane_segments` = 0 on 4-layer boards and `subfab_vias` = 0.
2. **Blind re-test (pre-register first):** re-run arm E with `experiments/authoring_ab_1792/prompts/arm_E.md` (on main once SR-1805/SR-1826 merge) for Fable, Opus, Sonnet and Haiku, on rp2040_min, afe4ch and daq_node. Judge against the **committed** A outputs in `runs/`, `runs_r3/` with the SR-1810 panel (Opus / Sonnet-mirrored / Fable, jittered controls, fab-legal veto; `harness/compose_r3.py`, `analyze_r3.py`).
   - **Pre-registered reading:** E ties or beats A on at least half the capable-caller cells ⇒ the mechanics gap is closed, and the default workflow for agents becomes "agent layout + MCP mechanics + MCP routing".
   - **Haiku:** the reading is whether E now finishes a fab-clean board.

## 5. Traps already paid for
- **Box load swamps latency.** The SR-1810 A/B saw 5–17 min builds at load 45–75. The same fixtures build in 13–34 s idle. Record `uptime` beside any timing, and don't optimise from loaded numbers.
- **Never trust an agent's self-report.** Haiku arms claimed nets they hadn't drawn and wrote placeholder "expected" ERC/DRC files. Grade with `kicad-cli`, which the bench and `harness/evaluate.py` do.
- **Freerouting is single-user on this box.** Route through the shared lock (`bench.py --route`, `harness/route_serial.py`), and check `pgrep -af freerouting` first.
- **Goldens:** no golden carries `draw`. A fix scoped to posed parts is byte-identical on the gate train, and it should be written that way. A *default* change (for example SR-1866's global flip, or SR-1797's labels) moves goldens and needs the full train plus a re-record through the gate. See `feedback_regen_goldens_from_the_gate_not_the_sweep`.
- **Worktrees:**
  - The editable install points at the primary checkout, so set `PYTHONPATH=<worktree>/kicad_mcp`.
  - `python` is not on PATH; use `kicad_mcp/.venv/bin/python`.
  - A new worktree needs `.github/provision_krt.py` before `--route`, otherwise `best` silently degrades to FR-only.
- **Multi-unit refs in `draw`:** the per-unit form refers to units as `U1#u2` in some places, and Haiku used a bare `U1`, which declined five entries. Document it under SR-1862.
- **The bench's constraints loader is strict.** A sidecar without `"version": 1` refuses the build. That's correct and loud, but worth knowing when writing repro fixtures.

## 6. Coordination
- **Claims:** claim each child with `python .github/claim.py claim <n>` before starting. Tier-0 items are independent of each other and can run in parallel.
- **SR-1814** (arm E on the sealed SR-1777 TEST set) is another agent's pre-registered run on the pre-fix pipeline. Don't change its fixtures. Its DEV-pilot friction list maps onto these children (see the comment on SR-1814).
- **SR-1817** holds the autonomous-layout lanes. Anything here that changes a *lever default* (SR-1866's global half) coordinates there.
