# sch_gd next-session kickoff — the SR-402 congruent-block pose (2026-07-24)

The SR-402 **recognizer + congruence detector + lever scaffold** landed in PR SR-453
(stacked on SR-401 / PR SR-451). This kickoff is the deferred piece: the **congruent
channel-block pose** that actually moves the floor. Read
`design/sch_gd_multi_channel_repeat_402_2026-07-24.md` for the closeout this
continues, and the `multi_channel_repeat.py` module docstring for the measured
first-cut it must beat.

## What is already done (don't rebuild it)

`layer2_templates/multi_channel_repeat.py`:
- `has_multi_channel_pmic(circuit)` — **≥3 role stems each shared by ≥2 channel
  indices**. Exact: fires adp5052/tps65263/tps59124/ltm4644, rejects tps546c25
  (1 MSEL stem), tps546c23 (2), all single-channel (0). Wired as the rank-18
  lever trigger.
- `congruent_channels(circuit)` → `{channels, core}` — the congruent CORE (per-part
  role signatures `(type, sorted connected role-stems)` shared with equal
  multiplicity by ≥2 channels; non-congruent channels dropped). This is the
  block template — see the per-fixture cores below.
- Rank-18 selector-gated `Lever` fully wired (`_run_once` kwarg,
  `TemplateContext.use_multi_channel_repeat`, registry trigger/improves,
  `__init__` registration), byte-identical when off. 30 tests pass.
- `emit` is the **first cut to beat**: sequential-occupancy divider posing near
  the FB pins. Measured to REGRESS all three (declined → safe): tps65263 (0,3)→
  (2,8), tps59124 (0,3)→(1,1), adp5052 (0,2)→(4,8).

## The two hard facts the pose must respect (measured, SR-402 closeout)

1. **Dividers can't be posed near the crowded FB pins.** Posing a divider column
   near the IC collides with the IC body and the other channels' scattered
   passives → the first-cut regression. The whole channel core must relocate
   into a tidy block so the divider has room.
2. **`divider_as_floaters` only clears when the divider tap is WIRED to its
   consumer** (`boundary_score._detect_divider_floaters` fires at ≥2 net labels
   on the tap net). A far label-connected block = IC label + column label = 2
   labels = still a floater. So the block must sit near its channel's pin group
   with the tap wired in-block — not floated across the sheet by name.

## Measured IC geometry — the pose model this implies (tps65263)

Probed the placed default: **every channel pin (LX/BST/VOUT/FB/COMP/SS) is on
U1's LEFT edge**, and each channel's six pins form a contiguous ~13 mm y-band:

```
    ch2  y≈121.9–134.6   (top)      U1 @ (262.9,152.4), all pins side=L
    ch3  y≈147.3–160.0   (middle)
    ch1  y≈162.6–175.3   (bottom)
```

Two consequences that shape the pose:
- **Channel-index order ≠ spatial order** (top→bottom is ch2, ch3, ch1). Do NOT
  stack blocks in index order on a uniform pitch — place each block **beside its
  own pin band** (at that band's y), left of the IC. Then each block's wires to
  its LXk/VOUTk/FBk/COMPk/SSk pins are SHORT (floaters clear) and it can't collide
  with another channel's band.
- Congruence is then "**identical internal layout, one per band**": each block is
  the same shape at `(IC_left - offset, band_center_y[k])`. That satisfies the
  congruence assertion (intra-block relative geometry equal) without forcing a
  uniform inter-block pitch the pin bands don't actually have (ch2→ch3 ≈26 mm,
  ch3→ch1 ≈15 mm here). Re-probe adp5052/tps59124 the same way — confirm the
  per-channel pin-band grouping holds before committing to a single block shape.

## The pose to build

Draw each channel as a **congruent block placed beside its own pin band** (per the
geometry above), left of the IC:

- **Relocate the WHOLE congruent core per channel** (L, output cap, BST cap, SS
  cap, COMP R+C, divider — see per-fixture cores), not just the divider. Freeing
  the channel's region is what lets the divider wire cleanly.
- **Congruence by construction:** lay out channel-1's block ONCE, then place
  channels 2..N as a pure translation by the block pitch. This satisfies SR-402's
  congruence assertion directly — no separate congruence scorer needed. (The
  `congruent_channels` core guarantees the parts line up role-for-role.)
- **Delegate the sub-shapes** rather than reimplement: `FbDividerPrimitive._plan`
  (fb_divider.py) for the divider column, `CompensationNetworkPrimitive._plan`
  (compensation_network.py) for the COMP R→C column, `BootstrapCapPrimitive`
  (bootstrap_cap.py) for the boot cap. All are pure geometry callable from
  outside; all reuse `pose_corridor`. SR-401 already proved the divider column.
- **Wire each channel's FB tap to its FBk pin** (short, in-block) so
  `divider_as_floaters` clears; VOUTk escapes right; GND under each block.

## Primitive vs glue-function — the likely shape change

The scaffold shipped as a **Primitive**. The winning pose probably needs the
**glue-level region-mutator shape** (`coupled_mirror.py` precedent — a function
`_apply_multi_channel_repeat(parts, circuit, catalog)` called under
`if multi_channel_repeat:` in `_run_once`, mutating `parts` in place and returning
an owned-ref set), because:

- It must add its owned refs to the exclusion unions (`exclude_decaps` at
  glue.py ~1739, the decap de-collision `cap_refs` filter ~1832, routing
  `exclude_refs` ~2665, the merged-region net branch ~1969) so `comb` (rank 2)
  and `bypass_rail` (default-on) don't re-place the caps it positioned. A
  Primitive can't reach those unions.
- **Ownership split** (issue SR-402): the channel block claims its own per-channel
  passives; `comb`/`bypass_rail` keep the **shared input bank** (the un-indexed /
  VIN caps). Read `bypass_owned = bypass_rail_caps(ctx)` (glue.py ~1743) and
  SUBTRACT it from the claim (mirror `arbitrate_lanes(..., exclude=...)`).

Keep the Primitive scaffold's recognizer/tests; the region-mutator reuses
`congruent_channels` + the delegate `_plan`s. If a Primitive turns out to suffice
(the caps it moves are resistors + non-bank caps that comb/decap don't touch),
keep it — measure first.

## Per-fixture congruent cores (the block templates)

```
tps65263  ch[1,2,3]  — a buck+COMP channel (the cleanest target, START HERE):
    L (LX,VOUT)  C (GND,VOUT)  C (BST,LX)  C (GND,SS)
    R (FB,VOUT)  R (FB,GND)    R (COMP,N_COMP)  C (GND,N_COMP)
adp5052   ch[1,2,3,4]  — buck (ch5 LDO excluded):
    L (SW,VOUT)  C (GND,VOUT)  C (BST,SW)  R (FB,VOUT)  R (FB,GND)  C (GND,PVIN)
tps59124  ch[1,2]  — DrMOS/gate-driver (hardest; two FETs Q):
    L (LL,VOUT)  C (GND,VOUT)  C (LL,VBST)  Q (DRVH,LL,VIN_PWR)  Q (DRVL,GND,LL)
    R (VFB,VOUT) R (GND,VFB)   R (GND,TRIP) R (EN,V5IN)
ltm4644   ch[1,2,3,4]  — LDO-ish, NO divider (FB is a set-resistor to GND):
    C (GND,VIN)  C (GND,VOUT)  R (FB,GND)     # limited value; enroll it (not in floor baseline)
```

Sequence: **tps65263 first** (cleanest, has divider+COMP, 3 channels), then
adp5052 (4 buck channels), then tps59124 (FETs — may need a per-topology block
template). ltm4644 has no divider so it mainly exercises the recognizer + a
2-cap block.

## Acceptance (issue SR-402)

- `divider_as_floaters` + `wire_through_own_power_body` measurably down on
  adp5052 / tps65263 / tps59124; **no regression on the full 33-fixture floor
  set** (SR-245 lesson — gate on the full set, not the narrow corpus).
- tps546c25, tps61088, lmr33630, lt8640, tps7h4012 stay **byte-identical**
  (recognizer must not fire on single-channel — already guaranteed + tested).
- Congruence assertion: channel *k*'s intra-block relative geometry == channel 1's
  (free if built by translation; assert it in a test).
- Enroll ltm4644 (4-channel, not in the floor baseline).

## Machine / process notes

- Work in a dedicated worktree. This one is `SilkRoute-407`; it has a real
  `.venv` (created this session via `cp -r` primary `.venv` + `pip install -e .
  --no-deps`, which repoints the editable finder at the worktree — verified imports
  resolve WITHOUT PYTHONPATH, so the gate train's subprocess scaffold tests are
  correct). Run tests with `.venv/bin/python -m pytest`.
- Inner loop: `.venv/bin/python scripts/motif_dev_gate.py <fx> --combo
  multi_channel_repeat=1 --compare-default` (drop `--no-render` to eyeball). The
  big PMICs are ~150 s each — run in the background, don't wrap in `timeout`.
- Gate train (PR time): `PYTEST=$PWD/.venv/bin/pytest scripts/sch_gd_gate_train.sh
  fast`. The box is heavily contended by parallel agents (a flock serializes
  trains box-wide; CI is the reliable gate — smoke+test ran green on SR-453).
- Registry safety: the strict serialized-(lethal,HARD) accept means the lever can
  only improve or no-op the auto pick — a regressing pose is declined and stays
  byte-identical, so iterate freely.
- Merge order: SR-451 (SR-401) then SR-453 (SR-402 foundation); this pose branches on
  SR-453.
