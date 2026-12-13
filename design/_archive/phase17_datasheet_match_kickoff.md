# Phase 17 kickoff — closing the datasheet-match gaps (next session)

**Status: kickoff (design only).** Off `main` after the E3/E1/wide/return-via stack
merged (PRs SR-35→SR-36→SR-37→SR-38; main tip `d8f2183`). This doc scopes what's left to
make a recipe board actually *reproduce* a power-IC datasheet's recommended layout
— and, just as important, the **validation discipline** the last session paid for
in debugging.

Read first, in order:
1. `design/phase17_scope.md` — the as-built D1–D6 map.
2. `design/phase17_followup_kickoff.md` — E1/E2/E3/E4 threads + their landed notes
   and honest residuals (especially §E1, which carries two open follow-ups).
3. This doc.

The worked fixture throughout is the **TPS61235 boost** with the **real
`RWL0009A`** footprint, vendored at
`kicad_mcp/tests/datasets/phase17_tps61235/`.

> **Discipline (unchanged, and reinforced this session).** Every lever is opt-in /
> default-off byte-identical. Nothing ships on "looks like the datasheet figure" —
> it ships when it **measurably beats the unconstrained build** on a *gradeable*
> metric. The graders that exist: D6 placement (`recipes.grade_recipe_compliance`
> — hot-loop mounting inductance, pour presence) and the route-level tier
> (`recipes.route_grader.grade_route_compliance` — C5 continuity + SW→victim
> clearance). Add a grader before a lever, not after.

---

## What's on `main` now (build on, don't rebuild)

The datasheet "wide SW/VOUT trace" and "via the GND down" guidelines are realized:

- **Route grader (E3)** — `recipes/route_grader.py`: `grade_route_compliance`
  (continuity + SW→victim same-layer clearance), `compare_route_grades` (gate),
  `keepout_crosstalk_rules` (recipe keep-out → DSN crosstalk rules; filters
  power-net victims). TPS61235: continuity 1.0 vs 0.0, SW↔CC 2.0 vs 1.1 mm.
- **Wide traces** — `WideNet.width_mm` → `compile_recipes.width_overrides` →
  per-net `Wide_<NET>` net class (FR honours net-class width). TPS61235: SW
  0.2→0.4, VOUT 0.3→0.6 mm, DC-R −56/−65 %.
- **Return vias** — `recipes.generate_return_vias`: a GND via on each `gnd_stitch`
  cap pad, DRC-validated. TPS61235: D6 hot-loop inductance 23.7→14.2 nH (−40 %).
- **Hot-loop escape (E1)** — `recipes.generate_hot_loop_escape_wiring`: DRC-oracle
  partial-pin. Produces **DRC-clean stamped** geometry (offline-validated). ⚠ Its
  end-to-end *forced route* has two open gaps (below).
- **Pad-geometry correctness** — `analysis.pdn._parse_pads` now matches pcbnew
  (`R(-frot)`; KiCad's frame is y-down). This corrected two inflated numbers:
  E2 orientation −36.6 %→~20 %, and the E1 forced "−79 %" (a buggy-position run).

---

## Validation discipline this session paid for (read before writing code)

These cost real debugging time; honour them:

1. **pcbnew is ground truth for pad geometry.** `_parse_pads` looked right on
   un-rotated parts and was silently y-mirrored on rotated ones. Any new geometry
   that depends on pad/footprint positions must be checked against
   `pcbnew.GetPosition()` (bundled python) on a *rotated* part, not just eyeballed.
2. **Freerouting is run-to-run variable on dense boards.** Do **not** assert a
   stochastic FR margin (the E1 "forced < free" test was flaky). Prefer
   deterministic oracles: DRC on stamped geometry, and the D6 *placement*
   inductance grade (no routing). If you must assert a routed quantity, use a
   committed routed fixture or a generous tolerance, and say so.
3. **"DRC-clean when stamped" ≠ "the router can route around it."** The escape
   generator's pinned wires pass stamped DRC but can over-constrain FR (no room
   left → forced route fails). Pinning aggressiveness trades against routability —
   the recurring Phase-15/16 lesson.
4. **Anti-Goodhart, literally:** the parse bug *inflated* two "wins." Re-derive a
   metric from ground truth before trusting a big number.

---

## Threads, in priority order

### T1 — VOUT / SW copper pours (the datasheet's power islands) · medium · highest datasheet-match value left
**Why.** Figure 39 shows VOUT and the SW node as *poured copper islands*, not just
wide traces. D5 (`build_pcb(pour_specs=)`) already emits per-net/per-layer pours
and the compiler resolves `recipe.pours` → `pour_specs`. The TPS61235 recipe only
pours PGND today.
**Do.** Add VOUT (F.Cu) and SW (an inner layer) to the recipe `pours`; they flow
through the existing D5 path. The gap is **shaped outlines**: D5 pours are
full-rectangle insets, so a VOUT island would swallow the board — needs the
wishlisted **keep-out-aware pour outline** (cut the pour back to a region around
the relevant pads, clear of foreign nets + the SW keep-out).
**Oracle.** Pour lands on the right net+layer (already tested); the *electrical*
win is lower PDN impedance / better current spreading — grade with
`analysis.pdn` plane mesh or `ac_pdn` plane capacitance, recipe-poured vs not.
DRC-clean after refill (KiCad bundled-python ZONE_FILLER — see commands).
**Risk.** Shaped-outline geometry on a tiny board; validate the pour doesn't short
foreign nets (DRC).

### T2 — `inner_layer` / `min_vias` for SW (the deferred half of wide_nets) · medium-high
**Why.** The datasheet: SW is a "wide trace … with multiple vias to a second inner
layer." `WideNet.inner_layer`/`min_vias` are captured but **not realized** (the
compiler warns). This is the *same capability* as the return-via layer-drop.
**Do.** Reuse `generate_return_vias`' now-correct pad geometry to drop a via array
on the SW pad and continue SW on an inner layer. Compose with the SW pour (T1).
**Oracle.** SW current path resistance/inductance ↓ (the via array + inner copper);
DRC-clean. Same DC-resistance proxy used for wide traces.
**Risk.** Via-in-pad + inner-layer routing on a dense part; FR must accept the
inner-layer SW (net-class layer assignment).

### T3 — E1 force-path robustness (make the forced loop actually ship on-board) · high risk · research-grade
Two concrete, independent gaps (both documented in `phase17_followup_kickoff.md` §E1):
- **T3a — pin *less*.** `generate_hot_loop_escape_wiring` truncates to
  *stamped*-DRC-clean, which over-constrains FR (forced route fails on the dense
  fixture). The generator needs a routability signal, not just DRC: pin the loop
  only where it leaves FR a channel (e.g., validate against an actual *route*, not
  just stamped DRC; or cap the pinned fraction; or pin on an inner layer). The
  scratch generator (finer step) happened to route — that's a hint, not a fix.
- **T3b — re-stamp on the routed board.** `stamp_fixed` can't re-add the loop
  after SES import (KiCad drops the native `(net N "name")` table; SES tracks use
  `(net "NAME")`). Fix = reserialize the imported board to native (round-trip
  through `kicad-cli pcb`/pcbnew) before stamping, or stamp by net-name.
**Oracle.** Forced route *completes* DRC-clean AND the pinned loop is physically on
the final board AND its routed loop length/inductance beats the free route —
reproducibly (not a single FR run). This is the bar E1 has not yet met.
**Note.** Consider whether the *pre-route* stamp path (stamp the loop on the
unrouted board, then route — which works, per return vias) is the better force
model than post-route stamping. That may dissolve T3b entirely.

### T4 — a less-cramped fixture (unblocks honest end-to-end demos) · low · enabling
**Why.** The real `RWL0009A` is a 2.6 mm 9-pad QFN; under the 0.15 mm Power
netclass it carries *intrinsic* pad-to-pad clearance errors, and its fine-pitch
escapes are why wide-SW-0.6 strands and the forced loop over-constrains. Several
"whole-board DRC-clean" claims are blocked by the footprint, not the levers.
**Do.** Add a second recipe fixture on a roomier part (e.g. a larger QFN/QFN-EP
power IC, or a footprint variant with relaxed pad spacing / a per-pad clearance
exception). Bind an existing or new recipe to it.
**Oracle.** The full guide+force path reaches **whole-board DRC-clean** there,
demonstrating the levers aren't footprint-bound. Also lets E3 grade more nets.

### T5 — structural recipe expressiveness (longer-horizon) · high
- **AGND/PGND split + single-point tie** — the pipeline merges all grounds into
  one `GND`; the datasheet separates analog/power grounds joined near the IC.
  Needs split-ground modeling in the binder + pour generator.
- **Between-pins placement** — D2 anchors a cap "near a pin"; the datasheet wants
  the output caps *between* the VOUT and PGND pins. Needs pad-pair-targeted
  relative anchors + the deferred `side:"opposite"`/backside frame.
- **Footprint thermal/PGND pad + via-in-pad** — explicit non-goal (footprint-lib).

### T6 — MCP surface for the route grader · trivial
Mirror the placement `grade_layout_recipe` MCP tool with a `grade_route_layout`
(routed pcb + recipe → `RouteGrade`). Thin follow-up.

---

## Suggested sequencing
**T1 (VOUT/SW pours) → T2 (SW inner-layer + via array)** are the highest
datasheet-match value and reuse shipped machinery (D5 pours, return-via geometry).
**T4 (roomier fixture)** is cheap and unblocks honest whole-board demos for
everything else — consider doing it first. **T3 (force-path robustness)** is the
research-grade headline; T3a is the crux. T5 is longer-horizon; T6 is a freebie.

Cross-cutting: opt-in / default-off byte-identical; grade every lever vs the
unconstrained build; validate geometry against pcbnew; don't assert FR-stochastic
numbers.

---

## Environment & commands

Worktree (this session's): `~/SilkRoute-e3` — but the work is on
`main` now, so a fresh worktree off `main` is fine. The worktree has **no venv**;
use the main checkout's:

```
# offline tests / builds
PYTHONPATH=<worktree>/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python ...

# Freerouting + DSN export need extra env:
FREEROUTING_JAVA=$HOME/.local/opt/jdk25/bin/java \
KICAD_BUNDLED_PYTHON=$HOME/.local/opt/AppDir/bin/python3.11 \
PYTHONPATH=<worktree>/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python ...

# zone refill (for faithful pour renders / pour DRC) — KiCad bundled python:
PYTHONPATH=$HOME/.local/opt/AppDir/shared/lib/python3.11/dist-packages \
  $HOME/.local/opt/AppDir/bin/python3.11 refill.py board.kicad_pcb

# pcbnew pad ground-truth (verify any new pad geometry):
$HOME/.local/opt/AppDir/bin/python3.11 -c "import pcbnew; ..."  # GetPosition()
```

Tests: default suite skips `@pytest.mark.freerouting`; run those explicitly with
the FR env. The Phase-17 recipe group: `tests/test_layout_recipe_*.py`,
`test_recipe_grader.py`, `test_route_grader.py`, `test_return_vias.py`,
`test_wide_traces.py`, `test_hot_loop_escape.py`, `test_orientation.py`,
`test_tps61235_recipe.py`.

Fixture builder pattern (every test inlines it): register `RWL0009A` via
`footprint_to_catalog_entry(parse_kicad_mod(...))` into
`pcb_writer.FOOTPRINT_CATALOG`, then `build_project(spec, …, place_board=True,
layout_recipes=["tps61235"])`.

Output PDFs from last session (for reference):
`~/Downloads/tps61235-output-20260606/` and `…-wide-20260606/`.
