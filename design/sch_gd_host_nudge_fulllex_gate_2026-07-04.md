# sch_gd SR-79 host-nudge — full-lex gate fix (2026-07-04)

Closing out the floor sweep per `sch_gd_floor_sweep_next_session_2026-07-03.md` (recommendation
#1: validate → **eyeball** → merge). The eyeball step caught a real gate-blindness bug in the SR-79
host-nudge lever; this doc records the finding and the fix. Branch `greenfield-sch-motifs`.

## Finding: the host-nudge acceptance gate was blind to introduced LETHALs

`_nudge_pierced_hosts` (glue.py) accepted a host translation iff it (1) strictly dropped the
`wire_through_own_power_body` pierce count, (2) did not raise `legibility_floor.tier_lex`, and
(3) preserved the netlist. But `tier_lex` is computed **only over `LEGIBILITY_KINDS`**, which does
NOT include `wire_over_power_glyph` or `wire_through_body` — both **LETHAL** in the shipped boundary
scorer. So a nudge that slid a host off its own-body pierce but re-stretched the wire *across a GND
glyph* (reads as a short) was accepted: pierce dropped, legibility tier "improved", netlist intact —
while the full-diagnose lex gained a lethal the gate never saw.

Rendered before/after (`renders/schematic/2026-07-03/issue79_host_nudge_eyeball/`), full-diagnose lex
`(lethal,hard,soft,cosmetic)`:

| fixture | default | host_nudge (BUGGY gate) | verdict |
|---|---|---|---|
| adp5052  | (0,7,8,33) | (1,5,7,33) | +1 lethal `wire_over_power_glyph` |
| lt3045   | (0,2,3,16) | (0,1,3,16) | genuine win |
| tps61088 | (0,4,3,14) | (2,3,3,12) | +2 lethal (`wire_over_power_glyph` + `wire_through_body`) |

2 of 3 enrolled fixtures were **net-negative** under the shipped scorer. The recorded floor of 55
credited pierce drops on adp5052 (4→2) and tps61088 (3→2) whose emits had actually gained lethals —
the floor was partly fictitious. (No SHIPPED output was ever affected: `host_nudge` is default-OFF
and out of `selection._DEFAULT`/`_AUTO`, so product emits and the 17 committed goldens never run it —
verified 17/17 byte-identical.)

## Fix: gate on the FULL boundary lex, not just the legibility tier

`_emit_score` already computed the full diag but discarded it. Now it returns the full lex tuple, and
the acceptance test adds `full > running_full → reject`. `_emit_score` returns `(tier, pierce, full,
diag)`; `running_full` tracks the accepted full lex. Net effect under the corrected gate (reverified
by cold emit):

| fixture | corrected host_nudge | outcome |
|---|---|---|
| adp5052  | (0,6,7,33) pierce 4→3 | smaller GENUINE win (no lethal) |
| lt3045   | (0,1,3,16) pierce 2→1 | unchanged genuine win |
| tps61088 | (0,4,3,14) = default  | nudge REJECTED → no-op |

## Re-baseline + honest floor

`legibility_floor_baseline.json`: adp5052 total 5→6 (pierce 2→3); tps61088 combo `{host_nudge}`→`{}`,
total 3→4; lt3045 unchanged. **Corpus legibility floor 55 → 57** (the 2-point gap was the fiction).
The lever remains a real drain (adp5052 −1, lt3045 −1 vs their defaults) and is now trustworthy.
Floor test spot-checked GREEN on lt3045 + tps61088 (4 passed); adp5052 verified by direct reverify.

## Lesson (carry forward)
A geometry-move lever's narrow-subset score gate (legibility tier over `LEGIBILITY_KINDS`) is NOT a
proxy for the full boundary scorer. Gate any accept/reject on the FULL `diagnose()` lex, or a
HARD→LETHAL trade slips through invisibly. Reinforces `dont_trust_lex_tuple_alone` and the CLAUDE.md
eyeball mandate — the render caught what three score gates (pierce, tier, netlist) all passed.
