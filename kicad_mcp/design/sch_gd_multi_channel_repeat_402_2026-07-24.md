# multi_channel_repeat (SR-402) — recognizer shipped, congruent-block pose deferred (2026-07-24)

Picks up Lane B of `design/sch_gd_motif_pose_kickoff_2026-07-23.md`, gated on
Lane A (SR-401, PR SR-451). Branch `feat/402-multi-channel-repeat`, stacked on
`feat/401-fb-divider-pose`.

## Shipped this increment

**Recognizer + congruence detector** (`layer2_templates/multi_channel_repeat.py`),
the "unusually cheap, prototyped" part SR-402 calls out. Exact on the corpus:

```
has_multi_channel_pmic()  — >=3 role stems each shared by >=2 channel indices
  FIRES:  adp5052, tps65263, tps59124, ltm4644
  REJECTS: tps546c25 (1 shared stem = MSEL straps), tps546c23 (2), and every
           single-channel part (0)  — the >=3 threshold is the whole FP story

congruent_channels()      — the congruent CORE: per-part role signatures
  (type, sorted connected role-stems) shared with equal multiplicity by >=2
  channels; channels missing the core are dropped:
    adp5052   -> [1,2,3,4]   (ch5 LDO correctly excluded — different structure)
    tps65263  -> [1,2,3]     8 core roles (L, out-cap, BST-cap, SS-cap, COMP R+C, divider R_top/R_bot)
    tps59124  -> [1,2]       9 core roles (incl. two FETs — DrMOS)
    ltm4644   -> [1,2,3,4]   3 core roles (ch1's extra input cap correctly excluded)
```

21 tests pass (`test_sch_gd_multi_channel_repeat.py`): accept/reject, congruence
core, selector-gated detect, per-channel divider ownership, and byte-identity on
single-channel parts.

**Lever scaffold** — rank-18 selector-gated `Lever` (`use_multi_channel_repeat`),
wired through `_run_once` / `TemplateContext` / the registry, byte-identical when
not selected. Same strict serialized-(lethal,HARD) accept as the SR-401 family.

## The pose: DEFERRED (measured why)

The lever's `emit` is a **first cut** that extends SR-401's occupancy pose to
multi-channel: take ownership of the per-channel FB dividers `fb_divider`
declines, and pose them **sequentially against one shared, growing occupancy
pool** (each posed column added before the next → the columns avoid each other,
the direct fix for *why* `fb_divider` declines multi-channel).

It measurably REGRESSES all three PMICs and is declined by the registry
(byte-identical in production):

```
tps65263  (0,3,8,30) -> (2,8,6,35)   +2 LETHAL  (wire_through_body, inter_net_wire_crossing)
tps59124  (0,3,6,49) -> (1,1,5,48)   +1 LETHAL, HARD 3->1  (near miss)
adp5052   (0,2,11,36)-> (4,8,9,55)   +4 LETHAL
```

**Root cause (render-confirmed):** the sequential pool stops the columns from
colliding with *each other*, but posing wired divider columns near a crowded
PMIC's FB pins still collides with the IC body and the other channels' passives
(which stay at their default scattered positions). This is exactly the premise
SR-402 states: multi-channel dividers can't be posed near the IC — they must be
drawn as **tidy per-channel blocks**, so there is room.

`divider_as_floaters` cannot be cleared by a label-connected far block either:
the scorer (`boundary_score._detect_divider_floaters`) fires whenever the tap
net carries **>=2 net labels**, and a far block needs one label at the IC pin +
one at the column = 2. Clearing it requires the divider **wired to its consumer**
(0-1 labels), i.e. the block near the IC's *channel pin group* with the whole
channel relocated to make room — not just the divider.

## Path forward (the winning pose)

Draw each channel as a **congruent block relocated as a unit** to its channel's
pin-group region, blocks stacked on a shared pitch (issue's proposed pose):

1. Relocate the WHOLE congruent core per channel (L, out-cap, BST-cap, SS-cap,
   COMP R+C, divider), not just the divider — freeing the space the divider
   needs to wire cleanly.
2. **Congruence by construction:** lay out channel 1's block once (delegating the
   divider to `fb_divider._plan`, the COMP column to
   `compensation_network._plan`, the boot cap to `bootstrap_cap`), then place
   channels 2..N as a pure translation by the block pitch. This satisfies the
   issue's congruence assertion directly and needs no separate congruence scorer.
3. Wire each channel's FB tap to its FBk pin (short, in-block) so
   `divider_as_floaters` clears; VOUTk escapes right; GND under each block.
4. **Ownership split** (per the issue + the Explore blueprint): to coordinate
   with `comb` (rank 2) and `bypass_rail` (default-on) over the shared input
   bank, the winning version likely needs the **glue-level region-mutator shape**
   (`coupled_mirror` precedent) rather than a Primitive, so its owned-ref set can
   be added to the `exclude_decaps` / `cap_refs` / routing `exclude_refs` unions.
   The Primitive shape shipped here is safe (registry-gated) but cannot claim the
   shared bank away from comb/bypass_rail.

This is a whole-channel-block layout across four heterogeneous topologies (buck,
buck+COMP, DrMOS, LDO) with a slow measurement loop — genuinely multi-session,
so it is DEFERRED rather than rushed. The recognizer + congruence detector + the
safe lever scaffold are the landed foundation it builds on.

## Safety

- Floor is default-combo (lever opt-in) ⇒ unaffected.
- Registry strict (lethal,HARD) accept ⇒ the declining pose can only no-op the
  auto pick, never regress. Multi-channel auto-picks stay byte-identical by
  construction (candidate (lethal,HARD) never `< chosen`).
- No new goldens; recorded combos don't include `multi_channel_repeat`.
