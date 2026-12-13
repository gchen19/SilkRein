# KRT ralph-loop LEDGER

Single source of truth for loop state. **Every loop iteration updates its row.**
Status: `todo` · `in-progress` · `done` · `no-go` · `blocked` · `deferred`.
Keep it honest — record regressions and zero-gain iterations. Run order:
**A1 → B1 → V → CI**, then **#5 → C → T3** (see `../README.md`).

## Environment (verified 2026-06-15, this box)
- KRT submodule `references/KiCadRoutingTools` @ `silkroute` `597d424` (PR SR-63 merged).
- Toolchain OK: cargo 1.96, java 21, venv deps (numpy/scipy/shapely/pytest) present.
- `rust_router/grid_router.so` **built** (v0.15.0, `--from-source`); imports OK.
- Unit gate **25/25** pass (`pytest tests/ -q`, 0.63 s).
- ⚠ SLOW BOX: full `tests/test_kit_route.py` **> 180 s** — use generous timeouts.

## Status

| Item | Status | Latest validated numbers | Last tried / notes | Next |
|------|--------|--------------------------|--------------------|------|
| A1   | **no-go** | **floor 184/207** (on-box baseline: DRC-clean, 2 orphans, 142 dogbones). Reverted to `597d424`. | iter1-6: diagnosed + measured + reverted. Placement-only lever exhausted at 0.2 mm | DONE — see 01_*.md RESULT. Salvage rect-model → V; residual → C/Tier-3 (NOT #5) |
| B1   | **done** | lvds (no-ver) **0→22 nets / 0→9 vias** (==9 raw); corpus via-audit **18/18** (parsed==raw, all boards); unit gate **25→30/30** | content-driven branch + sorted ""→0 synthesis; numeric boards byte-identical; production was already OK (version-detect) → footgun-only + audit + determinism | DONE — see 02_*.md RESULT |
| V    | **done** | detector sane (no over-detect); corpus DRC: kit **byte-identical** (184 preserved), lvds 1→1, haasoscope **64→0**; unit gate 30→**33/33** | 3 kit-safe fixes: inner-layer resolve (2-layer phantom), name-form net token (KiCad-10), stub-aware via-seg gate. Route-compare on lvds/haaso scoped (slow box/out-of-flow); solar_charger orthogonal+unprovisioned | DONE — see 05_*.md RESULT |
| CI   | **done** | `ci_local.sh --fast` exits **0** on HEAD / **1** on injected fail (BOTH verified, ~10s); `--full` adds sonde+flat clean checks; workflow YAML valid | `scripts/ci_local.sh` (+kit_single_ended_floor.py counter, +pre-push hook), `.github/workflows/krt-ci.yml`, `docs/ci.md`. kit 184 floor opt-in (KIT_ROUTE=1, fresh route >180s; committed fixtures are stale 144). `act` not installed → workflow not act-validated | DONE — see 06_*.md RESULT |
| #5   | **done (enabler shipped; route-gain NO-GO)** | region-aware `check_drc` SHIPPED (byte-stable corpus: 17/0/1/0 unchanged; gate 33→**39/39**); kit routed-gain NO-GO per A1 (geometry-bound, not clearance) | step1 region-aware DRC + `extract_clearance_regions` + `--region-rules` + 6 tests. Steps 2/3 (emit+router at 0.15) NOT done — would perturb kit for zero gain | DONE — see 03_*.md RESULT |
| C    | **no-go (congestion-bound → Tier-3 T3f)** | fresh route **184/207**; 4 placed-but-failed = /DTIN0 /URTS0 /URXD0 /URXD2; rip-up exhausted to N=10, `ripup_success=[] reroutes=[] layer_swaps=0` | step2 max-ripup REFUTED (already 10); shove REFUTED (0/6); layer-bias = displacement risk → doc-05A. Honest floor 184/207 | DONE — see 04_*.md RESULT + 07 T3f |
| T3a  | **no-go (kit)** | mps probe: routed_single **184=baseline (+0)**, 12 layer-swaps but no completion gain; mps leaves MORE unconnected (24 vs 13) | 8/13 stranded taps are A1-escape-less (no stub); rest C-congestion; mps_layer_swap only uncrosses, doesn't reach stranded pads | NO-GO — see 07 T3a RESULT. Capability is for OTHER (crossing-bound) boards |
| T3b  | **done (tool shipped)** | `tune.py` runs + ranks (4-combo /AN* sweep ~14s); kit subset confirms no combo beats baseline (F5 NO-GO); gate 39→**44/44** | general cost-knob harness for OTHER boards; kit knob-NO-GO documented | DONE — see 07 T3b RESULT |
| T3c  | **deferred (no fixture + shove unimplemented)** | no track-congested fixture available; stress corpus not provisioned ($STRESS_DIR absent, needs gh+macOS normalize); shove never built | in-repo: kit pad-pitch REFUTED, interf_u routes fully; rip-up proxy already 0/6 (kit) + 0 @N=10 (C) | DEFER — see 07 T3c RESULT |
| T3d  | **done (cheap interim)** | `prune_orphan_stubs --dry-run` wired into review-routed-board skill (Step 1 + report row + next-action) | full cooperative.py integration STILL gated on a real SilkRoute board showing removable orphans (solar_charger clean) — NOT built | DONE — see 07 T3d RESULT |
| T3e  | deferred (architectural) | — | blind/buried vias — not loopable | leave as design item |

## Per-item log (append iteration notes below; newest first)

### A1
- 2026-06-15 iter1 — Root-caused the 46 skips: **all foreign-copper collisions vs
  net91=GND / net104=+3.3V** (the chips' own power pads + nearby decap pads in the
  escape annulus). `_Obstacles` modelled every pad as a `max(sx,sy)/2` **circle** —
  a 0.3×1.6 mm power pad became a 0.8 mm-radius disk, falsely rejecting laterally-
  adjacent signal vias.
  - **Fix 1 (shipped):** rect obstacle model mirroring `check_drc` exactly
    (`point_to_rect_distance`, roundrect corners; parser pre-rotates size to board
    axes). Only ever *accepts* more vias, all DRC-geometry-clean. +1 (142→143).
  - **Fix 2 (shipped):** retry-before-skip — on a blocked default spot, scan deeper
    rows × angular nudges (±15/30/45°), accept first clean, **with a stub-clearance
    check** (`seg_clear`, point-sampled like check_drc) so an angled stub can't clip
    a neighbour. +1 more at clearance 0.2 (→144). `--no-retry` flag = old behaviour.
  - **KEY finding (geometry-bound):** of 46 default skips, ALL have a clean via
    *spot*, but only **2** have a clean straight *stub* — 44 have power copper
    sitting ON the radial escape path. Probe: even at **clearance 0.15 + via0.3/stub0.1**,
    placement only reaches **146**. ⇒ these are NOT clearance-bound, so **#5's
    0.15 mm lever will not recover them either**; they need a *bent* escape stub or
    a router-connected pad→via (new scoped lever), not a margin tweak.
  - **Bent-stub lever (probed, not yet implemented):** an L-shaped escape (radial
    out past the neighbour ring, then lateral to a clean via) recovers ~+9 more
    dogbones (→~153), but **35 pads stay hard-skipped even then**. Decision pending
    the route number: if +2 (144) yields a real routed gain, bent stubs (~153) may
    be worth the 2-segment-emitter complexity to approach the ≥195 target; else STOP.
  - **iter2 route result (rect+retry, 144 dogbones):** single-ended **184/207**
    (`failed_single`=23) — *zero* gain vs the doc's 184 baseline. Worse: **6 DRC
    VIA-SEGMENT violations** (`/DTIN0` routing via ↔ `+3.3V` plane seg @ (126.3,99.8),
    0.011–0.040 mm) + orphans + 2 disconnected. The conflict via is far from the
    chips ⇒ **router displacement**: 2 extra escaped pads changed the global route,
    pushing the +3.3V plane into a conflict (matches the known "stamp-clean copper
    can lose post-route" effect). The failing nets ARE the skipped-dogbone pads
    (/QSPI_CS3, /DDAT3, /DDAT2, /PST0, /DTIN1, /PWM3, /AN0…) — but my recovered 2
    weren't among them, so no routed gain.
  - **Implication:** "place more dogbones" looks net-negative here — additive vias
    perturb routing into DRC violations with no routed benefit, and bent stubs
    (~+9–16 vias) would only amplify that displacement. Leaning toward A1 STOP with
    an honest geometry+displacement-bound floor (NOT #5-clearance-recoverable).
  - **Baseline run launched** (git-stashed my change) to confirm baseline = 184 &
    DRC-clean on this box. Next iter: read /tmp/a1_baseline_run.log; if baseline is
    clean → revert rect+retry, record STOP. If baseline ALSO has the 6 → re-attribute.
- 2026-06-15 iter6 — **Baseline confirmed: 184/207, DRC-clean, 2 orphans.** My
  rect+retry (144) = 184 (zero gain) + 6 DRC + 5 orphans ⇒ strictly worse.
  **Verdict: A1 NO-GO, honest floor 184/207.** Reverted KRT to clean `597d424`
  (25/25 units green); work saved as `loops/A1_rect_model_and_retry.patch`. Full
  rationale + corrected handoffs in `01_dogbone_placement.md` RESULT section.
  Committing notes to krt-next-kickoffs; no KRT push (nothing shipped).
- 2026-06-15 iter8 — A1 verdict committed (`a49e550`). Emitted `<promise>A1 LOOP
  COMPLETE</promise>` but the Stop hook re-fed (transcript-flush race — see
  README "Promise auto-detection can race"). A1 is genuinely terminal, so ended
  the loop deterministically by removing `.claude/ralph-loop.local.md`. **A1 CLOSED.**
  Next: operator runs `loops/start.sh B1` in a fresh session.

### B1
- 2026-06-15 iter1 — **DONE (shipped).** Reproduced the repro (`extract_nets(content)`
  with the default version → 0 nets / 0 vias on `lvds_converter_dualclk_gnd`).
  **Honest correction to the grounding:** the *production* pipeline was NOT dropping
  copper. Every real caller (`parse_kicad_pcb:1486`, `kicad_writer.py:260/333`)
  detects the version and passes it, so the existing KiCad-10 branch already parsed
  lvds (22 nets / 9 vias). `check_connected` on lvds already showed `/GND: 97 seg,
  9 via, 14 pad`. The 0-nets failure was reachable **only** via the no-version
  `extract_nets(content)` footgun — a latent hazard, not a live one.
  - **Fix (shipped):** restructured `extract_nets` (kicad_parser.py:904) to choose
    the branch by **content, not the version arg** — a numeric `(net <id> "name")`
    table always wins (KiCad-9 boards untouched, byte-identical); otherwise
    synthesise **deterministic** ids from name-only `(net "name")` refs (sorted
    names, id=index+1, `""`→0). This unifies the old version-gated KiCad-10 branch
    (was first-appearance order) into one deterministic path and kills the footgun:
    `extract_nets(lvds)` with no version now returns 22 nets / 9 vias (all `/GND`).
  - **Audit (shipped):** `tests/test_name_only_nets.py` — name-only synthesis +
    no-net `""`→0 + numeric-verbatim/version-independent + the real lvds board +
    a **whole-corpus via audit** (parsed via count == raw `(via` block count on
    every `kicad_files/*.kicad_pcb`, + nets>0). All 18 boards pass.
  - **Invariant validated:** unit gate **30/30** (was 25, +5); lvds DRC unchanged
    (same 1 pre-existing VIA-VIA-SAME-NET, baseline-confirmed by stash), 0 orphans,
    connectivity unchanged; numeric boards `extract_nets` byte-identical with/without
    version (interf_u 174, kit 279, sonde 43); per-net-**name** copper grouping on
    both lvds boards identical baseline↔post (the 3 by-name lvds integration tests
    are unaffected); synthesis seed-invariant across PYTHONHASHSEED 1/2/3. No board
    files mutated. → finish flow (commit silkroute, push, bump pointer), promise.
### V
- 2026-06-16 iter1 — **DONE (shipped 3 kit-safe fixes).** Step1 detector dry-run:
  **sane, zero over-detection** — every detected part is genuinely fine-pitch
  (kit U102/U301 LQFP/TQFP 0.5mm; lvds IC2/IC3/IC4 SOP 0.65mm; haaso U1 BGA 0.65mm,
  U2 QFN-76 0.4mm); interf_u/sonde/flat correctly 0. Found + fixed 3 generalization
  bugs the kit-only #4 validation missed:
  - **(1) phantom inner layer:** on a 2-layer board (lvds) the `--inner-layer In1.Cu`
    default emitted vias to a non-existent layer = corruption. Added
    `_resolve_inner_layer` → falls back to B.Cu (first non-surface copper) when the
    requested layer isn't on the board; trusts caller if stackup unknown.
  - **(2) net-form idiom:** `_net_token` always emitted numeric `(net N)`; on a
    KiCad-10 name-only board (lvds) that's non-idiomatic (table dropped). Now emits
    `(net "name")` for KiCad-10, numeric for KiCad-9.
  - **(3) stub-aware gate:** haaso QFN-76 (0.4mm) emitted **64 via-segment DRC
    violations** — the via_ok gate models vias but not the STUBS it emits, so at
    fine pitch escape vias clip neighbour dogbone stubs. Added `_dogbone_clears`
    (via-vs-prior-stub + new-stub-vs-prior-via, same-net allowed) → skip-not-collide.
    haaso **64→0** (105→71 dogbones), kit/lvds already clear → unaffected.
  - **All 3 PROVEN kit-byte-identical** (md5 `0db289e762fb`, plan/skip identical
    baseline↔now) ⇒ kit's validated **184 route is preserved, no re-route needed**:
    In1.Cu present (no resolve), KiCad-9 (numeric token), already-clean (no stub skip).
  - **Tried + REVERTED (regressed kit):** a single-pad-net skip (don't escape
    unconnected pins) shifted kit's parity 38→39 (kit U301 has 61 unconnected balls
    in the ordering); and a `seg_clear` stub-vs-pad check over-rejected via the
    A1 circle-pad model (kit 3→1, lvds 34→2). Both dropped — measured "orphans not
    worse" already passes without them (check_orphan_stubs 0→0).
  - **Validation:** corpus emit no-corruption (round-trip clean, 0 phantom layers,
    0 misnet, DRC delta 0); idempotent (dogbone no-op+byte-identical on no-fine-pitch
    boards; repair_self_loops "nothing to repair" on sonde); 3 new non-kit tests
    (2-layer fallback, KiCad-10 name-form, 0.4mm stub-aware) → `pytest tests/ -q`
    **33/33**. **Scoped (honest):** full route-compare routed_single≥baseline on
    lvds (diff-pair, single-ended route is out-of-flow) + haaso (intractable on the
    slow box) NOT measured — kit's is byte-identical-preserved; per spec STOP these
    are the "different escape geometry / scope follow-up" boundary. solar_charger
    regression orthogonal (dogbone not referenced in kicad_mcp; KRT-only per
    _SHARED §5) + env unprovisioned in this worktree. → finish flow, promise.
### CI
- 2026-06-16 iter1 — **DONE (shipped the local gate + workflow + hook + docs).**
  `scripts/ci_local.sh [--fast|--full]` — idempotent setup (venv + Rust router),
  then `pytest tests/ -q` + corpus checks (DRC-clean + fully-connected + orphans
  within budget). `--fast` (~10s, deterministic): unit + interf_u_connected
  (orphan budget 22, its committed count). `--full`: + sonde_u_routed +
  flat_hierarchy_routed (0 orphans) + kit single-ended floor. One-line PASS/FAIL,
  exit 0/non-0.
  - **DONE-check verified BOTH ways:** `--fast` exits **0** on clean HEAD; inject
    a failing test → exits **1**; remove it → **0** again, tree clean.
  - **kit floor:** `scripts/kit_single_ended_floor.py` counts fully-connected
    single-ended nets (reuses `check_net_connectivity`; deterministic — Rust
    router, not Freerouting) and fails below `KIT_FLOOR` (184). **Finding:** the
    184/207 is a *fresh-route* benchmark NOT pinned to any fixture — committed
    `kit-out` is an older **144**-net route (counter validated against it). So the
    floor is opt-in (`KIT_ROUTE=1 --full`, routes kit to scratch w/o dirtying
    fixtures, >180s) rather than run every gate; not executed this session (heavy).
  - **CI/hook:** `.github/workflows/krt-ci.yml` (ubuntu, py3.11 + Rust, cargo
    cache) runs the SAME `ci_local.sh --fast`; YAML valid. `scripts/git-hooks/pre-push`
    runs `--fast` + blocks push (verified passes; `SKIP_KRT_CI=1` override).
    `docs/ci.md` + README pointer. **`act` not installed** → workflow not
    act-validated, Actions status on the private fork unverified → per spec STOP,
    ship the local gate + workflow file for a future hosted runner. → finish flow.
### #5
- 2026-06-16 iter1 — **Step 1 enabler SHIPPED; kit route-gain NO-GO.** Prereq met
  (A1 terminal NO-GO @ 184/207). Did NOT chase the kit routed gain: A1 already
  PROVED it's unreachable — the 44 hard skips have power copper ON the radial
  escape path (geometry-bound, not clearance-bound; placement reaches only 146 even
  at clearance 0.15+via0.3), and additive vias displace the route into DRC
  violations with zero routed benefit. Re-routing kit (>180s) to re-confirm a
  proven NO-GO would waste the hard budget, so relied on A1's documented endpoint.
  - **SHIPPED (the real value — region-aware DRC, the prerequisite for ANY
    escape-scoped rule):** `check_drc.run_drc` gains `clearance_regions` — a pair is
    checked at a region's clearance (e.g. 0.15) only when BOTH elements lie fully
    inside it; a straddling pair keeps the global bar; drill/hole-to-hole + board-
    edge are NOT region-relaxed. `_make_region_clearance`/`_point_in_region` helpers.
    `kicad_parser.extract_clearance_regions` parses zones named `krt_clearance_<mm>`
    (KiCad-valid rule areas; KiCad's own DRC honours them via a matching `.kicad_dru`
    `insideArea` rule). `check_drc.py --region-rules` auto-applies them.
  - **Invariant:** empty regions ⇒ byte-identical (corpus DRC unchanged 17/0/1/0
    interf_u/kit/lvds/sonde, verified vs stash); gate 33→**39/39** (+6:
    `tests/test_region_clearance.py` — global flags the tight pair, in-region 0.15
    clean, out-of-region/straddle still fail, board-zone parsed+honoured end-to-end,
    no-regions identity). Anti-goals respected: global clearance untouched; nothing
    routes at 0.15 (no dogbone-emit / router change — those would perturb kit's
    V-byte-identical state for zero routed gain).
  - **NO-GO (route gain):** full-kit `routed_single` > 184 is geometry/displacement-
    bound per A1, not clearance-recoverable; steps 2 (emit region in dogbone + drop
    in-region collision to 0.15) and 3 (router region cost) deferred — they only pay
    off if a routed gain exists, which A1 refuted. → finish flow (shipped enabler).
### C
- 2026-06-16 iter1 — **NO-GO: congestion-bound → Tier-3 (T3f / doc-05A).** Prereqs
  met (A1 + #5 terminal). Ran a fresh kit dogbone+route (silkroute `dc51084`, to
  /tmp — no fixture/code changes): **routed_single 184/207** (reproduces A1 exactly,
  deterministic Rust router). C's exact set = failed_single (23) − the 27 skipped-
  dogbone nets = **4 single-ended placed-but-failed: /DTIN0, /URTS0, /URXD0, /URXD2**
  (+ 13 multipoint-tap failures: /CLKMOD0 /CANRX /QSPI_CS1 /UCTS1 /VDDPLL…).
  - **Diagnosis (the route's own rip-up/frontier analysis):** congestion-bound. The
    grid router exhausted rip-up to the `--max-ripup 10` ceiling — ripping dozens of
    nets at every depth N=2..10 (/RSTI-, /RCON-, /IRQ-1, /XTAL, /QSPI_CS1, /DDAT0…) —
    and EVERY reroute retry failed: `REROUTE RETRY FAILED (N=1..8)`,
    `ripup_success_pairs=[]`, `rerouted_pairs=[]`, `layer_swaps=0`,
    `single_ended_target_swaps=[]`. Frontier blocked by multiple nets near BOTH src
    and tgt (e.g. /DTIN0: 5 cells near src) — no free corridor.
  - **Bounded levers exhausted:** step 2 (raise --max-ripup) REFUTED — already at 10
    + exhausted; doc-02 shove REFUTED on kit (0/6, pad-pitch-bound); step 3 layer-bias
    not attempted — `layer_swaps=0` (router found no beneficial swap) + A1's proven
    displacement + In2 also congested ⇒ a one-off bias risks the 184 floor for
    predicted-zero gain; belongs in doc-05A's global layer-assignment solver, not
    this bounded loop (anti-goal forbids building the global router here).
  - **VERDICT:** honest floor **184/207**; the 4 placed-but-failed + multipoint taps
    handed to **Tier-3 T3f (doc-05A)**. No code shipped (diagnostic NO-GO) → NO-GO
    finish flow: notes committed to krt-next-kickoffs, no KRT push.
### T3
- 2026-06-16 T3c iter1 — **DEFER (no suitable fixture; shove unimplemented).** Per
  the STOP clause. Two blockers, both grounded: (1) **push-and-shove is not
  implemented** — `grep` finds no shove code; doc-02 is a research doc proposing
  approaches (windowed rip-reroute, sub-grid shove), none built. KRT's only
  escalation is rip-up-and-reroute, and that proxy is already characterized:
  REFUTED on kit (rip whole blocker → 0/6, pad-pitch-bound) and the C diagnostic
  showed it recovers 0 even extended to --max-ripup N=10 on kit's dense fields.
  (2) **No track-congested fixture available** — in-repo: kit is pad-pitch-bound
  (refuted, NOT track-congested), interf_u routes FULLY (all nets connected),
  sonde/flat are small, lvds is a 2-layer diff board; the stress-test corpus
  (`$STRESS_DIR` = ~/Documents/kicad_stress_test) is **not provisioned** here and
  fetching it needs network + `gh` auth + a hardcoded macOS KiCad-python normalize
  step (broken on this Linux box). So the DONE ("a measured verdict on such a
  fixture") is unreachable in this environment. **DEFER:** to revisit, provision the
  stress corpus, find a genuinely track-congested board, then either build doc-02's
  shove-lite (windowed B-aware rip-reroute) or measure the existing rip-up proxy on
  it. No code shipped → defer note to krt-next-kickoffs, no KRT push.
- 2026-06-16 T3d iter1 — **DONE (cheap interim).** Per the spec, did the cheap
  interim ONLY — wired `prune_orphan_stubs.py --dry-run` into the
  `review-routed-board` QA skill (Step 1 bash block + an explainer that it reports
  *safely-removable* stubs via the reachability gate, writes nothing; a
  "Removable stubs (prune)" report-table row; and a conditional next-action to
  `--overwrite`-prune when `removable stubs > 0`). `--dry-run` already existed in
  `prune_orphan_stubs.py` (no code change needed). **Did NOT** touch
  `cooperative.py` — the full SilkRoute finish-pass integration stays gated on a
  *real* SilkRoute (Freerouting) board showing removable orphans, which hasn't
  happened (solar_charger is clean); building it now would be speculative. Verified
  the dry-run output (interf_u_routed: 42 removable across 22 nets, 9 gate-rejected;
  sonde_u_routed: 0 → "Nothing to prune", exit 0). Skill-only edit, gate 44/44
  unchanged, no solar_charger regression needed (cooperative.py untouched). Shipped
  → DONE finish flow.
- 2026-06-16 T3b iter1 — **DONE (general tool shipped).** Built `tune.py` — sweeps
  `route.py` over a grid of cost-knob combos (`--ordering`/`--max-ripup`/
  `--mps-layer-swap`/`--no-stub-layer-swap`) and prints a ranked completion table
  per board (routed_single, then fewest failed, then most multipoint, then fewest
  vias), flagging whether any combo beats `baseline`. Route args after a literal
  `--` pass through to every run; `--grid` selects a subset; `--list` shows the
  grid; `--timeout` bounds each combo (slow box). **Validated:** a 4-combo
  `--nets "/AN*"` sweep on kit-dogbone ran in ~14 s and produced the ranked table;
  on kit all combos tie (7/1) → "no combo beats baseline", reproducing the F5
  knob-NO-GO. Logic unit-tested (`tests/test_tune.py`: parse JSON_SUMMARY, summarize,
  rank-orders-best-first + sinks failed runs, baseline-delta table) → gate 39→**44/44**.
  `docs/tuning.md` usage + scope (kit is knob-NO-GO; the tool earns its keep on
  *other* boards). Shipped → DONE finish flow (commit silkroute, push, bump).
- 2026-06-16 T3a iter1 — **NO-GO on kit (1 bounded probe).** Reused C's fresh route:
  of the 13 stranded multipoint taps, **8 are A1-skipped-dogbone nets** (/xilinx/TCK,
  /IRQ-5, /IRQ-7, /DSCLK, /DSI, /DSO, /QSPI_CLK, /QSPI_CS2) — those pads have NO
  escape via, so there's nothing for a stub layer-swap to swap; the other 5
  (/CLKMOD0 /VDDPLL /UCTS1 /CANRX /QSPI_CS1) sit in the same congested U102/U301
  fields C handed to Tier-3. The mps stub layer-swap (`mps_layer_swap.py`) only
  *resolves same-layer crossings*, not stranded-pad reachability, and it activates
  only under `--ordering mps` (baseline uses `--bus`). **Probe** (`--ordering mps
  --mps-layer-swap --mps-reverse-rounds --mps-segment-intersection`, /tmp, no
  fixtures): routed_single **184/207 = baseline (+0)** despite **12** layer swaps;
  multipoint 196/220 vs baseline 195/208 — mps decomposes more nets as multipoint
  and leaves MORE pads unconnected (24 vs 13), a WORSE completion rate (89% vs 94%).
  So enabling the mps stub layer-swap on kit nets zero completion gain. **VERDICT:
  T3a NO-GO on kit** — the capability works (12 swaps) but kit's residual is
  escape-less (A1) + congestion (C/T3f), not crossing-bound; keep mps_layer_swap as
  a tool for genuinely crossing-bound boards. No code shipped (diagnostic NO-GO) →
  notes to krt-next-kickoffs, no KRT push. Unit gate 39/39 (no code touched).
