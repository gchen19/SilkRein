# Recommendation: a constructive, motif-based schematic generator

**2026-06-17.** Outcome of the greenfield learning experiment (see
`sch_constructive_kickoff_2026-06-17.md` + `CONCLUSIONS.md`). Evidence: 6
iterations, measured on four_sided_chip, bq25622_charger, dual_ldo_power_tree,
and multi_sheet_power_rail, every output diagnosed with ALL detectors on and
eyeballed against the hand ref. Posture was a learning experiment — this is the
recommendation, not shipped code; prototypes live in `experiments/greenfield_sch/`.

## TL;DR

Stop hill-climbing a geometry scorer with a growing library of placement levers
+ per-component wire-forcing. The treadmill (each iteration reopens an old
defect) is structural: greedy local search against an incomplete proxy. The fix
is **construct, don't repair** — emit each functional sub-circuit from a
parameterized motif that is clean by construction, selected by **connectivity
intent**, and place motifs by **datasheet-style perimeter assignment** rather
than force-directed scatter. Keep what already works (subsystem grouping,
multi-sheet emission, net-scoping, the detectors); replace only the
**intra-cluster placement + reactive routing** layer, which is where the
treadmill actually lives.

## What the experiment established

- **H0 — the proxy lies (quantified).** On four_sided the *gold* has MORE total
  diag defects than sch_gd (55 vs 39) yet reads far cleaner — 44 are
  symbol-intrinsic pin-text noise both share. Total defect count and the lex
  tuple are anti-correlated with legibility. The only honest measure is
  per-kind-vs-gold on the kinds the gold scores 0, plus the eyeball.

- **H1 — a motif is clean by construction, geometrically AND electrically (2
  fixtures + negative control).** The grid-native `decouple_grid` emits ZERO
  matter-kind geometric defects AND passes the electrical gate (ERC 0 + netlist ==
  spec) on a synthetic 2-pin IC (fully ERC-clean) and a real BQ25622, with a
  deliberate-short negative control correctly failing. **History (2026-06-17):** the
  first version was GEOMETRY-only and electrically broken — parts off the 1.27mm
  grid (wires didn't bond) and a rotation-sign bug swapped VCC/GND and shorted the
  rail (both invisible to the geometric diag, caught only by ERC). Fixed by: snap
  parts to grid + query the cap's actual pin positions (no inverse-rotation) + stub
  the power glyph off the cap pin so it clears adjacent IC pins. This is precisely
  why the electrical gate is mandatory (below).

- **H2 — separation is already solved; the lever is intra-cluster placement.**
  Strong form refuted: sch_gd's grouping already splits designs into subsystem
  boxes (dual_ldo → 2 boxes; bq is genuinely 1 subsystem). The gold's advantage
  is entirely WITHIN a cluster — it places each functional motif beside the pins
  it serves; sch_gd's force-directed solver scatters them (bq's STAT LED flung
  ~80mm from its pin, 2 overlay-short lethals).

- **H3 — higher-order machinery works; it's gated out of sch_gd.** Multi-sheet
  emits cleanly via `sch/hierarchy.py`: partition → root + sub-sheets, shared
  rails bound across sheets by power symbols (the correct net-scope rule),
  unused pins no-connected, ERC-clean except a minor off-grid warning. sch_gd
  itself `raise`s on multi-sheet, so none of its legibility work reaches
  multi-page designs.

- **H4 — intent replaces wire-forcing.** The spec already carries intent
  (`decouples:"U1.3"`); motifs consume a pin reference, not forced wires. A
  small intent vocabulary covers the escalation the current work fears.

**The one thread through all of it:** the unsolved problem is always
**intra-cluster constructive motif placement**. Grouping, separation,
net-scoping, sheets, and the detectors are already in good shape.

## Recommended architecture

A 4-stage pipeline. Stages 1, 2 (grouping/net-scope) and 4 (emit/detectors)
REUSE existing code; only stage 3 is new and replaces the force-directed
placer + score-gated reactive router + lever registry.

```
spec + intent ─▶ [1 group]  ─▶ [2 net-scope] ─▶ [3 CONSTRUCT] ─▶ [4 emit+verify]
                  (reuse)        (reuse)           (NEW)            (reuse serialize
                  layer3         power→sym;        motifs +         + detectors as
                  subsystem      signal→label;     perimeter        REGRESSION TESTS,
                  partition      sheet pins        placer           not a search target)
```

**Stage 3 — the constructive core (new):**

1. **Motif library.** Each functional sub-circuit is a parameterized routine
   that, given its anchor pin(s) + nets, emits placement + wires + power symbols
   that are clean by construction (verified: 0 matter-kinds). Starter set:
   `decouple_pin`, `pull_resistor`, `series_resistor`, `termination`,
   `indicator_chain`, `feedback_net`, `rc_filter`. Adding a circuit pattern =
   adding ONE motif, fixed once — not an N² lever.

2. **Intent → motif selection.** The agent describes intent, not geometry:
   `decouples:"U1.VDD"`, `pullup_on:"U1.SCL"`, `indicator_on:"U1.STAT"`,
   `feedback:{from,to}`, etc. Each token selects a motif and supplies its anchor.
   This is the direct replacement for per-component JSON wire-forcing.

3. **Perimeter placer.** For each IC, assign every attached motif to the
   pin-side it belongs to and lay the instances out along that side's lane with
   ≥ (body+glyph) spacing, datasheet-style — the gold's organizing principle.
   This is the ONE genuinely unsolved piece (see caveats).

**Stage 4 — verifiers, not the objective. GEOMETRY *and* ELECTRICAL.** Run the
full geometric detector set AND `kicad-cli sch erc` + netlist-equivalence-vs-spec
as REGRESSION GATES on every motif/placer output. The geometric diag is necessary
but NOT sufficient — it is blind to connectivity (a wire 0.05mm off a pin renders
identically and scores clean but does not bond). A motif must pass: 0 matter-kind
geometric defects AND 0 unconnected_wire_endpoint / 0 endpoint_off_grid / 0
multiple_net_names (VCC↔GND-style shorts) AND netlist == spec. A motif that ever
fails is one bug fixed in that motif — never a lever. This is what breaks the
treadmill: the verifiers stop steering a search.

**Grid is load-bearing.** Every part and every motif anchor MUST be snapped to the
1.27mm connection grid BEFORE wires are computed, and motif glyph/PWR_FLAG offsets
must be grid multiples chosen so they never collide into a short when snapped.
Euclidean placement does NOT yield connected wires (the experiment's motifs all
sat off-grid and silently failed to bond — 2026-06-17 correction).

**Multi-sheet:** route multi-sheet designs THROUGH the existing hierarchy path
(don't reject them) and run stage 3 per sub-sheet. Net-scope rule, already
implemented: power → power symbol (global by name); cross-sheet signal → global
/ hierarchical label + root sheet pins; intra-cluster → local wire.

## Why this kills the treadmill

| Treadmill mechanism (today)                    | Constructive replacement                |
|------------------------------------------------|-----------------------------------------|
| Greedy search vs an incomplete proxy           | No search — geometry derived from pins  |
| Detectors partly gated, partly diag-only       | ALL detectors are regression gates      |
| N² interacting placement levers                | N independent motifs, each fixed once   |
| Per-component wire-forcing, escalating forever | Bounded intent vocabulary → motifs      |
| Reactive repair can't reach unrepresented patterns | Patterns ARE the representation     |

## Honest caveats — what is NOT yet proven

- **Connectivity gate now exists and the decoupling motif passes it — but it was
  the biggest gap and the placer must carry it forward.** The experiment originally
  measured geometric legibility only; ERC then revealed every motif wire was off-grid
  and severed, plus a pin-swap VCC↔GND short. FIXED for the decoupling motif
  (grid-native + query-actual-pins + electrical gate `harness.electrical`, validated
  with a negative control). The standing requirement: the perimeter placer MUST be
  grid-native (snap parts + anchors before routing; never slot by Euclidean
  distance), and EVERY motif must pass ERC + netlist-equivalence co-equal with the
  geometric diag. Geometry alone is insufficient — a pin-swap short is geometry-
  invisible.
- **The constructive pipeline — demonstrated END-TO-END on a real IC (2026-06-18).**
  Three layers, all grid-native and gated on geometry AND ERC+netlist:
  (1) MOTIFS clean-by-construction (decap / pull-up / status-indicator / gnd; named
  rails as LABELS, real rails as power symbols);
  (2) per-side SLOT ALLOCATION (placer.py) spreading crowded appendages, one-rail-
  symbol-per-shared-pin;
  (3) a 2D FLOORPLAN (floorplan.py) sending appendage GROUPS to different regions —
  power decaps stay AT their pins (decoupling intent), signal groups relocate to open
  space and connect by label.
  RESULT: the full bq charger subsystem (5 decaps + 2 I2C pull-ups + STAT indicator +
  GND) is electrically WHOLE (ERC ok, netlist==spec) AND geometrically 0-LETHAL with
  the decoupling intent intact. Remaining is presentation polish (subsystem-box
  scoping for relocated groups, label-over-pin-text), not correctness.
  KEY TASTE RULES (learned the hard way from user feedback): a decap belongs AT its
  pin, never a shared ground bus; a rail is only for one power net with multiple
  decaps; conventional VERTICAL parts over-cram dense pin-pitch sides (radial is
  compact); ERC+netlist must gate co-equally with geometry (a pin-swap short is
  geometry-invisible). Adversarial-tight synthetic cases (four_sided: 16 pins + 6
  appendages / 15mm) remain hard — the gold spreads to corners; bounded follow-on.
- **Two iterations were spent guessing motif geometry** before extracting the
  gold's construction — a treadmill smell even here. Rule for the build:
  transcribe from hand refs / derive from pin frames; never tune constants
  against the detector.
- Cross-sheet SIGNAL floorplan (root sheet pins for non-power nets) is untested —
  the multi-sheet fixture was power-only.
- Minor: per-side power-glyph direction; off-grid endpoint snap on the
  multi-sheet path; glyph/label spacing polish (all soft/cosmetic, not blockers).

## Suggested next step (if pursued)

ORDER MATTERS — do not build the placer until the foundation is electrically sound:

1. **Foundation — DONE (2026-06-17).** `harness.electrical()` adds the ERC +
   netlist-equivalence gate; `decouple_grid` + `snap_parts_to_grid` are grid-native
   and pass it on a synthetic + real IC, with a passing negative control. H1 is now
   established electrically, not just geometrically.
2. **Then build the perimeter placer (stage 3)** and validate it drives FULL
   four_sided and bq to 0 matter-kinds vs gold AND ERC-clean AND netlist==spec,
   using hand-ref-transcribed motif templates. If that holds, the architecture is
   proven end-to-end and worth productizing behind the existing grouping +
   hierarchy + detector infrastructure.
3. If the placer does not converge, the fallback is the hybrid: keep force-directed
   placement but snap each recognized motif to its transcribed (grid-native)
   template post-placement.
