# sch_gd Task 3 — R6 / R10 / R13 gold-validated, MEASURED-DEFER (2026-06-01)

Task 3 of the kickoff (`design/sch_gd_next_session_kickoff_2026-06-01.md`): the
remaining placement-bound VLM defect classes. The kickoff mandates **gold-validate
before coding** (prior R9/R11 attempts were killed by measurement). Did so on current
HEAD (post-Task-1 selector). **Verdict: defer — no safe deterministic, non-placement
win remains.** No code shipped (the project's measured-then-defer pattern).

## R6 — net-labels/wires clear of pin-text & bodies — REAL gap, but PLACEMENT-bound

Fresh corpus measurement, `score_schematic(detect_net_merge=True)`, R6 kinds =
`{label_over_pin_text, wire_over_pin_text, annotation_over_foreign_body,
label_inside_body}`, ours (serialized `run_on_spec`) vs gold (`hand_wired.kicad_sch`):

| fixture | ours | gold | |
|---|---|---|---|
| bq25622_charger | 11 | 10 | gap +1 |
| crystal_load_caps | 12 | 6 | **gap +6** |
| crystal_rotated | 6 | 6 | parity |
| dual_ldo_power_tree | 6 | 6 | parity |
| four_sided_chip | **7** | 10 | **ours BEATS gold** (Task-1 selector side-benefit: align+decap fans the decaps out, fewer pin-text grazes) |
| mcu_quad_decoupling | 10 | 11 | ours better |
| opamp_inverter | 8 | 5 | **gap +3** |
| signal_bus_crossing | 12 | 6 | **gap +6** |
| **TOTAL** | **72** | **60** | gold cleaner by 12 |

So R6 IS a gold-validated gap (unlike R9/R11) — gold packs labels off the pin-text the
crowded fixtures graze. BUT it is **placement-bound**, not a label/serializer-layer win:
- The label-layer levers are EXHAUSTED (`design/sch_gd_layout_rules_2026-05-31.md`
  §R6): net-label rotation (R3, shipped) and side-flip are no-ops on these grazes; a
  slide cascades into routing/scoring.
- EXP-G (pin-text-aware escape routing) already harvested every graze-reduction that
  did NOT require a HARD body-cut or a wire-wire crossing gold refuses — it dropped
  crystal_rotated only; the rest are routable only by introducing a worse defect.
- The grazes remain because the parts are PLACED such that no graze-free orthogonal
  channel exists. Closing them = a legibility-aware placement change.

## R10 — support parts near the pin they serve — AT PARITY (refuted)

Carried from the session-4 placement measurement (`sch_gd_layout_rules` §R9–R13 +
[[project_hand_wired_findings]]): corpus wire length ≈ **1.02× gold**, no sprawl. Ours is
already as tight as gold on near-pin placement → nothing to chase. "Do NOT spend effort
on R9/R10/R11 alignment passes" (the doc's own conclusion). Not re-run; the verdict is
robust (a near-pin pass would, at best, match gold).

## R13 — anti-crowding (breathe; don't pack on the chip/title) — SCORER-BLIND

The boundary score has no crowding kind, and the raw-density hypothesis was REFUTED
(`design/sch_gd_pintext_crowd_metric_2026-05-30.md` — gold packs TIGHTER than ours by
density; the real signal was pin-text crowding, which is the R6 kinds above). A real
R13 check needs a min-inter-part-gap-along-the-crowded-axis metric validated against the
VLM, not a scalar threshold — i.e. a new metric + a placement-spread lever. Out of scope
for a bounded deterministic task.

## Conclusion

All three remaining classes resolve to **legibility-aware PLACEMENT** — the
cluster-autoplacer frontier ([[project_cluster_autoplacer]] /
[[project_hand_wired_findings]]), which is cascade-prone (the optimizer coupling was
reverted twice — `project_within_cluster_hpwl_corpus`). There is no cheap, safe,
deterministic label/serializer/routing win left; the clean wins (R1, R3, R4/R5, R12, the
Task-1 lever selector) are harvested. Deferred, consistent with the kickoff's "lower
expected value" rating and the project's measured-then-defer discipline.

**If revisited:** the highest-value next move is a legibility-aware placement pass that
optimises the HONEST pin-text-crowding cost (the R6 kinds) directly — built on the
in-memory honest pool + the lever-selector harness — gated per-fixture on serial
lethal/HARD and validated by the VLM-vs-gold audit. That is a placement-algorithm
project, not a bounded rule.
