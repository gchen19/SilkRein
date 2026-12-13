# Gap-corpus seeds measured against the SHIPPED levers (2026-06-08)

Companion to `HAND_AUTHORING_GUIDE_2026-06-08.md` and `sch_gd_toy_corpus_gaps_2026-06-08.md`.
Those two were written *before* scopes A–E landed. A–E **shipped** on
`sch-gd-taste-correctness` (off `sch-gd-decrowd`; scorecard 123 + full scaffold 222 green),
so the eight gap seeds can now be **measured against real levers** instead of hypothesized.

This doc records what the shipped selector actually does on each seed: whether each scope's
**trigger** fires (vs the guide's prediction), the auto-selected combo, and the output health.
Use it to decide, **before hand-wiring**, which golds to author-and-ratchet vs. which to
author-and-file-as-an-engine-gap vs. which need a construction fix first.

Method: each seed's `spec.json` run through `run_on_spec` / `_select_lever_combo` on the
shipped branch; trigger probes via `_coupled_pair_for_mirror` (E), `_has_indicator_motif`
(B), `_dropped_port_nets` (D). Renders in `renders/sch_gd_gap_corpus_20260608/` (on the
integration worktree). ⚠ These are the **crowded seeds, not golds** — a `lethal=2` is the
seed packing the parts on purpose, which the hand-author de-crowds away.

## Measured results

| Fixture | Guide predicts | Trigger fires? | Combo selected | Output health | Verdict |
|---|---|---|---|---|---|
| `bus_with_third_consumer` | E must NOT fire | E=**no** ✓ | decap_anchor+port_labels | 2 lethal (crowded) | ✅ decoy works |
| `indicator_not_anchored` | B must NOT fire | B=**no** ✓ | decap_anchor | 2 lethal (crowded) | ✅ decoy works |
| `same_net_doubled_wire` | A = cosmetic not lethal | — | connection_aware_orient | wob 0 / wtb 0 ✓ | ⚠ own-body exempt confirmed; artifact not in seed yet |
| `diff_pair_mirror` | E fires + mirrors | E=**yes**, mirror **NOT selected** | align_decaps+decap_anchor+port_labels | non-mirror = **3 lethal rakes** | 🔴 E geometry gap (see below) |
| `i2c_bidir_ports` | D bidir/output port shapes | D dropped SDA/SCL/INT | align_decaps+port_labels | **2 crossings + wob1 + wtb1** | 🔴 gap + construction flaw |
| `mosfet_gate_drive` | B fans gate-drive | B=**no** | decap_anchor | motif unfanned | 🔴 B generalization gap |
| `regulator_with_fb_and_indicator` | B×C de-crowd 4 groups | B=**yes**, stat_fanout not selected | align_decaps+port_labels | **wob 2 + wtb 2, cosmetic 11** | 🔴 composition gap |
| `dual_ic_star_ground` | central star-GND glyph | all no | align_decaps+decap_anchor | clean (0,0,6,0) | 🔴 star-ground deferred |

## The three decoys work — the corpus's highest-value result

E correctly **withholds** on `bus_with_third_consumer` (the J1 tap makes each Di net
3-member → E1's "no third consumer" rejects), and B correctly withholds on
`indicator_not_anchored` (R1/D1 touch no IC pin → `_has_indicator_motif` = None). These are
the specificity guarantees no prior fixture could prove. **Author + ratchet these now.**

## `diff_pair_mirror` — root cause (the deepest finding)

E's *trigger fires* — it IS the same side-by-side topology as signal_bus, **not** a different
mirror axis as the guide §4 claims (a horizontal-axis mirror on a side-by-side pair reverses
pin order and crosses; `mirror y` is correct for both). **But the mirror is not selected**, and
when forced it is genuinely bad. Per-dimension gate comparison (selector's `_serialized_lex`,
which counts pin-stub rakes the coarse score hides):

| dim | non-mirror | forced mirror | gate |
|---|---|---|---|
| lethal | **3** | **0** | ok (mirror better) |
| crossing | 0 | **2** | **FAIL → rejects** |
| wops (pin-stub rake) | 3 | 0 | ok |
| soft / cosmetic | 11 / 0 | 7 / 13 | report-only |

The override gate rejects the mirror purely because **crossing rose 0→2**, and — unlike the
comb override — it has **no "cleared a lethal" exemption**. But the rejection is *correct*: the
forced-mirror render is tangled — the four bus labels (`INP/INN/INP_T/INN_T`) are **still
exposed** (E3's internal-label-drop didn't fire; the driver/receiver cluster boxes stay
separate so the nets read cross-cluster), the wires cross twice, and `Cdrv` jams against U1.

**Two-sided gap:** (1) E's mirror geometry doesn't generalize from a 4-bit single-row bus
(pins 1–4) to a 2-net diff pair on mid-pins (3/4) — E3 misfires + the bus tangles; (2) the
non-mirror fallback that ships carries **3 lethal pin-stub rakes**. So the auto-output is
defective either way. The fix is **not** loosening the gate (that ships the tangle) — it's
making E3 drop labels for a separated-cluster pair and tightening the 2-net placement.

## Construction issues to fix before authoring

- **`i2c_bidir_ports`:** U1 is `Connector_Generic:Conn_01x05` — **all-passive pins**, so the
  asserted bidir/output **shape** can't be derived from pin electrical type. Swap U1 to a real
  I²C symbol with typed pins (mirror the guide's Q1→`Q_NMOS_GSD` swap). Also: shipped D emits
  label **justification**, not KiCad global-label **shapes** — so even with a real symbol the
  shape assertion targets an unshipped D capability. Decide which target the gold encodes. The
  auto-output here is also not clean (2 crossings + wire-on-body) because the pull-ups crowd
  U1 — it needs a C-style spread before the ports read.
- **`same_net_doubled_wire`:** the deliberate doubled wire + own-body graze are **not in the
  seed yet** (the guide says to add them during authoring). A's own-body exemption is confirmed
  (`wob/wtb=0`), but the "A tolerates the doubled wire" assertion can't be measured until the
  gold actually draws it.

## Recommendation per fixture

- **Author + ratchet now** (code already ~right): `bus_with_third_consumer`,
  `indicator_not_anchored`.
- **Author gold, file an engine gap, do NOT ratchet the raw seed** (auto-output is defective):
  `diff_pair_mirror` (would bake in 3 lethal), `mosfet_gate_drive`, `regulator_with_fb_and_indicator`,
  `dual_ic_star_ground`.
- **Fix construction first:** `i2c_bidir_ports` (real symbol + decide shape vs justification),
  `same_net_doubled_wire` (draw the artifacts).

## Corrections to the prior docs

- **gaps-doc §4 / guide §3 `diff_pair_mirror`:** "different (horizontal) mirror axis vs
  signal_bus's vertical-stack" is geometrically off — signal_bus mirrors the **vertical axis**
  with side-by-side placement, and the diff-pair seed is the same; horizontal-axis mirror would
  cross. Re-frame it as "2-net (vs 4-bit) bus, separated clusters" — that's the real stressor.
- **gaps-doc §7 / guide §3 `regulator` "B×C×E":** no coupled IC pair → **no E**. It's
  C + general de-crowd + an FB-divider motif no scope owns. (Note: B's *trigger* does fire on
  its PG indicator, but `stat_fanout` is not selected.)
- **`port_labels` over-fires on internal nets:** on `diff_pair_mirror` it labels `INP_T/INN_T`,
  which are *internal* point-to-point (driver→R→receiver) — exactly the nets E is meant to wire
  directly with no label. A D-vs-E specificity bug worth a test.

## Engine work items this surfaced (filed on the integration branch)

1. **E generalization** — coupled_mirror geometry + E3 label-drop for a 2-net diff pair with
   separated cluster boxes (`diff_pair_mirror`).
2. **B generalization** — `_detect_indicator_motif` → "functional motif off one IC pin"
   (transistor gate-drive, not just series-R+LED) (`mosfet_gate_drive`).
3. **D shapes** — global-label shape emission + direction-from-electrical-type, needs typed-pin
   symbols (`i2c_bidir_ports`).
4. **D×E specificity** — don't port-label nets internal to a (would-be) merged pair.
5. **Composition** — B/C don't cleanly de-crowd a 4-group IC (`regulator_*`); wire-on-body
   residual.
6. **Star-ground** — centralized-GND glyph routing (deferred `comb_centralized_gnd`)
   (`dual_ic_star_ground`).
