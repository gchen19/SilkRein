# Phase 16 Thread C (slice 1) — crosstalk-aware aggressor/victim spacing

**Status: DONE (SI rule + validation; the validated spacing is the
router-consumable output).** Off `phase16-electrical-placement-kickoff`. Thread C
turns SI analysis from a post-hoc check into a *constraint* that steers routing.
The discipline (carried from Phase 15/B): validate the cheap rule against an
oracle before it gates routing. openEMS (the field oracle) isn't installed here,
so — as the kickoff permits — the rule is validated against the **published
coupled-line reference** (IPC-2141A coupled microstrip/stripline).

## The rule

Keep high-dV/dt (aggressor) nets far enough from sensitive (victim) nets that the
coupling coefficient `k` stays ≤ a target. The proxy is the IPC-2141A edge-
coupled coupling term `k = A·e^(−B·s/h)` (microstrip A,B = 0.48, 0.96 vs s/h;
stripline 0.347, 2.9 vs s/b) — the same coefficient that sets `Zdiff = 2·Z0·(1−k)`
(the diff-Z0 functions now share it). The spacing that achieves a target is its
inverse, `crosstalk_min_spacing(h, k_target) = (h/B)·ln(A/k_target)`;
`crosstalk_spacing_for_layer(stackup, layer, k_target)` resolves microstrip-vs-
stripline + the dielectric height from the board stackup.

## The finding: the "3·W rule" is geometry-dependent

`k` contains the spacing/**height** ratio (s/h) and **no width term at all**. The
ubiquitous "route aggressors ≥ 3× the trace width away" rule of thumb therefore
does *not* hold coupling constant — it ties spacing to the wrong variable.
Coupling at `s = 3·w` across realistic geometry:

| w (mm) \ h (mm) | 0.1 | 0.2 | 0.5 |
|---|---|---|---|
| 0.1 | 0.027 | 0.114 | **0.270** |
| 0.2 | 0.0015 | 0.027 | 0.152 |
| 0.4 | ~0 | 0.0015 | 0.048 |

`k` spans **~0 … 0.27** at "3·W" — over a decade of coupling for the same rule.
A thin trace on a thick dielectric (w=0.1, h=0.5) at 3·W still couples 0.27; a
fat trace on a thin dielectric is wildly over-spaced. The **height**-based rule
holds it constant: for `k_target = 0.05`, `s = 2.36·h` for *every* height (and
every width). So an SI spacing constraint must be sized from the stackup height,
not the trace width — exactly the kind of plausible-but-wrong rule the validation
gate exists to catch (the SI analogue of B1's RUDY).

Encoded in `tests/test_crosstalk_spacing.py`
(`test_3w_rule_is_not_constant_coupling`, `test_height_rule_holds_coupling_constant`).

## What ships

- `impedance.coupled_microstrip_coupling` / `coupled_stripline_coupling` —
  the coupling proxy; the diff-Z0 functions refactored to share it (numerically
  identical, guarded by a test).
- `impedance.crosstalk_min_spacing(h, k_target, kind=…)` — the spacing solver.
- `impedance.crosstalk_spacing_for_layer(stackup, layer, k_target)` — the
  router-consumable spacing, resolved from the board stackup.

## Caveats / next

- **openEMS field validation pending.** The coupling law is validated against the
  IPC-2141A reference (and is self-consistent with the shipped diff-Z0 model); a
  handful of full-wave coupled-line NEXT/FEXT runs should calibrate `A,B` and
  confirm `k` tracks measured crosstalk. The *qualitative* result — coupling is
  s/h-driven, 3·W is geometry-dependent — is model-independent.
- **Gating routing.** The validated spacing is a number; turning it into an
  enforced constraint needs (a) an aggressor/victim **net classification**
  (high-dV/dt clocks/switch-nodes vs analog/feedback/reset — `annotate` +
  `derive_switcher_keepouts` already tag some of this) and (b) emitting a
  per-class-pair **clearance / custom DRC rule** the router (Freerouting / KiCad)
  consumes. That's the next Thread-C slice; this one delivers the validated rule
  it will use.
- Other Thread-C rules (length/skew match, reference-plane continuity, the
  geometric switcher keepout now unblocked by Thread-A placement) are separate
  validated slices.

## Slice 2 — gate routing (DONE)

The validated spacing is now an *enforced* routing constraint, not just a number.

- `layout_rules.derive_crosstalk_rules(graph, min_spacing_mm, switch_nets=…)`
  classifies **aggressors** (clock/oscillator `signal_class` + switch-node nets)
  vs **victims** (sensitive: reset / feedback / high-Z, minus aggressors) and
  emits one `CrosstalkRule` per aggressor×victim pair at the slice-1 spacing.
- `layout_rules.render_crosstalk_dru(rules)` renders a KiCad **`.kicad_dru`**
  custom-rules file: one net-name-conditioned clearance per pair.
- `build_project(crosstalk_rules=True)` resolves the spacing from the *emitted
  board's stackup* (`crosstalk_spacing_for_layer`), derives the rules, and writes
  `<project>.kicad_dru` (surfaced as `files["dru"]`). Default-off ⇒ no sidecar.

**It genuinely gates routing** (verified): `kicad-cli pcb drc` loads
`<board>.kicad_dru` and enforces it — a CLK pad 1 mm from a RESET pad passes the
default clearance but **fails** a 3 mm crosstalk rule (`clearance` violation).
The correct condition token is `A.NetName` / `B.NetName` (not `A.Net` — which
silently never matches). `tests/test_crosstalk_routing_rules.py`.

**Caveats:** the rule is KiCad-DRC-enforced; the Freerouting autorouter consuming
it (via DSN clearance classes) is best-effort and not yet wired. The aggressor/
victim classifier is name/tag-based (`annotate` quirk: a `V`-prefixed feedback
net like `VFB` is read as a power rail, not a victim — use a non-`V` feedback
name). openEMS A,B calibration (slice 1) still pending.

## Slice 3 — geometric switcher keep-out (DONE)

12d emitted switcher-keepout *guidance* (loop, radius, sensitive nets) but no
geometry — the 12d non-goal "needs component x/y", which **Thread A's placement
now provides**. The guidance becomes a real **rule area**:

- `layout_rules.switcher_keepout_geometry(keepout, positions)` → a polygon over
  the switching loop (centroid of the *placed* loop components + the suggested
  radius, a 12-gon).
- `pcb_writer._emit_keepout_zone(name, polygon, layers)` → a named keep-out
  `(zone … (keepout …) (name …))` (the autorouter avoids it; the name lets a
  rule reference it).
- `layout_rules.keepout_dru_rules(areas)` → `(rule (condition "A.insideArea('…')
  && A.NetName == '<sensitive>'") (constraint disallow track via))` per sensitive
  net — the **`insideArea`** form, which shares the slice-2 `.kicad_dru`.
- `build_pcb(switcher_keepouts=True)` emits the zone(s) (needs `place_board` for
  x/y) + returns the area metadata; `build_project(switcher_keepouts=True)` folds
  the rules into the project `.kicad_dru`.

**Detection on authored specs.** `derive_switcher_keepouts` is pin-function-based;
the authoring bridge sets `pinfunction=None`, so it finds nothing. Added
`switcher_keepouts_by_name` — a net whose bare name is a switch token
(`SW`/`LX`/`PH`/`PHASE`/`SWN`/…) **and** carries an inductor is a switch node (the
same structural confirmation, by name). `build_pcb` runs both detectors, deduped.

**Verified enforced:** a RESET track inside the keep-out region passes default
DRC, but with the named zone + the `insideArea` `.kicad_dru` rule it fails
(`items_not_allowed`). The bare `(keepout (tracks not_allowed))` alone was *not*
enforced by `kicad-cli` (like the pour fill) — the `insideArea` rule is what
makes it bite. `tests/test_switcher_keepout.py`. Default-off byte-identical.

## Slice 4 — length / skew matching (DONE)

Diff pairs and parallel buses must route to equal length. Realized as a KiCad
`.kicad_dru` `skew` constraint over each group (KiCad `pcb drc` flags
`skew_out_of_range` — verified):

- `layout_rules.derive_length_match_rules(graph, diff_skew_mm=, bus_groups=,
  bus_skew_mm=)` — diff pairs auto-group from 12a's `diff_partner` (each pair
  once); buses come from an explicit `bus_groups` (`logical_signal_group` isn't
  auto-populated, so buses are caller-named).
- `layout_rules.length_match_dru_rules(rules)` — `(constraint skew (max …mm))`
  with the condition ORing the group's `A.NetName`s.
- `build_project(length_match=True, bus_groups=…)` folds them into the shared
  project `.kicad_dru`.

**The caveat (validated vs the propagation-delay model).** A physical-length (mm)
skew budget *is* a delay budget only when the matched nets share a layer (same
εeff). A microstrip (εeff ≈ 3.3 on FR4) and a stripline (εeff = εr = 4.5) of
**equal length** have **different delays** (`propagation_delay_ps_per_mm` =
√εeff/c) — a real time skew (> 5 ps over 20 mm) at zero length skew. So:
- **Diff pairs** are coupled / same-layer ⇒ mm-skew is delay-accurate. ✓
- **Buses that change layers** ⇒ mm-skew under/over-counts; use the delay-accurate
  post-route `impedance.analyze_length_match` (it converts each net's length via
  its own layer εeff). KiCad's `skew` is mm-only here (a time-unit `(max …ns)`
  rule didn't fire under `kicad-cli` without stackup delay context).

`tests/test_length_match.py` (incl. the `skew_out_of_range` enforcement proof +
the cross-layer delay caveat). Default-off byte-identical.

## Slice 5 — reference-plane continuity (DONE)

A high-speed trace needs a continuous return *directly under it* — a GND pour on
a physically adjacent layer. Off the pour edge, across a split/slot, or on a
layer with no adjacent plane, the return current detours: an impedance
discontinuity + an EMI antenna. **KiCad has no native plane-continuity DRC** (no
`clearance`/`skew`/`disallow` analogue), so — unlike C1–C4 — this rule is realized
as a post-route **grader**, not a `.kicad_dru` constraint:

- `pdn.analyze_reference_plane_continuity(pcb, signal_nets, reference_nets=("GND",))`
  samples each signal trace and marks each point *covered* when a reference pour
  on a physically-adjacent copper layer (prev/next in the layer-table stack
  order) contains it (`_point_in_poly`). Reports per-net coverage fraction + the
  unreferenced `gap_runs`.
- Detects the three failure modes: full coverage ✓, a **plane split/slot** the
  trace crosses (coverage < 1, gap run), and **no adjacent reference** (signal on
  a layer whose neighbours carry no GND pour → coverage 0).

A grader like `analyze_length_match` (pair it with the routed board). The routing
fix it points at: keep the trace over the pour + a **return-path stitch via** at
each layer change (the B′.3 return-path flavour — the bridge from C back into B′).
openEMS return-path/field validation pending (not installed). Validated
functionally against all three cases; `tests/test_reference_plane_continuity.py`.

---

**Thread C summary.** Four routing-gating rules share one project `.kicad_dru`
(crosstalk clearance, switcher-keepout `insideArea`, diff/bus skew) + one
post-route grader (reference-plane continuity) for the rule KiCad can't express.
Each validated; openEMS field calibration (crosstalk A,B; return-path) pending on
the solver, which isn't installed in this environment.
