# SR-126 — enrolling the pierce-CLEAR actor at the ship frame

2026-08-01. Closes the last open arm of SR-126 (*"Scorer gap: lex_vector misses a
`wire_through_own_power_body` HARD that `corpus_render.diagnose` catches"*) and
clears SR-305's remaining `lmr33630` regression as a side effect.

## Why this is an enrollment and not a fix

Both prerequisites SR-126 recorded are already on `main`:

| item | what it needed | shipped as |
|---|---|---|
| 2 | a serialized-gated wire reroute for the residual pierces | PR SR-519 — `pierce_clear` split from the SR-192 S0 `label_outward_justify` lever |
| 3 | make the relocate gate annotation-faithful | `c156daea` — the gate scores the FROZEN subsystem boxes (`subsys_boxes_override`) instead of recomputing them from the trial geometry |

Item 3 is the one that mattered. The 2026-07-26 corpus A/B on PR SR-519 measured
**10 wins / 4 byte-identical declines / 1 regression**, and the single regression
was `diff_pair_mirror` trading its pierce HARD for a `label_over_annotation`
HARD:

```
diff_pair_mirror  (0,1,1,5) -> (0,1,1,7)
```

The mechanism was frame divergence — the gate's pool recomputed subsystem boxes
from the trial geometry, so a trial glyph that grew the modelled box saw the
title reflow out of its way *in the model only* while the emitted title stayed
put. `c156daea` freezes the boxes. Re-measured today, the same fixture is:

```
diff_pair_mirror  (0,1,1,5) -> (0,0,1,7)    pierce cleared, NO traded HARD
```

So nothing is left to fix. What remained was the decision the issue calls
"guard enrollment": turn it on for the artifact users receive.

## Why default-ON is safe by construction

`serialize._relocate_pierced_glyphs` is gated, not heuristic. Per candidate move
it scores the emit-frame pool twice (`serialize.py:1010`) and keeps the move only
when **both** hold:

* the **safety lex** — the production detector set with `detect_glyph_pierce`
  OFF, so a relocation can never trade the pierce for an overlay-short,
  annotation-stack, body-cross or rake — does not regress; and
* the **pierce count strictly drops**.

Net-dependent lethals (`inter_net_wire_crossing` / `_overlap` / `net_merge`) are
unreliable in that pool (its synthetic wires carry no connectivity), so they are
guarded *geometrically* in the candidate pre-filter instead. When nothing clears
the bar the glyph is left put, and the pass early-returns on any pierce-free
frame — which is what bounds the blast radius to pierce-carrying fixtures.

## Where the flip lives, and why not one line lower

Enrolled at the **three final-emit call sites**, explicitly:

1. `sch_writer.build_sch` — the public artifact (`build_project` / `build_sch`).
2. `golden.SERIALIZE_KW` — the corpus goldens, so a golden is the sheet a user
   actually receives.
3. `legibility_floor.legibility_measure` — the floor gate, for the same reason.

`Geometry.pierce_clear` **stays `False`**. That is deliberate and it is the whole
design decision in this change. Flipping the dataclass default (or
`serialize_to_file`'s kwarg) would also reach `scoring._serialized_lex`, which
the selector runs *per candidate* — the cheap legacy frame the SR-628 split
defines. That would move combo picks corpus-wide and churn every combo golden
and registry lock, and selection drift is not measured here. It is a separate
change with a separate measurement; `test_internal_scoring_frame_keeps_the_flag_off`
is the tripwire that makes someone do that measurement rather than discover it.

This mirrors `horizontal_fields` and `hide_placeholder_pin_numbers` exactly —
both documented at `sch_writer.py:2192` as final-emit-only for the same reason.

## Measurement

Controlled interleaved same-process A/B at each fixture's **recorded combo** (the
shipped frame), both arms through `golden.SERIALIZE_KW`, scored with
`corpus_render.diagnose` — the eyeball-truth superset, not the production lex.
Harness `kicad_mcp/scratchpad/pierce_clear_corpus_ab_126.py`, results
`pierce_clear_ab_126.jsonl`.

The OFF arm is emitted first per fixture on purpose: `serialize` ORs the flag
onto the shared cached `RunResult`'s geometry and never clears it.

The 33-fixture legibility floor set is the standing gate for a default-ON flip
(`validate_levers_over_full_floor_set`), so it was measured in full; the rest of
the 99-fixture corpus was swept for collateral.

### Every fixture the flip moves — 10 of 99

| fixture | OFF | ON | pierce | verdict |
|---|---|---|---|---|
| `max38641` | (1, 1, 0, 10) | (0, 0, 0, 10) | 1 → 0 | **LETHAL cleared** |
| `lmr33630` | (0, 2, 1, 9) | (0, 0, 1, 9) | 2 → 0 | −2 HARD (SR-305's open item) |
| `tps61088` | (0, 1, 4, 16) | (0, 0, 3, 17) | 1 → 0 | −1 HARD, −1 SOFT |
| `tps59124` | (0, 1, 10, 46) | (0, 0, 10, 46) | 1 → 0 | −1 HARD |
| `ltm4644` | (0, 1, 17, 18) | (0, 0, 17, 18) | 1 → 0 | −1 HARD |
| `i2c_bidir_ports` | (1, 2, 0, 7) | (1, 1, 0, 7) | 1 → 0 | −1 HARD |
| `diff_pair_mirror` | (0, 1, 1, 5) | (0, 0, 1, 7) | 1 → 0 | −1 HARD (was THE regression) |
| `debug_header_cortex10` | (0, 1, 0, 4) | (0, 0, 0, 4) | 1 → 0 | −1 HARD |
| `indicator_not_anchored` | (0, 1, 0, 5) | (0, 0, 0, 5) | 1 → 0 | −1 HARD |
| `usb_front_end_micro` | (0, 1, 1, 4) | (0, 0, 1, 4) | 1 → 0 | −1 HARD |

**No fixture regresses at any tier.** Every other fixture measured is
byte-identical — the actor's pierce-free early-return, which is what bounds the
blast radius to exactly the pierce-carrying fixtures.

### ⚠ `ltm4644` is in this table because the sweep alone would have missed it

The corpus A/B was sharded, and `ltm4644` — pathologically slow (a 72-pin fused
net, SR-658/SR-717) — was the ONE fixture whose row never landed. With 98 of 99 rows
in hand and 9 movers among them, the tempting inference is *"byte-identical emit
⇒ golden unchanged, so exactly 9 goldens need re-recording."* That inference is
logically valid and its premise was false: the missing row was a mover.

It was caught only by running the real gate — `check_emit_golden` read-only over
all 99 — which failed on `ltm4644` and forced the question. **This is the third
time this repo has had a "N-1 of N byte-identical" sweep miss `ltm4644`'s own
emit golden** (SR-775, SR-776 are the first two). Its slowness is exactly why it is
the fixture most likely to be the missing row, so a sweep that drops rows drops
*this* row.

Rule for the next enrollment: re-record from the **gate's** verdict, never from
the sweep's. A sweep's incomplete rows are where the misses live.

And before re-recording it, the drift was attributed rather than assumed — a
failing golden does NOT by itself say whose change broke it
(`scratchpad/ltm_decide.py`, one emit, no `diagnose`):

```
OFF == golden : True     <- the committed golden reproduces MAIN's emit exactly
OFF == ON     : False    <- this flag moves the fixture
ON  == golden : False    <- so the golden needs re-recording for THIS flag
```

`OFF == golden` is the load-bearing line: the golden was **not** independently
stale, so this re-record blesses exactly one change and not somebody else's
drift alongside it. Had it come back False, the correct move would have been to
declare a second, unrelated red rather than quietly fold both into one regen —
the "do NOT bless the drift blind" rule `ci_deselect.py` states throughout.

The two fixtures that gain cosmetics (`diff_pair_mirror` +2, `tps61088` +1) pay
them for a HARD, which the actor's contract permits and the tier ordering
prices correctly.

`crystal_load_caps` and `dual_ic_star_ground` — two of the four residuals the
2026-07-14 audit named — remain byte-identical declines. They have no wire-clear
re-stub, so clearing them needs the piercing wire's *approach* to move, not the
glyph. That is unchanged by this enrollment and stays open on SR-126.

### Eyeball (CLAUDE.md step 3)

Rendered both arms of `lmr33630` and `diff_pair_mirror`
(`renders/schematic/2026-08-01/126_pierce_clear/`, harness
`scratchpad/pierce_clear_render_126.py`). In both, a GND glyph sitting directly
on a through-wire — which reads as the rail bonded to that net — is re-faced
clear of the run, and nothing else on the sheet moves. `lmr33630`'s glyph drops
below the IC body onto a short stub; `diff_pair_mirror`'s rotates to face left
at the `receiver` decap elbow.

## The floor is a SECOND frame, and it measures this differently

The 33-fixture floor bakes **its own combo per fixture**, which is not the
recorded `.combo.json` combo the emit goldens use (`lmr33630` floor `{}` vs
recorded `{connection_aware_orient, pin_anchor}`; `diff_pair_mirror` floor
`{align_decaps, coupled_mirror, decap_anchor}` vs recorded `{coupled_mirror}`),
and it serializes without `horizontal_fields`. So the golden-frame A/B above does
NOT transfer to it — `sch_gd_two_emit_frames`. It was measured separately, in its
own frame, by `scratchpad/floor_ab_126.py`.

**33/33 measured, 6 moved, none made worse at any tier.**

| fixture | baseline | OFF | ON |
|---|---|---|---|
| `diff_pair_mirror` | (0, 0, 0) | (0, 1, 0) | (0, 0, 0) |
| `i2c_bidir_ports` | (0, 1, 0) | (0, 1, 0) | (0, 0, 0) |
| `indicator_not_anchored` | (0, 1, 0) | (0, 1, 0) | (0, 0, 0) |
| `max38641` | (0, 1, 0) | (0, 1, 0) | (0, 0, 0) |
| `tps61088` | (0, 4, 0) | (0, 4, 0) | (0, 2, 0) |
| `lmr33630` | (0, 0, 1) | (1, 3, 0) | (1, 0, 0) |

### What was ratcheted, and what deliberately was not

`test_legibility_floor_ratchet` fails on any fixture measuring below baseline, so
the four the flag improves are ratcheted down (`scratchpad/ratchet_floor_126.py`,
rule: *moved by the flag* **and** *strictly below baseline*):

`i2c_bidir_ports`, `indicator_not_anchored`, `max38641` → `{}` (zero), and
`tps61088` `wire_through_own_power_body` 3 → 1.

`diff_pair_mirror` needs no ratchet — it returns to its committed baseline
exactly, which is the point.

Two fixtures measure below baseline **without** the flag moving them —
`crystal_load_caps` (0,1,0)→(0,0,0) and `tps546c25` (2,5,0)→(1,1,1). That is
**pre-existing slack from other work**, not this change; re-recording it here
would bless movement this change never measured. Left for the SR-305/SR-589
re-record, which is where that belongs.

`lmr33630` stays RED and unblessed — see below.

## Relationship to SR-305 — partial, and NOT a close

SR-305 has two open emitter items. This change closes one and half of the other.

**Item (c), `diff_pair_mirror` — CLOSED.** In the floor's own frame the flip
restores the fixture to its committed baseline exactly:

```
baseline (0,0,0)   OFF (0,1,0)   ON (0,0,0)
```

**Item (b), `lmr33630` — HALF.** SR-305 asks to *"clear the 2 residual `lmr33630`
pierces on the glyph-placement side"*. At the **ship** frame that is done:

```
lmr33630  (0, 2, 1, 9) -> (0, 0, 1, 9)     recorded/live combo
```

At the **floor** frame the pierces also clear, but a LETHAL survives:

```
baseline (0,0,1)   OFF (1,3,0)   ON (1,0,0)
```

That surviving lethal is an `inter_net_wire_crossing` — a routing defect, not a
glyph pierce, and outside this actor's action space by construction. Per SR-305's
own 2026-07-24 correction it is a **stale-combo artifact**: the floor emits at
the baked `{}` while the live selector picks `{connection_aware_orient,
pin_anchor}`, and the genuine shipped defect was the `+2 HARD` that clears here.

So `test_legibility_floor_no_regression[lmr33630]` stays red, correctly, and
SR-305 stays open on it. A regression is never blessed by a re-baseline.
