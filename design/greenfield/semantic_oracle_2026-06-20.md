# Semantic / convention oracle — closing the proxy-trust gap (2026-06-20)

## The problem the user named

Repeated pattern: a build scores geometric-clean (the lex tuple) + netlist-ok, I report
it good, and the user's eyeball finds real defects the scorer is BLIND to. Concretely on
the solar clusters:

- **decap on a feedback/control pin** — C14 on `FB` (u2), C23 on `EN` (u4), C12 on `EN`
  (u5). Electrically valid, geometrically non-colliding → invisible to the oracle. But a
  bypass cap does not belong on a sense/control node; the convention draws decaps on
  power pins and leaves FB clean.
- **doubled wire** — two same-net collinear segments. The geometric scorer demotes
  same-net overlap to COSMETIC (it's not an electrical short), so it's not flagged,
  though it reads as a defect.
- **doesn't follow the standard motif** — a topologically-correct, non-colliding layout
  drawn unconventionally scores clean; the oracle has no notion of conformance.

Root cause: the oracle is GEOMETRIC (collisions) + ELECTRICAL (netlist/ERC). All of the
above are SEMANTIC / CONVENTION defects — a class the oracle cannot see.

## The mechanism (the project's own ratchet, applied to semantics)

The established pattern here is: human eyeballs → catches a class the scorer misses → that
class is ENCODED as a detector → the detector becomes a ratcheted FLOOR. Only ever applied
to geometric defects before. This extends it to convention:

- **`oracle.py`** — Layer-1 universal-convention rules over the recogniser PLAN + emitted
  geometry. Derivable from circuit-design knowledge, confirmed by the solar hand schematic,
  NOT corpus-limited:
  - `decap_on_sense_pin` — a decap whose anchor pin name is feedback/control (FB/EN/COMP/
    FREQ/RT/SS/ILIM/RSEL/SYNC/PG/STAT/FAULT/CC…). HIGH-PRECISION deny-set: ambiguous pins
    (AUX, VREF-which-IS-often-bypassed, bias rails) are deliberately LEFT OUT — resolving
    those needs the reference, not a guess. 0 false positives on all 7 synthetic fixtures.
  - `doubled_wire` — same-net collinear wire overlap ≥1 mm (deduped per span).
- **runner wiring** — `build_auto` + the solar validator print a `SEMANTIC (convention
  oracle)` verdict on EVERY build, so a convention defect can no longer hide behind a clean
  geometric lex.
- **`oracle_floor.py`** — the ratchet: synthetics must be 0 on `decap_on_sense_pin`;
  clusters carry a DEBT ledger that may only shrink (a NEW violation fails). A convention
  defect can never silently ship twice.

Result — these EXACT defects now light up RED while the geometric lex still says "clean":
u2 lex (1,4,5,8) → SEMANTIC 3; u4 lex (0,5,8,10) → SEMANTIC 2; u5 lex (0,17) → SEMANTIC 1.

## Do we need a better corpus for more rules?

**Not for the Layer-1 universal rules** (decap-on-sense, doubled-wire, and the next batch:
input-cap-near-VIN, output-cap-near-VOUT, one-bulk-per-rail). These are conventions, not
statistics — one good reference confirms them, and they're already 0-false-positive on the
7 synthetics. The corpus is NOT the blocker for the high-value rules.

**Yes for two things:**
1. **Layer-2 reference-conformance** — scoring generated-vs-hand-schematic (does the motif
   match the conventional drawing for THIS part). That is corpus-bounded: we can only
   conformance-check parts that have a hand ref. Today that's solar_charger's U2/U3/U4/U5
   (`charger_and_usb_pd.kicad_sch`) + the 8 synthetic hand_wired fixtures. More reference
   designs → more parts covered.
2. **Ambiguous-rule calibration** — "does AUX / VREF / a bias pin get a decap?" can't be
   answered by a name deny-list; the hand schematic settles it. Each reference resolves a
   batch of these.

So: build rules NOW from convention (no corpus needed), and GROW the corpus on-demand for
reference-conformance + ambiguous calibration. The harness is built so adding a rule or a
reference is the ratchet — cheap to extend, each addition permanent.

## Layer-2 (DONE, v1) — reference-grounded pin role via the symbol's pin TYPE

The accessible "reference" for pin role is the IC SYMBOL itself — its declared pin
electrical TYPE (`pin_type`: power_in/power_out vs input/output/open_collector…). Probe
finding (2026-06-20): pin_type is INCONSISTENTLY populated, so neither it nor the name
alone is robust —
  * u5 `AUX`=power_in → resolves the ambiguity ("does AUX get a decap" → YES, it's a
    declared power pin), and `EN`=input → the real defect;
  * u2 `FB`=**unspecified** (lazy symbol) → pin_type alone MISSES it;
  * u4 `IN`/`OUT`=input/output (power pins MIS-typed) → pin_type alone FALSE-FLAGS them.
So `pin_role(name, ptype)` COMBINES them: ground → power-if-power_in/out → sense-if-name
→ (for input/output types) power-if-name-is-power else sense → else power. Result: AUX
resolved (no longer flagged), FB kept (name), EN kept (name+type), IN/OUT safe; 0 FP on
synthetics; floor still green. This auto-calibrates the ambiguous pins the name-only
deny-list couldn't — using the symbol as the reference, no corpus needed.

## NEXT
- Layer-3 (the harder, corpus-bounded conformance): parse `charger_and_usb_pd.kicad_sch`
  DRAWING for per-cap ground truth (which pin the hand schematic anchors each cap to →
  "anchor decaps where the reference does"). Only needed where the symbol pin_type is
  insufficient.
- More Layer-1 rules from the next review (input/output cap proximity, rail-bulk count).
- THEN fix the motifs (the FB/EN decap + doubled wire) and watch the debt ledger shrink —
  verifiable, not "looks clean to me".
