# sch_gd next-session kickoff — occupancy-aware motif poses (2026-07-23)

Written after the **SR-407 arc fully MERGED** — steps 1–4 = SR-413 / SR-418 / SR-420 /
SR-436 (the last, `41c78660`, merged 2026-07-24; t_filter regulator guard +
rc_lowpass rail widening + the seam-declines tests are now on main). Plus SR-405/SR-419
(compensation_network + its occupancy-aware pose, merged as SR-433) and SR-421/SR-423
(golden backlog 27→8; George declared the 7 unmasked reds via SR-437). Grounded on a
fresh floor measurement against `origin/main@38533a5a` — one commit before SR-436, so
the numbers below are unaffected by the merge (the guards only ever *decline* and
are byte-identical on this corpus).

There is **no open PR of mine left**; the SR-407 line is closed. This kickoff is the
next thing to pick up.

## The measured state

Floor baseline (`legibility_floor_baseline.json`), 23 fixtures, **75 defects**:

```
  39  wire_through_own_power_body     <- 52%, PLACEMENT-bound (SR-200/SR-247/SR-102), NOT a motif gap
  12  divider_as_floaters             <- 100% on regulators; fb_divider's dedicated counter
   5  inter_net_power_symbol_overlap
   4  annotation_over_foreign_body / label_over_annotation / label_over_pin_text
   3  dense_anchor_cluster / wire_over_pin_stub
```

The floor is measured on the **default** combo, so the switching-regulator motifs
(fb_divider / bootstrap_cap / compensation_network — all shipped as default-off
levers in SR-406/SR-418) do not move it. The question that decides the next lane is
therefore not "does the floor show them" but **"do the levers clear their target
when selected?"** Measured this session with `scripts/motif_dev_gate.py`:

```
fixture     default            fb_divider=1        verdict
adp5052     (0,2,11,36)        (4,5,17,67)         REGRESSES — +4 LETHAL
tps65263    (0,3,8,30)         (2,8,13,46)         REGRESSES — +2 LETHAL
tps59124    (0,3,6,49)         (1,6,8,51)          REGRESSES — +1 LETHAL
lmr33630    (1,3,1,14)         (0,10,0,7)          clears LETHAL, +7 HARD
```

`fb_divider` **regresses every carrier**, and the failure is diagnostic: new
LETHALs appear on dense multi-channel boards. That is the *exact* signature
`compensation_network` had before SR-419 — the pose drops its column across a
neighbouring pin's net — and it is worse here because fb_divider fires on every
channel of a multi-channel PMIC.

For contrast, the motifs whose poses are already sound:

```
bootstrap_cap=1        tps61088 (0,4,3,14)->(0,3,4,15) benign;  tps7h4012 neutral
compensation_network=1 tps7h4012 (1,0,5,19)->(0,0,5,20) WINS   (this is SR-419, merged)
```

## The through-line: fb_divider needs the SR-419 treatment, verbatim

SR-419 solved this for `compensation_network` by choosing the pose against an
**occupancy pool** instead of computing it from the anchor pin's outward axis.
The key facts, all still true for fb_divider:

- Templates run **after placement, before routing** (`glue.py:1718`), so the
  wires the column collides with **do not exist yet**. The pool is what IS final:
  part **bodies** + foreign **pin tips** + a **ray** along each foreign pin's
  outward unit standing in for the stub Layer-1 will route (`_STUB_REACH=15.24`,
  sized from a measured VIN run).
- Candidates are ordered deterministically (column down first → shorter taps →
  perpendicular axis); if every corridor is occupied, **decline**.
- Two bugs from SR-419 that both measured as a clean no-op and nearly read as
  "unfixable" — **the pool must exempt the anchor IC's BODY but keep its other
  PINS** (separate exemption sets), and a dot at a pin is too weak a proxy for a
  15 mm stub. Do not rediscover these.

The reusable code is `compensation_network.py`: `_occupancy`, `_candidates`,
`_plan`, `_plan_collides`, `_orient`, `_pad_world` + the `_TAP_LENGTHS` /
`_STUB_REACH` / `_PIN_KEEPOUT` constants. **Factor these into a shared helper**
(a `pose_corridor.py` leaf, or methods on a mixin) rather than copy them a second
time — this is SR-407-reason-2 all over again (two is a pattern, don't make it a
copy). fb_divider's column is a two-resistor divider with an optional feedforward
cap; the geometry differs but the corridor search is identical.

## Ranked lanes

### Lane A — fb_divider occupancy-aware pose (SR-401). START HERE.
Highest-evidenced motif gap in the library (12 `divider_as_floaters`, its own
dedicated counter, 100% on regulators), a Primitive that already recognizes
correctly but whose pose regresses, and a **proven playbook with my own code to
copy**. Bar (from SR-401): `divider_as_floaters` → 0 on adp5052/tps65263/tps59124/
lmr33630/lt3045/tps7h4012, no regression on the full 33-fixture floor set, lever
selected on ≥1 carrier. Verify with `motif_dev_gate.py <fx> --combo fb_divider=1`
per carrier, then the fast gate train.
⚠ On multi-channel fixtures fb_divider should DECLINE for now (same as
compensation_network's `multi_channel` guard) — congruent per-channel posing is
Lane B's job. Single-channel carriers (lmr33630, lt3045, tps7h4012) are where the
lever must win first.

### Lane B — multi_channel_repeat (SR-402). Gated on Lane A.
29% of the floor residue (22/75, 9 of the 12 dividers). SR-402 explicitly
**delegates per channel** to fb_divider + compensation_network + bootstrap_cap,
so it is only viable once those per-channel poses don't regress on dense boards —
which is Lane A. The recognizer is cheap (group nets by `(role_stem, channel_idx)`
via `net_roles.rail_role`, already built in SR-413; ≥3 shared stems across ≥2
indices is the whole FP story). The hard part is **congruence** — channel *k*
must be a pure translation of channel 1 — which may need its own detector. Lever,
selector-gated (34-part blast radius).

### Lane C — factor the shared pose-corridor helper.
Can be done first as prep for Lane A, or folded into it. `_occupancy` +
`_candidates` + `_plan_collides` are motif-agnostic; only `_plan` (the geometry)
is per-motif. Extracting it is what keeps Lane B's three delegates consistent.

### Not motif lanes (context, don't chase here)
`wire_through_own_power_body` (39, 52%) is placement/glyph-bound — SR-200/SR-247/SR-102,
actively worked, has its own levers (`host_nudge`, `power_glyph_avoid_pierce`).
Separate track.

## Open debt to be aware of (not this session's target)
- **SR-412** — power-glyph bbox reads a different rail table than the glyph; latent,
  goes live only if anyone flips the SR-407 seam. SR-436 (merged) measured the flip as
  producing zero matches and deliberately did NOT land it, so SR-412 stays latent —
  but if a future motif ever needs the flip, close SR-412 first.
- **`_lib_id`→`Device:R` catch-all** reachable by 14 recognizers if the seam ever
  flips; `t_filter.is_series` lacks the `pin_count==2` guard. Flagged in SR-436's
  body; must be closed before any flip. Not reachable today (nothing flips).
- **SR-421** — the emit-golden reds are now declared in ci_deselect (SR-437), but
  SR-440 tracks a regen pass and bjt_current_mirror/opamp_difference are a real
  SR-409 `structural_pin_label` regression, not staleness.

## Machine / process notes (bitten this session)
- venv is `kicad_mcp/.venv/bin/python`; there is NO repo-root `.venv`.
- **Work in a dedicated worktree**, not the primary — a parallel agent switched
  the primary's branch under a running job and contaminated a result. Editable
  install resolves by cwd, so `.venv/bin/python` from the worktree's `kicad_mcp/`
  imports the worktree tree (verified); no venv clone needed.
- `motif_dev_gate.py` needs `PYTHONPATH=$PWD`. Gate train: `PYTEST=$PWD/.venv/bin/
  pytest scripts/sch_gd_gate_train.sh fast`, never wrapped in `timeout`, never
  piped through `tail` (you get tail's exit code). LOW-RISK additive → `smoke`.
- Byte-safety proof for a refactor: hash every emit under recorded combos on
  pristine main vs branch and diff — the goldens can't prove it (21 board-dialect
  ones were missing until SR-423; some still don't round-trip, SR-306).
- Combo goldens are `emit_auto`-written but replayed via `emit_fixed(combo)`; six
  fixtures don't round-trip (SR-306) — don't enrol those.
