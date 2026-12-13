# Phase 17 kickoff — session 4 (after PR SR-40)

**Status: kickoff (design only).** Written after **PR SR-40 merged** (`ca17b5b`) —
session 3 shipped T6 (route-grader MCP), F1 (pcbnew-correct pad rotation, 3-site
sign-cancellation), F2 (inline wide-net vias), T3 (force path ships as pre-route
copper), T5b (between-pins anchors), and a `PYTHONHASHSEED` pin for a
deterministic test suite. This scopes what's left — **read C0 first, it gates the
trust of session 3's headline numbers.**

Read first: `design/phase17_session3_kickoff.md` (the parent), the as-built
findings in `design/phase17_t5a_agnd_pgnd_split_deferred.md`, and **GitHub issue
SR-41** (production placement determinism).

> **Discipline (unchanged).** Opt-in / default-off byte-identical. Ships only when
> it **measurably beats the unconstrained build** on a *gradeable* metric. The
> grader precedes the lever. A proxy that doesn't move the oracle is dead.

---

## C0 — ⭐ FOOTPRINT FIDELITY: re-validate the geometric grades on the REAL part · ✅ **DONE** (`design/phase17_c0_footprint_revalidation.md`)

> **Resolved 2026-06-07.** `QFN9P_ROOMY` was **invalid** (a synthetic footprint
> can't test datasheet-match) and is **removed** — all TPS61235 grading now runs on
> the genuine part: the real `RWL0009A` footprint AND the real `TPS61235PRWLR` symbol
> (both vendored byte-identically from `solar_charger/ul_TPS61235PRWLR/KiCADv6/`,
> symbol injected via `extra_lib_symbols`; previously faked as `Conn_01x09`). Needed a
> production fix so vendor symbols parse (one-line UltraLibrarian pins). Re-graded:
> **T3 −60.9%** (vs −59.1%), **F2 SW 8.25× / VOUT 5.14×**, **T5b −28% vs single /
> −80% vs free** (span larger — real VIN/PGND are diagonal, not edge-adjacent; the
> "adjacent" framing was fictitious → C4). Real symbol's `power_in` pins surface 3
> expected `power_pin_not_driven` ERC errors (grades use `schematic_parity=False`,
> unaffected). 33 phase17 + 103 symbol/authoring tests green. The original scope text
> follows for reference.

**The problem.** Session 3's headline *geometric* wins — T3 forced-loop inductance
(−55 %), T5b between-pins bridge span (−34 %), and the F2 island spreading — were
demonstrated on the **synthetic `QFN9P_ROOMY` fixture**
(`tests/datasets/phase17_roomy_boost/`), whose pins are an **arbitrary 3×3 grid
that does NOT match the datasheet RWL pinout**. The relative arrangement is
scrambled:

| pin | func | REAL `RWL0009A` (mm) | `QFN9P_ROOMY` (mm) |
|----|------|--------------------|--------------------|
| 1  | PGND | (−0.90, −0.77)     | (−2.0, −2.0) |
| 2  | SW   | ( 0.00, −0.17) big | ( 0.0, −2.0) |
| 3  | VIN  | (−1.15, +0.47)     | (−2.0,  0.0) |
| 4  | CC   | (−0.75, +1.15)     | (+2.0,  0.0) ⚠ |
| 5  | AGND | (−0.25, +1.15)     | ( 0.0,  0.0) ⚠ |
| 6  | FB   | (+0.25, +1.15)     | (−2.0, +2.0) ⚠ |
| 7  | EN   | (+0.75, +1.15)     | ( 0.0, +2.0) |
| 8  | INACT| (+1.15, +0.47)     | (+2.0, +2.0) |
| 9  | VOUT | (+0.72, −0.77)     | (+2.0, −2.0) |

So the T5b demo ("VIN(3) and PGND(1) adjacent on the left edge → bridge them")
holds on `QFN9P_ROOMY` (both at x=−2) but is *fictitious* on the real part (VIN at
(−1.15, +0.47), PGND at (−0.90, −0.77) — diagonal). The numbers aren't trustworthy
as "the TPS61235 win".

**What's actually correct.** The real footprint
`tests/datasets/phase17_tps61235/footprints.pretty/RWL0009A.kicad_mod` is
**byte-identical to the canonical `solar_charger/ul_TPS61235PRWLR/KiCADv6/
footprints.pretty/RWL0009A.kicad_mod`** (the UltraLibrarian export, tag
`TPS61235PRWLR`), and the recipe `pin_map` matches the datasheet pinout exactly.
The route-grader tests (`test_route_grader.py`) already use it. So the **footprint
file is right**; the fixture used for the geometric demos was not.

**Why `QFN9P_ROOMY` was used.** The real RWL is a 2.6 mm VQFN — cramped enough that
the whole routed board carries intrinsic pad-clearance DRC errors (the E1 finding).
`QFN9P_ROOMY` was introduced (T4) to give DRC headroom + prove the recipe binds to
a second footprint. That's a legitimate *binder* test, but its scrambled geometry
makes it an illegitimate *grading* reference.

**Do.**
1. **Re-grade T3 / T5b / F2 on the real `RWL0009A`** (and on `solar_charger`'s real
   `U3` instance). Report the honest numbers — they will differ. The pre-route
   grades (D6 inductance, pour spreading, bridge span) are route-free and
   deterministic, so this is cheap; the DRC-clean / forced-route claims need the
   cramped-board caveat carried forward.
2. **Fix `QFN9P_ROOMY` to be a *true* relaxed-pitch RWL** — same relative pin
   arrangement (PGND top-left, VOUT top-right, SW mid-left, VIN left, INACT right,
   CC/AGND/FB/EN across the bottom), just scaled to a larger pitch — OR retire it
   from geometric grading and keep it binder-only. A pitch-scaled-but-faithful
   roomy fixture is the right way to get DRC headroom *and* representative geometry.
3. **For between-pins (T5b)**, pick a part/fixture whose datasheet *actually* places
   two functional pins adjacent (the real RWL has VIN/PGND roughly left-edge but the
   datasheet's "output caps between VOUT and PGND" has them as opposite top corners
   with SW between — so the lever's headline example needs a part where it's true).

**Oracle.** The session-3 geometric wins reproduce (or are honestly restated) on the
real footprint; `QFN9P_ROOMY` either matches the RWL relative arrangement or is no
longer cited for a geometric grade. **Risk: low (data + re-measurement), high value
(it's the trust of the headline numbers).**

The regenerated PDFs in `kicad_mcp/renders/phase17/session3-output-20260607/`
(`tps61235_real.*`) now use the real footprint; the `QFN9P_ROOMY` renders were
removed.

---

## C1 — production placement determinism (issue SR-41) · correctness

The conftest seed-pin makes *tests* reproducible; `build_sch` is still
`PYTHONHASHSEED`-dependent in production, violating the byte-identical guarantee.
Audit every hash-ordered placement tie-break (`decoupler_snap._resolve_consumer`'s
bare set is the confirmed first one; both `snap_decouplers_to_consumers` call sites
omit `stable_order`), make each deterministic, **re-baseline `solar_charger` + the
raking corpus**, then remove the conftest pin. Acceptance: `build_sch` byte-identical
across seeds. Full scope in **issue SR-41**. **Risk: medium** (re-baseline churn).

---

## C2 — T5a coupling grader (unblock the deferred structural lever) · research

AGND/PGND split + single-point tie needs a metric the repo lacks (its win is AC
isolation; DC/continuity graders score a split *worse*). Build a DC current-injection
solve on the existing `analysis.pdn` resistor mesh: drive the hot-loop return current
PGND-pin→tie, measure the fraction of current density that crosses into the AGND
region (a split + single-point tie → ~0; a solid plane spreads it). Then the
split-copper pour modeling (two regions on one net + a tie) + a fixture with the
analog parts clustered apart. Full scope in
`design/phase17_t5a_agnd_pgnd_split_deferred.md`. **Risk: high** (new analysis).

---

## C3 — T3 whole-board DRC-clean (close the FR-stochastic tail) · medium

The forced loop ships and beats the free route deterministically, but Freerouting
intermittently leaves a sub-µm clearance miss on an unrelated net (a VIN track
grazing the switch pad at 0.1989 vs 0.200 mm). Try a deterministic FR seed, more
passes, or a cheap post-route DRC-repair nudge so the *whole* board is reproducibly
clean — not just the loop. Pairs with C0 (do it on the real footprint).

---

## C4 — recipe-library breadth · ✅ **DONE** (`library/tps25810.json`)

> **Done 2026-06-07.** Transcribed **TPS25810** (USB Type-C source controller) from
> the datasheet (SLVSCR1C §10 + Figure 29) into `recipes/library/tps25810.json` — a
> third topology: a power *switch* (no inductor / no SW node), so the hot loop is the
> **input** bypass cap (IN1↔GND), not an output loop. ⭐ It supplies the clean
> edge-adjacent **between-pins (T5b)** showcase the diagonal RWL0009A lacked: the
> 100 kΩ current-set resistor bridges **REF (10) and REF_RTN (9)** — genuinely
> adjacent bottom-edge pins. Stress-tested the binder by adding `pullup`/`resistor`
> → `R` to `COMPANION_ROLE_PREFIX` (open-drain pull-ups + the REF resistor are the
> first resistor companions). Binder test `tests/test_tps25810_recipe.py` (7 green).
> Original scope text follows.

A third part (e.g. **TPS25810 USB-PD**) keeps stress-testing the schema/binder and
would exercise `between` (T5b) on a part whose VOUT/PGND pins *are* adjacent, plus
the force path on a different topology. ~30 min datasheet transcription + a binder
test against `solar_charger`.

## Wishlist (don't block)
- **Keep-out-aware pour outlines** — cut the island/plane rectangles back around the
  switcher keep-out / foreign nets for cleaner SW/VOUT islands.
- **openEMS validation** — field-solve the island DC-spreading + loop-inductance
  proxies on a handful of cases (openEMS not installed here).

## Suggested sequencing
**C0 (footprint re-validation) → C1 (determinism) first** — both are correctness
that protect the work already shipped. C2 is the research headline; C3/C4/wishlist
are opportunistic.

## Environment & commands
Worktree this session: `~/SilkRoute-e3`. Use the main checkout's venv +
`PYTHONPATH=<worktree>/kicad_mcp`. Live route: `FREEROUTING_JAVA=$HOME/.local/opt/
jdk25/bin/java`, `KICAD_BUNDLED_PYTHON=$HOME/.local/opt/AppDir/bin/python3.11`. Zone
refill / pcbnew ground truth: the AppDir python. Tests are deterministic via
`tests/conftest.py` (`PYTHONHASHSEED=0`); pass an explicit `PYTHONHASHSEED` to
reproduce a specific layout.
