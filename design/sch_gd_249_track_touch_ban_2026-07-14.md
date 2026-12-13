# SR-249 — different-net track sharing: netlister ground truth + emit-time ban

Session 2026-07-14, branch `feat/sch-gd-heldout-corpus`, worktree
`agent-a55fa591f7e7e80a1`. Follows the S10 kickoff
(`design/sch_gd_188_next_session_kickoff_2026-07-14.md` §2).

## 1. Netlister ground truth (kicad-cli 10.0.0, measured)

Probe: minimal two-wire sheets, each wire labeled with a distinct net, one
wire attached to a real pin pair (`scratchpad/kicad_merge_groundtruth.py` +
mutations of an emitted toy in `scratchpad/_ab_249/mut_*.kicad_sch`).

| touch geometry | kicad-cli nets |
|---|---|
| collinear span overlap, partial (each has an endpoint outside the other) | **separate** |
| collinear, one wire FULLY INSIDE the other's span | **FUSED** |
| exact shared endpoint (end-to-end on one track) | **FUSED** |
| perpendicular T, endpoint on interior, no junction | separate |
| perpendicular T + junction dot at the touch | **FUSED** |
| proper X-crossing, no junction | separate |

Consequences:

- The `inter_net_wire_overlap` LETHAL (span > 1e-3) is neither necessary nor
  sufficient for a real merge: partial overlap doesn't fuse; end-to-end
  shared-vertex (span = 0) fuses and the detector can't see it.
- interf_u's shipped 173→171 merge (SR-249) is the SHARED-VERTEX class: two
  nets' elbow runs stacked end-to-end on the x=201.93 track (w80/w88), plus
  junction-bonded corners — forensics in the session log, artifact
  `tests/datasets/held_out/interf_u/render/spec.kicad_sch` (w4/w81 partial
  overlap there does NOT merge; the vertices do).

## 2. What shipped

### S1 — emit-time ban + track nudge (`layer1_geometry/routing.py`, `glue.py`)

- `_seg_touches(p,q,fa,fb)`: point-contact predicate = collinear overlap OR
  shared vertex OR vertex-on-interior (either direction). X-crossings are NOT
  touches (SOFT, resolver-handled). Deliberately a SUPERSET of the fusing
  classes: partial overlap and junction-less T don't fuse today but read as
  bonded (LETHAL class) and are one hygiene-split/junction away from fusing.
- `segments_touch_foreign(points, foreign_segs, net=)`: polyline vs
  net-tagged segment ledger.
- Signal-hop loop (`glue._run_once` step 7): a live `hop_track_segs` ledger
  (template wires + accepted hops). A hop whose SNAPPED route touches a
  different-net segment is rerouted via `route_off_foreign_tracks` — the
  standard candidates plus channel candidates nudged ±k·2.54 mm (k ≤ 8) off
  the midline, bend-min preference, touch-free on the snapped polyline. No
  free track ⇒ the whole net label-falls-back (a label can't short).
  Boards with no touch anywhere are byte-identical by construction.
- `resolve_inter_net_crossings._try_reroute_hop`: candidate flips that would
  land on a foreign track are skipped (the scored path already rejects them
  via lex when the detector sees them; the geometry-only path did not).

### S2 — pin-colored net_merge (`sch/boundary_score.py`)

- `_detect_lethal_net_merge(pool, conn, pin_nets=None)`: opt-in third
  coloring source — a wire endpoint AT a pin tip colors the component with
  that pin's SPEC net. Catches label-less WIRE-rendered nets bonded on a
  shared vertex (the real merge class), which label/glyph coloring cannot.
- Threaded as `detect_net_merge_pins` through `score_pool` /
  `score_schematic`, default OFF ⇒ every existing lex byte-identical. The
  S6-a0 `_cached_merges` memo path never carries pin coloring (flag forces a
  fresh detect).
- Opted in: the two wire-hygiene gate scorers in glue (`_lex_of`,
  `_lex_rake_of`) — hygiene reroutes were landing elbow corners exactly on
  foreign wire vertices (tps56a37 PG/SS: geometry clean out of the hop
  passes, fused by a hygiene reroute the old gate could not see) — and the
  report-only `diagnose()` eyeball surface (merge sites now pinpointed with
  locations for the render overlay).

## 3. Verification state (this session)

- `tests/test_sch_gd_track_touch.py` (NEW): predicate truth table matching
  §1, nudge unit tests, resolver-guard test, toy e2e (two Conn_01x08 + 6
  parallel nets — reproduces the shared-track pick; ban-off negative control
  still triggers), kicad-cli netlist partition check on the toy.
- `tests/test_net_merge_detector.py`: +3 pin-coloring tests.
- `test_netlist_equivalence.py`: GREEN with the known-red deselects
  (72 passed; the 6 kicadcli deselects — lt3045, ltm4644, tps546c23,
  tps546c25, tps59124, tps65263 — are PRE-EXISTING base reds, verified by
  stash A/B on tps546c23).
- Golden harness: 21/39 fixtures drift → re-record pending (S3), justified
  per-fixture by the touch census (`scratchpad/touch_census_{old,new}.json`).
- Touch census (final geometry, all 38 tuning fixtures,
  `scratchpad/touch_census_{old,new}.json`): totals 40 → 28;
  tps546c25 12→2, tps59124 4→0. Residual 7 fixtures
  (bus_with_third_consumer 6, crystal_rotated 2, lm2662 6,
  signal_bus_crossing 8, tlv70033 2, tps546c25 2, lt3045 2) come from
  NON-hop emitters (power stubs / label stubs / repair wires / the
  wire-hygiene uncross pass), out of S1 scope; none of the non-deselected
  ones merges at kicad-cli today. lt3045 is the one 0→2 REGRESSION: the
  hygiene uncross pass trades an ILIM vertex-on-PG-interior touch
  (perpendicular, junction-less — the measured NON-fusing class) for
  HARD 1→0 / SOFT −8; the fusing subset of such reroutes is refused by the
  pin-colored gate, so the trade is electrically safe and lex-justified.
  Extending the touch ban to the wire_cleanup accept gates is the
  follow-up. Many 0→0 fixtures still drift bytes — the ban perturbs
  transient mid-pipeline geometry and the hygiene gates' lex now carries
  pin-colored merges, flipping some accepts; quality is re-locked by the
  floor ratchets + goldens below, not by byte identity.

## 3b. SR-271 follow-up (same session): the repair-pass producer

kit's residual crystal⊕VDDPLL merge root-caused to
`_repair_floating_pins`: its "clean" preference tested only
cross/collinear-overlap (blind to the fusing shared-vertex classes), compared
net STRINGS (template wires like `XTAL:U1` read foreign to their own net),
and its "connectivity wins" fallback force-wired dirty routes; the
serializer's junction pass then bonds the coincidence. Repro: kit's 7-part
oscillator subcircuit as a mini-spec (`scratchpad/kit_osc_mini_spec.json`,
regenerable from the kit spec) fuses `+3.3V ⊕ /CLKIN\EXTAL` at kicad-cli in
seconds.

Fix: repair candidates now route via `route_off_foreign_tracks` (candidate
enumeration + grid-pitch nudges), foreignness resolved through
`WireNetResolver` (anchor component exempt, endpoints preserved through
snapping), and a NET-LABEL fallback replaces force-wiring (a label can't
short). Mini-repro netlist_ok flips True with the nets still wire-joined.
3 producer-level unit tests added.

Residual touch classification (post-fix census unchanged at 28 — none of the
tuning-corpus touches were repair-produced): crystal_rotated 2 = template-name
FALSE POSITIVES (resolver-same net); bus_with_third_consumer 6 +
signal_bus_crossing 6-of-8 = GND↔VCC power-stub column stacking (the
lane_pairing S1/S3 class, non-merging, netlist green); lm2662 6 = charge-pump
cap columns (non-merging); lt3045 2 = the documented hygiene-uncross trade;
tlv70033 2 + tps546c25 2 + signal_bus_crossing 2 = label/stub classes on
mostly known-red fixtures. All merging classes now have a guarded producer.

### SR-271 round 2 (`7a64d087`): the PRIMAL producer was the bypass_rail template

`detect_bypass_banks` classified kit's crystal LOAD cap C107 as a bypass cap
("supply net" `/CLKIN\EXTAL`) — chip pin ↔ cap ↔ GND is topologically a
bypass bank — and the motif drew the signal net into a shared supply row.
`_osc_caps` didn't protect it because `detect_oscillator_motifs` returns
EMPTY on kit's crystal (bias resistor R125 across it defeats the motif
match — GOTCHA worth remembering). Fix: structural guard in the bank
detector (a net with a Device:Crystal/Resonator/Oscillator member is never
a bank; genuine banks on the same IC preserved — unit-tested). Also fixed
the repair label-fallback's one-sided naming (a label bonds by name only if
the other side carries it too; pure-wire anchors auto-name → kit U301.128
shipped as a singleton). Mini-spec now netlists EXACT.

### Round 3 (`3c3f5a1a`): the terminal emit gate — CLOSED THE LOOP

`layer1_geometry/net_fuse.py` models the EMITTED file's connectivity under
the measured fuse semantics (§1) with the serializer's junction rule
mirrored (parity-tested); `glue._apply_terminal_fuse_gate` (default ON,
selection-neutral, no-op-by-construction on fuse-free boards) converts the
fewest-pin signal net of any fused group to per-pin labels and re-checks.
**kit netlist_ok TRUE — all 6 held-out boards netlist-exact**; kit diag
lethal 27→21 (net_merge, inter_net_wire_overlap, wire_through_foreign_pin
all 0). Suites 259 green, goldens byte-identical, train fast GREEN 478.
SR-271 CLOSED. Power-only fused groups (never observed on corpus or
held-out) surface as a diag anomaly — the power-side conversion lever is
the remaining theoretical gap.

### kit verdict after rounds 1–2 (historical): STILL red — terminal gate was the next slice

kit (160 parts) re-forms the crystal-cluster weave at the same coordinates
via further paths (repair-after-prior-fusion poisoning its own anchor
exemption / hygiene gates whose before-frame already carries the merge),
plus a NEW glyph/label-mediated `/XTAL⊕GND` fuse and a `{R114.1,U102.64}`
split. Per-producer guards are whack-a-mole at this congestion. Next slice:
a **terminal emit gate** — run the pin-colored net_merge detector on the
FINAL geometry; any merge → convert one participating net to labels (the
existing give-up-to-label mechanism) and re-check, so a fused artifact can
never ship by construction. This mirrors how ERC-completeness is guaranteed
(the repair pass) rather than per-producer discipline.

## 4. Open / next

- S3 regression lock: golden re-record + full floor set (incl. vendor ICs,
  SR-245 lesson) + gate train fast + held-out `interf_u`/`kit` netlist_ok
  flip (report in SR-249, then close).
- Residual non-hop touch producers (power stubs, label slide stubs,
  `_repair_floating_pins`) — same ban/predicate is reusable; the pin-colored
  merge detector in the hygiene gates already refuses the fusing subset that
  passes through those gates.
- Containment-fusion is invisible to the endpoint union-find in
  `_build_wire_connectivity`; the S1 ban prevents emitting it from hops, and
  `inter_net_wire_overlap` (lethal) flags it in diagnose. Folding a
  containment union into connectivity would touch the S6 memo soundness
  surface — deferred deliberately.
