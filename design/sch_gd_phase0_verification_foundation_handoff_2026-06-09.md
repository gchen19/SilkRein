# sch_gd cleanup — Phase 0 verification-foundation handoff (2026-06-09)

**For:** the agent starting the `sch_gd_cleanup_streamline_kickoff_2026-06-09.md` refactor in a
fresh session.
**Scope:** build the test/verification foundation that EVERY later phase depends on. This is
Phase 0, expanded — the kickoff's "byte-golden the corpus emit" is necessary but, as written,
**will not work** (proven below). Do this first; do not touch Phases 1–5 until the three Phase-0
gates here are green.

Companion docs: the kickoff (the plan), `sch_gd_lane_arbiter_handoff_2026-06-09.md` (Phase 3's first
citizen), and `sch_gd_phase0_verification_review_2026-06-09.md` (a second reviewer's addendum). Read
all. Everything below is the *how-do-we-know-it-works* layer the kickoff underspecifies.

## Reconciliation of the two reviews (2026-06-09) — read this first

Two independent reviews (this handoff's author + the addendum) converged on the core: **determinism
first, byte-golden only for the safe phases, netlist-equivalence + lex-non-regression for the risky
ones, and "re-baselining a golden verifies nothing."** Re-measurement settled the open conflicts and
surfaced a meta-finding that overrides several specific claims below:

- ⚠ **The nondeterminism is INTERMITTENT, so no small sample is trustworthy.** Measured: four_sided
  DIFFERED once, then was stable across 3 draws; opamp differed for one reviewer, was identical for
  the other. **Consequence:** the "DIFFERS (N lines)" table below is an unreliable snapshot — do NOT
  scope 0a from it. Characterize determinism with a **many-sample property test** (below), not 2
  process draws.
- ✅ **No correctness-bug bucket seen yet.** four_sided's wire COUNT + endpoints were stable across
  draws (the divergence was positional `(at …)`, not topological). So far the nondeterminism is
  *placement/ordering*, not dropped/added connectivity — but confirm with the property test + the
  wire-count gate (below), because an extra/missing segment WOULD be a latent correctness bug a sort
  would mask.
- ✅ **UUIDs are deterministic, not seed-noisy** (`deterministic_uuid(f"wire/{i}")`, value-derived).
  → **Assert UUID stability, don't strip it** (edit-preservation/the lock contract *compares* UUIDs;
  stripping hides a regression). Better still, reseed identity-based (`wire/{net}/{endpoints}`) so the
  UUID is stable regardless of emission order.

**Adopted from the addendum (fold these in as you build):** (1) replace the 2-process determinism
test with an **input-order property test** (shuffle the spec's parts/nets K times in-process, assert
identical canonical output) + one cross-process smoke; (2) **two-tier netlist-equivalence** — a fast
in-process union-find netlist from `geometry.wires+labels+junctions` for the inner loop, `kicad-cli`
as the per-PR authoritative cross-check (pin its version); (3) **negative-control every harness**
(feed a deliberately-broken emit — drop a net, swap two pins, double a segment — and assert each gate
goes RED on the right one; a net that can't fail is worthless); (4) **assert selector/combo
determinism**, not just emit; (5) (C) differential is **lex-equal-or-better**, NOT "dominates" (the
registry is *meant* to win on diff_pair/regulator); (6) localized goldens are **diagnostic, not
gates** on behavior-changing phases; (7) Phase-5 byte-golden is a **smoke**, (F) score-equivalence is
the gate; (8) **Phase 0 guards correctness + stability, NOT taste** — none of these gates prove
legibility; the "render and look" + VLM-arbiter steps remain the only aesthetic checks (the standing
anti-Goodhart risk). (9) Smoke 0a + 0c on **solar_charger** in Phase 0 (time-boxed) — toy fixtures
miss real-board nondeterminism.

---

## TL;DR — build these three, in order, before any structural edit

0a. **Make `run_on_spec → serialize` deterministic** (it is not today — evidence below). Without
    this, a committed byte-golden is CI-flaky on day one.
0b. **Golden harness** over the corpus emit (canonical-form). Two tiers: a FAST fixed-combo
    emit-golden (~1–5 s/fixture, the inner loop for Phase 2) + a slow auto-select selection-golden
    (~20 min full corpus — auto-select is 40–120 s/fixture; see 0b).
0c. **Netlist-equivalence harness** — the invariant that verifies the *behavior-CHANGING* phases
    (1, 3, 4), which byte-golden cannot. This is the test that actually answers "did the refactor
    break a connection."

Why all three: byte-golden (0b) only proves the *behavior-preserving* phases (0, 2). The risky
phases change output by design, so the golden fails and you "re-baseline" — and a human diff-reviewing
a 24-line wire-reorder cannot tell a legitimate layout change from a dropped net. 0c closes that hole.

---

## The evidence: emission is non-deterministic (measured 2026-06-09, post-PR#48 `main`)

> ⚠ **This table is a known-unreliable snapshot — do NOT scope 0a from it.** Re-measurement (see the
> reconciliation above) found the nondeterminism is **intermittent**: the per-fixture "DIFFERS (N
> lines)" counts below did not reproduce stably. Kept only to show *that* emission drifts; use the
> property test + per-fixture diagnosis in Task 0a, not these numbers.

A *committed* golden is generated in one process and compared in another (CI, a teammate's machine).
That is **cross-process**. Measured `run_on_spec → serialize` (center_on_page=True,
relocate_crossing_stubs=True), two separate subprocesses:

| fixture | `PYTHONHASHSEED=random` | `PYTHONHASHSEED=0` |
|---|---|---|
| mcu_quad_decoupling | DIFFERS (22 lines) | **STILL DIFFERS** |
| four_sided_chip | DIFFERS (24 lines) | — |
| opamp_inverter | DIFFERS (4 lines) | — |
| bq25622_charger | stable | — |

Key conclusions:
- **3 of 4 fixtures are not cross-process stable.** A raw byte-golden would be red with zero code
  changes.
- mcu differs **even under `PYTHONHASHSEED=0`** → the source is **`id()`-ordered iteration**, NOT
  string-hash. So pinning the seed (what `tests/conftest.py` does) does **not** fix a persisted
  golden. The existing byte tests only pass because they generate-and-compare inside one process.
- The diffs are in `(wire ...)` blocks (reordered / extra segments), so the non-determinism is in
  how wires are produced or serialized.

**Repro (use this to find the root cause and to verify your fix):**
```python
# /tmp/emit_once.py
import json, sys
from pathlib import Path
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize
SEED = Path('kicad_mcp/tests/datasets/hand_authored_references')
spec = json.loads((SEED / sys.argv[1] / 'spec.json').read_text())
r = run_on_spec(spec)
sys.stdout.write(serialize(r.geometry, r.parts, r.catalog,
                           center_on_page=True, relocate_crossing_stubs=True))
```
```bash
cd <worktree> && for h in 0 1; do PYTHONHASHSEED=random PYTHONPATH=$PWD/kicad_mcp \
  SilkRoute/kicad_mcp/.venv/bin/python /tmp/emit_once.py mcu_quad_decoupling > /tmp/$h.sch; done
diff /tmp/0.sch /tmp/1.sch   # non-empty today
```

---

## Task 0a — make emission deterministic

**Goal:** two independent processes (any seed) emit byte-identical `.kicad_sch` for every corpus
fixture.

**⚠ BUCKET THE DIFF FIRST — count, then order/position (the addendum's key correction):** before
anything, check the wire COUNT across runs: `grep -c '(wire' run0 == run1`?
- **Different count** → a segment appears/drops across runs = a **latent CONNECTIVITY-CORRECTNESS
  bug**, not cosmetic. A sort CANNOT fix it (can't sort different-length lists equal) and would
  *mask* it. Root-cause is mandatory (this is also what trips the `same_net_doubled_wire` decoy).
  (Not observed in spot-checks — four_sided held at 34/34/34 — but intermittent, so the property
  test below is what actually rules it out.)
- **Same count** → reorder and/or position drift (below). Canonicalization is valid.

**Then DIAGNOSE PER-FIXTURE (the nondeterminism is MIXED + INTERMITTENT):** for each fixture, compare
emits with UUIDs stripped AND lines sorted:
```bash
for h in a b; do sed -E 's/\(uuid "[^"]*"\)//' /tmp/$h.sch | sort > /tmp/$h.sorted; done
diff -q /tmp/a.sorted /tmp/b.sorted   # empty => reorder-only ; non-empty => different geometry
```
- **reorder-only** (measured: `mcu_quad_decoupling`, `opamp_inverter` — same wires, only emission
  ORDER differs): the cheap, clean fix is a **final deterministic sort in `serialize`** of
  `geometry.wires` / labels / junctions by geometry. Wire emission order is electrically meaningless →
  connectivity-safe. This also IS 0b's canonicalization.
  ⚠ **The sort key must be a TOTAL order over the wire's full identity**, not one endpoint:
  `(tuple(sorted([(round(ax,3),round(ay,3)), (round(bx,3),round(by,3))])), net)` — both endpoints
  normalized, then net. A start-point-only key (`(round(x,3),round(y,3),net)`) **collides** for two
  same-net segments sharing a start point — a fanout from one node, an overlapping power-rail segment,
  or the **`same_net_doubled_wire` decoy (which deliberately draws colliding same-net segments)** —
  and an unstable sort over colliding keys re-introduces the exact nondeterminism the sort was meant to
  kill. If two wires are identical on the full key (a genuine duplicate), that's either harmless
  (dedup them) or the connectivity-bug bucket above — either way, don't let the tie-break fall back to
  list order.
- **genuinely different geometry** (measured: `four_sided_chip` — 3 unique `(pts` even after
  sorting → a *placement/comb* decision differs, not just wire order): a final sort does **NOT** fix
  this. You must find the `id()`-keyed decision. Trace `glue._run_once` → the comb planner /
  placement / `geometry.wires` assembly for a `set(...)` or `dict` of **un-frozen dataclass
  instances** (PowerSym, pin objects, net nodes, candidate routes/placements) iterated to *decide*
  geometry. Default object hashing is `id()` (allocation address) → cross-process drift. Fix:
  **impose a total order** at that site (sort by `(ref, pad, x, y, net)`) or **freeze the
  dataclasses** (`@dataclass(frozen=True, eq=True)`) so hashing is value-based.

Do the final-sort first (kills the reorder fixtures + gives you a stable 0b baseline), then chase
the residual geometry-divergent fixtures (`four_sided`, and re-check the rest of the corpus — only
4 fixtures were spot-checked).

⚠ **Effort expectation:** the reorder bucket is an afternoon (the serialize sort). The
geometry-divergent bucket is the **long pole** — it's an `id()`-keyed *placement/comb decision*, only
spot-checked on 4 of ~17 fixtures, and likely **several sites**; and because a nondeterministic
placement decision can change the *selected combo*, it's coupled to the selector-determinism
assertion (the combo-golden from "Localize the goldens"). Budget 0a as ~1 day for the easy bucket and
the rest of the week for the geometry/selection bucket — not uniformly "low effort."

**Gate — prove determinism STRUCTURALLY, then confirm by sampling (the order matters):** the
nondeterminism is *intermittent*, and a sampling test **cannot prove the absence** of an intermittent
bug — K=16 (or K=200) passing is fully consistent with a 1-in-N case still lurking. So the gate is two
layers, structural first:

1. **Structural (the real DoD):** eliminate the nondeterminism *class*, not the observed instances.
   The root cause is iteration over an `id()`-hashed collection (a `set`/`dict` of un-frozen objects)
   to produce output or a placement decision. Make that impossible: **freeze the dataclasses**
   (`@dataclass(frozen=True, eq=True)` → value-based hashing) and/or impose a total order at every
   such site. Then audit for the pattern (grep for `for … in {…}` / `set(`/`dict(` over object
   instances feeding emit or selection; consider a CI lint or a debug-build assertion that no
   output-feeding iteration touches an un-frozen-object set). Once true, determinism is a *property of
   the code*, not a probability. **This audit — "no `id()`-ordered iteration reaches output or
   selection" — is the gate, not the sample count.**
2. **Confirmation (catches what you missed):** in ONE process, **shuffle the spec's `parts`/`nets`
   order K times (K≥16, seeded), emit, assert identical canonical output** — input-order-independence
   is the property you actually need (stable across teammates/CI and spec re-serialization), the
   emit-side analogue of (D). Run it at high K (≥200) ONCE post-fix to build confidence, then K≥16 in
   CI for speed. Keep ONE cross-process `PYTHONHASHSEED=random` subprocess pair as a belt-and-
   suspenders smoke. Also assert **UUID-set stability** across the shuffles (don't strip them —
   they're identity-derived, and edit-preservation compares them). Evolve
   `tests/test_build_sch_determinism.py` into this; the existing within-process compare hides the drift.

⚠ A green sampling test on the `four_sided`-class geometry divergence is exactly the false-confidence
trap — do not call 0a done on the property test alone; the structural audit (layer 1) is what means
"it's actually gone."

**Note:** determinism is independently required by Phase 1 (the kickoff's "determinism fork"),
edit-preservation (rebuilds must be byte-stable or the lock contract lies), and review-diff sanity.
This is the single highest-leverage cheap win in the whole streamline.

---

## Task 0b — the golden harness

**⚠ Timing reality (measured 2026-06-09 — the kickoff's "byte-identical in seconds, not 26 min" is
wrong):** ONE auto-select `run_on_spec` is **40–120 s** (opamp 42 s, mcu 119 s, four_sided 116 s) —
the O(N²) lever sweep dominates, same reason the scorecard is 26 min. A full-corpus *auto-select*
golden is **~20 min, not seconds.** So build **two** goldens:
- **Fast emit-golden (the real inner loop for Phase 2 decompose):** emit each fixture under a FIXED
  combo — `run_on_spec(spec, **combo)` with explicit levers bypasses auto-select and runs a single
  `_run_once` (~1–5 s/fixture). Phase 2 changes no output and doesn't touch selection, so a fixed
  combo per fixture (record the combo `_select_lever_combo` picks today) is a complete, *fast* net.
- **Slow selection-golden (gates Phase 1/3):** the auto-select emit (~20 min full corpus). Run on
  commit / pre-merge, or on a reduced 3–4 fixture subset for the inner loop.

⚠ **Chicken-and-egg the kickoff misses:** Phase 3 (selector rewrite) is gated by the *slow* auto-select
golden, which **Phase 5 is supposed to speed up.** Either accept the ~20-min gate for Phase 3, run a
reduced corpus, or pull a slice of Phase 5 (candidate pruning) forward. Flag this when planning 3.

**Goal:** a gate that a behavior-preserving change (Phase 2) is byte-identical (fast path), and that
a behavior-changing change (1/3/4) shows a reviewed diff (slow path).

- For every corpus fixture, commit a golden of the **canonical** emitted `.kicad_sch`:
  - normalize UUIDs to a placeholder for the *comparison* — defensive only (they're identity-derived,
    not noise; their STABILITY is a 0a assertion, not stripped-because-noisy);
  - sort wires/labels/junctions for the comparison (only redundant if 0a already imposes a total
    emission order — which is the cleaner fix).
- Test: emit → canonicalize → assert == committed golden. Print the unified diff on mismatch.
- Provide a `--update-goldens` path (env var or marker) for the *reviewed* re-baseline of
  behavior-changing phases. A re-baseline PR must show the diff AND the lex/netlist gates below.
- Keep it OUT of the 26-min scorecard — this is the fast inner loop.

**Gate:** harness green on `main` before any Phase 2–4 edit.

---

## Task 0c — the netlist-equivalence harness (the cross-phase invariant)

**Why:** a selector/scoring/placement refactor must change only *how* the schematic is drawn, never
*what* is electrically connected. Byte-diff and human review both miss a dropped/merged net inside a
plausible-looking layout change. This is the test that catches it.

**Do NOT use `extraction/circuit_extractor.py`** — that's the VLM *image→circuit* path, wrong tool.
**Use KiCad's own netlist export** (authoritative connectivity from wires + labels + junctions).

**⚠ Two gotchas, both measured 2026-06-09 (a bare-file export returns 0 nets):**
1. **You MUST write a `.kicad_pro` next to the `.kicad_sch`** (`project_writer.build_pro(pro_path,
   sheet_uuid=…, project_name=…)`), same stem, before export — KiCad needs project context. With
   it: 9 nets on opamp; without it: **0 nets**. (`build_project`/`build_sch` already emit the .pro,
   so a real bundle is fine; a bare serialize is not.)
2. **Use the DEFAULT format**, not `--format kicadsexpr` (the latter gave 0 nets in testing):
   `kicad-cli sch export netlist -o out.net <file.kicad_sch>`. The "schematic has annotation errors"
   warning is **non-blocking** — nets still export.

Parse `out.net` (standard Eeschema netlist): `(net (code …) (name "GND") (node (ref "U1") (pin "2")) …)`
→ `{net_name: frozenset((ref, pin))}`.

**Two tiers (per the reconciliation — kicad-cli is heavy + not in every CI):**
- **Inner loop (fast, kicad-cli-free, ms):** an **in-process geometric netlist** — union-find over
  `geometry.wires` endpoints + label coincidences + junctions → `{net: frozenset(pins)}`. This is
  "did *my* geometry realize the spec." Runs per-edit. ⚠ **It partly marks its own homework:** label
  membership is by NAME (the spec's net name), so a bug that drops a *wire* while the *label* still
  names the net can slip past this tier. It reliably catches wire-merge / wire-cross / wrong-endpoint
  errors; the **kicad-cli tier is the real connectivity oracle** for a dropped-wire-but-label-present
  case. Don't over-trust the fast tier — it's the per-edit smoke, not the authoritative gate.
- **Authoritative gate (per-PR):** the `kicad-cli sch export netlist` cross-check above —
  independent connectivity (not sch_gd grading its own homework). **Pin the kicad-cli version**;
  netlist semantics drift across KiCad releases.

- **Harness:** `emitted_netlist(sch_path) -> {net: frozenset((ref,pin))}`. **Normalize the
  power-symbol injection:** the emit adds `#PWR_*` / `#FLG_*` pseudo-refs (GND/VCC/PWR_FLAG) that are
  NOT in the input spec — drop `#`-prefixed refs (or fold them into the rail) before comparing.
  Also match label-less nets by pin-set, not by KiCad's auto-assigned name.
- **The invariant test (gates every phase):** for each corpus spec, the emitted netlist's pin-set
  partition (minus power pseudo-refs) equals the **input spec's** net partition (same parts, same
  pins, same groupings). A refactor that changes the partition broke a connection — fail loud,
  regardless of bytes.
- Reuse the existing ERC clean-bill as a coarse complement (`kicad-cli sch erc` == 0 gated kinds),
  but netlist-equivalence is the precise one. ⚠ FIRST STEP: validate the harness reproduces the
  spec netlist on `main` for all 8+ corpus fixtures before trusting it as a gate.

**Gate:** netlist-equivalence green on `main` for the whole corpus before any edit, and re-run as a
required check on every phase (preserving or not). It is the one test that means "nothing broke."

---

## The verification ladder (how each later phase proves it works)

| Phase | byte-golden (0b) | netlist-equiv (0c) | lex non-regress | differential | property / agreement |
|---|---|---|---|---|---|
| 0a determinism | — | — | — | — | cross-process determinism test |
| 1 migration (legacy→sch_gd) | ✗ changes | ✅ **required** | ✅ per-fixture | ✅ legacy-vs-sch_gd output | + solar_charger reality gate |
| 2 decompose glue.py | ✅ identical | ✅ | n/a | — | — |
| 3 cascade→registry | ✗ changes | ✅ **required** | ✅ `new_lex ≤ old_lex` | ✅ **cascade-vs-registry** | ✅ order-independence |
| 4 unify scoring | ✗ changes | ✅ | ✅ gold stays 0 | — | ✅ **cross-consumer agreement** |
| 5 scalability | ✅ incrementality / ⚠ budget changes | ✅ | ✅ (budget) | — | ✅ **score-equivalence** + perf budget |

### Invariant toolkit (write these as reusable helpers in Phase 0; phases call them)
- **(B) lex non-regression** — `assert new_lex(fixture) <= old_lex(fixture)` componentwise (lethal,
  hard, soft, cosmetic). A re-baseline is legitimate ONLY if lex-equal-or-better, or an
  explicitly-counted, justified worsening. Turns "documented before/after counts" into a gate.
- **(C) differential / parallel-run** (Phase 3) — build the declarative pipeline behind a flag, keep
  the cascade, run BOTH on every fixture, assert the new combo is **lex-equal-or-better (never
  worse)** — NOT "identical" and NOT strict-dominate: the registry is *meant* to beat the cascade on
  diff_pair/regulator, and most fixtures should tie. Each strict improvement must be a reviewed,
  intended one. Scope it to Phase 3, delete the cascade the moment the corpus is proven (it doubles
  selector runtime).
- **(G) negative-control the harnesses** (do in Phase 0) — a gate that can't go red is worthless.
  Feed each harness a deliberately-broken emit (drop a net, swap two pins, delete/double a wire) and
  assert byte-golden / netlist-equiv / lex each FAIL on the right mutation. The difference between
  "green" and "green and meaningful."
- **Scope note — these guard correctness + stability, NOT taste.** Passing every gate here means
  *unchanged / connected / not-worse-on-counts*; none prove the schematic is *legible*. A layout can
  pass all of Phase 0 and read worse (the metrics are proxies — the standing anti-Goodhart risk).
  The CLAUDE.md "render it and look" + the VLM arbiter remain the only aesthetic checks.
- **(D) order-independence** (Phase 3) — shuffle lever-evaluation order (seeded, N perms), assert
  identical selection. Discriminating: FAILS on today's cascade, PASSES on a correct registry.
- **(E) cross-consumer agreement** (Phase 4) — for every fixture,
  `_serialized_lex().lethal == score_schematic().lethal == new_scorer().lethal`. Write it NOW; it is
  RED today (the kickoff's diff_pair 3-vs-0) and goes green exactly when Phase 4 lands.
- **(F) score-equivalence** (Phase 5) — split by sub-feature: **incremental rescoring + trigger-gated
  pruning are output-PRESERVING** → `incremental_score(spec) == full_score(spec)` and identical
  selection (byte-golden + this equivalence test apply; the kickoff's "n/a" is wrong for these). The
  **complexity budget (caps candidate count) is behavior-CHANGING** — it can drop a candidate that
  would have won → needs lex-non-regression (B) + a documented bound, NOT byte-golden. Plus the
  wall-clock/memory budget measured on solar_charger.

### Localize the goldens (diagnostic value)
Golden the intermediate decisions too, not only the final `.kicad_sch`: the **chosen lever combo**
and the **canonical score vector**, as separate fast checks. A failure then says WHERE it diverged
(trigger → selection → scoring → emit) instead of "bytes changed somewhere" — the difference between
a 5-minute fix and a bisect in a 5370-line module. ⚠ On behavior-CHANGING phases (1/3) the combo
*will* change by design — treat the combo-golden as a **diff-review aid, not a pass/fail gate**
there; (C)/(D) are the gates. (The combo-golden also doubles as the selector-determinism check from
the reconciliation: the chosen combo must be stable cross-order/cross-process.)

---

## Definition of done (Phase 0)

1. **Determinism:** the nondeterminism *class* is structurally eliminated — no `id()`-ordered
   iteration (un-frozen-object `set`/`dict`) reaches output or selection, verified by audit/lint — and
   the input-order property test (K shuffles) + a cross-process smoke confirm it for all corpus
   fixtures. The structural audit, not the sample count, is what makes this "done" (the bug is
   intermittent; sampling alone can't prove its absence).
2. **Golden harness:** committed canonical goldens + a fast green gate + a reviewed `--update`
   path.
3. **Netlist-equivalence harness:** green on the whole corpus; reusable helper the later phases call.
4. **Invariant helpers (B–F) stubbed/available** so Phases 1–5 wire them in, not reinvent them.
5. The FAST fixed-combo emit-golden runs the inner loop in ~1 min (a few fixtures) to a few minutes
   (full corpus); the slow auto-select selection-golden (~20 min) is the commit/pre-merge gate. Do
   NOT expect a "seconds" full-corpus auto-select golden — auto-select is 40–120 s/fixture.

When these are green on `main`, the kickoff's plan is safe to execute and each phase has a gate that
means what it says.

---

## Env & gotchas

- venv: `SilkRoute/kicad_mcp/.venv`; run with `PYTHONPATH=<worktree>/kicad_mcp` to override the
  editable install. Worktree for this work: `~/SilkRoute-e3`.
- `tests/conftest.py` pins `PYTHONHASHSEED=0` by re-exec — this MASKS the id()-based non-determinism
  inside the suite. Your determinism test must spawn subprocesses with a random seed to see the real
  behavior; do not trust an in-process compare.
- Slow gates: scorecard ~26 min, scaffold ~50 min, OOM in parallel — run sequentially, only to
  confirm. The Phase-0 harness is what lets you iterate without them.
- Corpus specs: `kicad_mcp/tests/datasets/hand_authored_references/*/spec.json` (incl. the 8
  gap-corpus fixtures + 3 decoys with locked specificity tests — `tests/test_gap_corpus_decoys.py`).
- Anti-Goodhart, lex-monotone, measure-on-the-serialized-artifact — unchanged from the feature loop.
  Re-baseline `_GD_FLOOR` only with documented before/after counts AND a green netlist-equivalence.
- glue.py is 5370 lines / `_run_once` ~1620 lines; the 8-stage override cascade is ~`glue.py:5032`+.
  Don't decompose (Phase 2) until 0a/0b/0c are green.
