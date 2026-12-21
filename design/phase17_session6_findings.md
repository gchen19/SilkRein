# Phase 17 session 6 — T5a ground split on REAL parts (findings)

**Branch:** `phase17-session6-real-parts` (off `phase17-session6-kickoff`, off merge
`30b64f3`). Worktree `~/SilkRoute-e3`.

The ask: prove the **T5a AGND/PGND ground split** (shipped on synthetic SOIC-8 / SOT-23
stand-ins) on three real parts — **TPS61235** (boost), **TPS25810** (USB-C power
switch), **BQ25622** (buck-boost charger) — each with its genuine footprint + datasheet
pinout, through the production `build_project` / datasheet-recipe path, gated on
`grade_ground_coupling` (DC transfer impedance `Z_t`) beating the solid-plane baseline.

> **Re-measured 2026-12-20 (#391).** The 49.2 % (and the +16.5 % notched-slot
> figure) below are **old-solver numbers** — the DC solver then treated a track over
> its own pour as a separate wire joined to the sheet only at its ends (fixed in
> #347). On today's `tps61235_split` build the fixed solver reads solid 0.262 mOhm
> vs necktie 0.063 mOhm (−76 %) with the old emitter, whose tie ran over the power
> half and (here) over the C3.2 ground pad; since #391 the tie detours round the
> output-cap column, the power half's pour is cut back round it, and the necktie
> reads **0 (−100 %)**, DRC error-clean after a refill. Single-IC fixture numbers
> are in `design/phase17_t5a_agnd_pgnd_split_deferred.md`.

## Headline

**T5a applies to exactly one of the three** — the TPS61235 — and there it delivers a
**49.2% Z_t reduction on the genuine RWL0009A geometry, DRC error-clean.** The other
two each have a **single ground pin**, so there is no AGND/PGND pin pair on one net to
split; their datasheets call for *net-level* or *layer-level* ground separation, not a
single-layer slot. This is the honest, datasheet-grounded outcome — T5a is a genuinely
*rare* lever (it needs a part that brings out **both** an AGND and a PGND pin on the
**same** GND net), not a universal one.

| Part | Pkg | Ground pins | T5a? | Lever / result |
|---|---|---|---|---|
| **TPS61235** | RWL0009A VQFN-HR-9, 2.5 mm | **AGND (5) + PGND (1)** on one GND net | ✅ **YES** | necktie slot, **−49.2% Z_t**, DRC-clean |
| **TPS25810** | RVC0020A, 20-pin | GND (12) + thermal pad only | ❌ no | REF_RTN is its own net → **T5b** (between-pins), already shipped |
| **BQ25622** | WQFN-HR-18 (RYK) | GND (15) + thermal pad only | ❌ no | single GND; §11.7 "separate analog GND plane not required" → multi-layer plane stack |

---

## A. TPS61235 (boost) — T5a APPLIES, 49.2% win ✅

The RWL0009A brings out **PGND (pin 1)** and **AGND (pin 5)** on the same GND net — the
exact single-IC topology T5a targets (the two pins are ~2 mm apart on a 2.5 mm package,
so the two-region `shape="split"` refuses on bbox overlap → this is the `shape="slot"`
case).

**De-risk first (kickoff's make-or-break question).** A scratch oracle
(`scratch/tps61235_slot_oracle_20260607.py`) built the real board with recipe placement
and compared a solid F.Cu GND island vs slotted/necktie variants:

- The **necktie slot** (plane fully severed into a power half + an analog half, joined
  only at a single-point tie) beats solid by **49.2%** when the grading reference = the
  tie point (the principled convention — matches the shipped synthetic necktie test).
- The plain notched slot is **reference-sensitive** (+16.5% at one reference, negative
  at others), so the **necktie (tie_pad-declared)** is the robust, principled choice.
- **A floating analog part breaks it:** the CC compensation resistor (R1) is not
  anchored by the base recipe (the CC companion is `role=decouple` → prefix "C", which
  excludes resistors), so it drifts ~15 mm away and scatters the analog domain. Anchoring
  it (a `role=resistor` companion on CC) co-locates the analog cluster and is a genuine
  datasheet-correct fix (the R-C comp net belongs at the CC pin).

**Shipped:**
- New library recipe **`tps61235_split.json`** — the AGND/PGND ground-split variant
  (role-based isolate: `isolate_signal_roles=["CC"]`, `isolate_ground_role="AGND"`;
  necktie `tie_pad` = the output bulk cap's ground; CC resistor anchored). It is a
  **single-ground-plane (2-layer) grounding strategy**, deliberately distinct from the
  4-layer PDN `tps61235.json` (see the layer caveat below).
- Acceptance test **`tests/test_tps61235_split.py`** (5 tests): the recipe is in the
  library, binds the genuine part, the role-based isolate resolves to the analog domain
  (`{U1.5(AGND), R1.2, C5.2}`, PGND stays in the power region), and via `build_project`
  on the real RWL0009A the necktie slot beats the solid plane by ~49% on `Z_t`,
  **DRC error-clean**.
- Renders: `renders/phase17_session6/tps61235_split_20260607/` — F.Cu top copper, split
  vs solid. The split clearly severs the GND plane into a **power half** (C2/C3/C4 output
  bulk caps + PGND pin) and an **analog half** (R1/C5 CC-compensation net + AGND pin),
  with U1 straddling the slot (PGND pin in the power half, AGND pin in the analog half).
  Crop PNGs copied to `design/renders/phase17_session6/`.

### ⚠ Honest layer caveat (why the split is 2-layer)
A slot on F.Cu only steers current when the slotted plane is the **sole** GND return.
The 4-layer `tps61235.json` recipe pours solid PGND planes on In1+B.Cu; once stitch-vias
route, a solid inner plane carries the return *under* the analog region and **bypasses**
an F.Cu slot. So the split and the multi-layer plane stack are **mutually-exclusive
grounding strategies** — proven directly: on the unrouted 4-layer board the inner planes
aren't yet via-connected to the F.Cu pads, so the route-free grade *looks* like a win,
but that win would not survive routing. The `tps61235_split` recipe therefore commits to
the single-plane (2-layer) strategy where the slot is genuine end-to-end. (A 4-layer
realization would require slotting the In1 GND plane itself + region-aware stitch-via
placement — research-grade, out of scope.)

---

## B. TPS25810 (USB-C power switch) — T5a N/A; T5b is the lever ❌→✅

Confirmed from the datasheet (SLVSCR1C §6 Pin Functions + §10 Layout) and the real
RVC0020A footprint:

- **Single ground pin**: pin 12 "Power ground" + thermal pad (pad 21, at GND). The
  datasheet has **zero** AGND/PGND/DGND mentions — there is no ground-net split to make.
- **REF_RTN (pin 9) is a distinct net**, not GND: *"Precision signal reference return.
  Connect to REF pin via 100-kΩ, 1% resistor"*, and §10.1: *"The REF_RTN pin should be
  isolated from the GND plane."* The analog-reference isolation is achieved by REF_RTN
  being its **own net** (routed separately) — T5a splits *copper on one net*; here the
  nets are already split.
- The relevant lever is **T5b (between-pins)**: the 100-kΩ current-set resistor bridges
  **REF (10) and REF_RTN (9)** — the real footprint confirms these are **adjacent
  bottom-edge pins, 0.5 mm apart**. Already shipped in `tps25810.json` (the `between`
  companion) + covered by `test_tps25810_recipe` / `test_between_pins`.

**Shipped:** real RVC0020A vendored into `tests/datasets/phase17_tps25810/`;
`tests/test_tps25810_real_footprint.py` pins the geometry (21 pads, thermal pad at GND,
REF/REF_RTN adjacency) and makes the **T5a-N/A** finding executable (REF_RTN binds to a
different net than GND; no slot/split pour; the T5b `between` companion is present).

---

## C. BQ25622 (buck-boost charger) — T5a N/A; pinmap was already real ❌

The kickoff assumed the recipe carried synthetic QFN-20 numbering with AGND/PGND pins to
transcribe. Verified against the datasheet (SLUSEG2D Table 6-1 + §11) and the real
`WQFN-HR18__RYK_TEX` footprint:

- The recipe's pin numbers were **already the real WQFN-HR-18 numbering** (VBUS=18,
  PMID=17, SYS=9, REGN=2, GND=15, SCL=13, SDA=12) — only the `_comment` / fixture
  footprint *name* said "QFN-20". (The in-tree `bq25622_charger` fixture wires these same
  real numbers with a synthetic footprint *name*.)
- **Single ground pin**: pin 15 "Ground Return" + thermal pad. No separate AGND/PGND
  pins. And §11.1 **point 7**: *"A separate analog GND plane … is not required if those
  components are placed away from the power components traces and planes."* The AGND/PGND
  in the layout figures (11-2/11-3/11-4) are **multi-layer pour** concepts (all internal
  ground layers return to the one GND pin via under-IC vias) — realized by the recipe's
  existing plane stack (PGND on In2 + B.Cu), **not** a slotted single-layer split.

**Shipped:** corrected the `bq25622.json` `_comment` (WQFN-HR-18, not QFN-20; the
single-GND-pin / T5a-N/A finding); **completed the pinmap** with the real **SW=16,
BAT=8, BTST=1** (so the SW/BAT/BTST companions + keepout resolve on a full board —
they stay gracefully unresolved on the simplified fixture). Real footprint vendored into
`tests/datasets/phase17_bq25622/`; `tests/test_bq25622_real_footprint.py` verifies every
mapped pin exists on the real footprint, asserts the single ground domain (PGND aliases
to GND), and documents T5a-N/A.

---

## Net deltas
- `library/tps61235_split.json` (new) — TPS61235 AGND/PGND split recipe.
- `library/bq25622.json` — corrected comment + completed pinmap (SW/BAT/BTST).
- `tests/test_tps61235_split.py`, `tests/test_tps25810_real_footprint.py`,
  `tests/test_bq25622_real_footprint.py` (new).
- `tests/datasets/phase17_tps25810/`, `tests/datasets/phase17_bq25622/` (vendored real
  footprints).
- `renders/phase17_session6/…` + `design/renders/phase17_session6/…` (PR evidence).
- Scratch oracles: `scratch/tps61235_slot_oracle_20260607.py`,
  `scratch/tps61235_split_buildproject_20260607.py` (gitignored).

All recipe-suite tests green (117 in the recipe sweep). No production change beyond the
recipe library; opt-in / additive throughout.
