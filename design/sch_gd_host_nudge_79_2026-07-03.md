# sch_gd SR-79 host-part nudge — feasibility CONFIRMED (2026-07-03)

Research-grade track for `wire_through_own_power_body` (the 42-pierce mass, 24 non-golden
reachable). Corpus floor 59. Two prior LOCAL levers failed (glyph rotation `82a6abcc`; final-frame
wire-bump `33934691`) — both defeated by CONGESTION. New hypothesis: nudge the HOST PART (whose
power glyph is pierced) to open clearance, rather than move the glyph/wire.

## Scoping (5-agent workflow) + decisive spike — GO for the clean subset

**Mechanism (verified `legibility_refine.py:306-364` `_translate_cap`):** a rigid host translation
moves the host + all pin-coincident geometry (wires' near end, labels, power `at`/`sym_at`/`stub`,
no-connects); a wire's FAR end stays → connectivity preserved, the wire re-stretches.
- **OWN-STUB pierces (~4: tps546c25 P0/P1, tps7h4012 P0/P1) are translation-INVARIANT** — the glyph
  and its own stub move together, pierce preserved. Dead to this lever.
- **FOREIGN-wire pierces are addressable** — the routed wire stays fixed while host+glyph slide off.

**Two walls cap the yield:** (A) `wire_through_own_power_body` is only HARD while
`inter_net_wire_crossing`/`wire_over_pin_stub` are LETHAL (`legibility_floor.py:39-41`); a host move
that re-stretches a wire into a new crossing raises LETHAL → the tier-lex gate reverts. The fixtures
with the most addressable pierces (tps546c25, tps7h4012, tps546c23) already carry pre-existing lethals
→ revert. (B) congestion — many hosts are boxed. So the yield lives in the **pierce-only-tier
fixtures** (lt3045, lm2662, max38641, tlv70033) + adp5052's small-passive pierces. **Expected 2–7.**

**DECISIVE SPIKE (adp5052, host C15 — foreign-wire pierce, no pre-existing lethal): PASSED, strong.**
Baseline tier (0,7,0) pierce 4. Nudging C15 (via a `_translate_cap`-equivalent), re-emitting the
FINAL frame (`serialize_to_file`), and re-`diagnose()`ing:

| C15 nudge | tier | pierce | |
|---|---|---|---|
| +X 2.54 | (0,6,0) | 3 | pierce−1, tier flat |
| −X 2.54 | (0,6,0) | 3 | pierce−1, tier flat |
| −X 5.08 | (0,6,0) | 3 | pierce−1, tier flat |
| **+Y 2.54** | **(0,5,0)** | **2** | **pierce−2, tier IMPROVED (hard 7→5)** |
| −Y 2.54 | (0,7,0) | 4 | no drop |

Moving one small cap clears up to 2 pierces with the tier tuple improving and no new lethal. The
mechanism is confirmed on the corpus's cleanest candidate → build the minimal lever.

## Minimal lever (building)

New opt-in `_run_once` pass `_nudge_pierced_hosts` (NOT serialize-stage — reuses the run-once
`_translate_cap` machinery). Per pierced glyph: find the host part (the part whose pin the pierced
`PowerSym.at` sits on); restrict to SMALL-PASSIVE hosts with a FOREIGN-wire pierce; try lateral
nudges `{±1.27, ±2.54, ±3.81, ±5.08}`; **score the FINAL frame per candidate** (`copy.deepcopy` the
geometry + `serialize_to_file` config + `diagnose` — NOT the intermediate `_score`, per the frame
lesson); accept the first that (1) strictly drops `wire_through_own_power_body`, (2) does not raise
`legibility_floor.tier_lex`, (3) preserves the netlist (in-process partition diff). Combo-gated
default-OFF: `host_nudge` flag in `_run_once`, kept OUT of `selection.py` `_DEFAULT`/`_AUTO`
candidate tuples, enrolled only in non-golden fixtures' baseline combo → the 18 golden pierces stay
byte-locked, the 17 committed goldens byte-identical for free.

DEFER: own-stub pierces (translation-invariant); lethal-carrying fixtures (tps546c25/tps7h4012/
tps546c23 — revert-prone); multi-rail IC hosts (whole-sheet blast radius).
