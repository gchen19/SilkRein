# IO / pull-up net-label — experiment plan to fix the boxed cases

*greenfield-sch-motifs, 2026-06-21. Companion to `IO_LABEL_ISSUE.md`.*

The write-up concluded the *label-orientation* lever is exhausted and the only
remaining knob is *placement*. This plan lists the concrete, runnable experiments
that test the two directions the user picked — **(a) fan the pull-ups down**
(solar_charger-style) and **(b) stop emitting spurious net labels** — plus the
data that re-frames the problem.

---

## 0. The re-framing (measured net degrees — run this first, it changes the plan)

Probe of the two boxed fixtures (`net_pins[name]` = the net's endpoint list):

| net | deg | endpoints | what it drives |
|-----|-----|-----------|----------------|
| `Net-(U5-Pad11)` (CC1) | **1** | `{U5.11}` | **dangling** — nothing else on the net |
| `Net-(U5-Pad13)` (CC2) | **1** | `{U5.13}` | **dangling** |
| `Net-(R12-Pad1)` (RSEL/NC) | 2 | `{R12.1, U4.4}` | fully local pull |
| `Net-(C23-Pad1)` (EN) | 3 | `{C23.1, R13.2, U4.6}` | fully local pull + cap |
| `TPS25810_FAULT_N` | 3 | `{R22.2, R27.2, U5.1}` | named signal, real fan-out |
| `SDA`/`SCL`/`INT` | 2 | R + connector | **user-named** signal |

**The three u5 HARD `label_inside_body` overlaps are ALL on the two degree-1
dangling CC nets** (the issue doc's overlap list is `Net-(U5-Pad11)` ×2 +
`Net-(U5-Pad13)` ×1). The pull bank `R22–R25` (FAULT/LD_DET/UFP/POL) sits on
that same right edge, and the *dangling* CC labels grow into it.

Consequence: **the case-(b) suppression rule (Track B) is also the cheapest fix
for case (a)'s HARD count.** A label naming a net that connects to nothing — or a
net fully realized by drawn copper — is pure clutter; KiCad assigns `Net-(...)`
anyway. Removing it cannot change connectivity. The *fan-down* (Track A) is the
structural/aesthetic correctness that matches the hand reference and opens room
even where a label IS needed.

Tracks are independent and can land in either order. Recommended order:
**B1a (zero-risk degree-1) → B1b (local-net) → A (fan-down) → C (accept).**

All experiments measure with the existing ratchet:
```
cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/clutter_floor.py
```
and eyeball the render (`render_schematic` → open the PNG) against
`IO_LABEL_ISSUE.md`'s renders + the solar_charger reference. The metrics are
`label_in_body` (HARD), `label_over_pin` (SOFT), `value_overlap`.

---

## Track B — stop emitting spurious net labels (case b, + the u5 HARD)

**Where it lives.** Every IO label is appended unconditionally at the pin tip in
`motifs.py`:
- `pullup_vertical` — `motifs.py:1352` and `:1385`
- `pull_resistor_grid` / `pullup_radial` — `motifs.py:1473`

**Core idea.** Emit the IO label only when the net *needs naming to connect*. A
net is fully expressed by the drawn wires when every endpoint is wired into the
motif we just drew; naming it adds a string KiCad would otherwise auto-generate.
Keep the label when the name carries information a human/netlist needs.

The predicate is the experiment. Plumb the net's endpoint list (`net_pins`,
already built in `analyze`, `auto.py:68-72`) and a flag down to the motif, then
test increasingly broad suppression rules:

### E-B1a — suppress degree-1 (dangling) nets. *DONE — shipped 2026-06-21.*
- **Refined rule (the actual landing):** the CC1/CC2 labels turned out to be
  emitted by the **bare-port path** (`auto_build`, `auto.py:944`), NOT a pull-up
  motif — CC1/CC2 have no resistor (the divider was lost in the cut), so `analyze`
  classifies them as ports. And pure degree-1 is too blunt: `TPS25810_CHG_EN` is
  *also* degree-1 but **user-named** (an intentional interface stub). So the rule
  is **degree ≤ 1 AND auto-named (`Net-(…)`)** → emit a short stub, no label.
- **Mechanism:** `net_degree = {n.name: len(n.nodes)}` + a `_spurious_label(net)`
  guard at the top of the port loop (`auto.py:944`). Default behavior for every
  named/multi-node net is unchanged.
- **Measured result:**
  - cluster_u5 `label_in_body` **3 → 0** (the three CC1/CC2 in-body overlaps gone);
    production lex `(0,15,4,17) → (0,12,3,14)`, defects 36 → 29.
  - cluster_u3 −9 spurious `Net-(U3-PadN)` floater labels, cluster_u2 −1 (render
    declutter; their counted metrics already 0 there, unchanged).
  - **All 7 synthetic fixtures byte-identical** (i2c/mcu/crystal/regulator/mosfet/
    opamp/powertree — none has a deg-1 auto-named port). bq dispatch untouched.
  - clutter_floor ratchet tightened (`cluster_u5 label_in_body 3→0`) and **green**.
- **Honest cost (surfaced, not hidden):** a label on a 1-node net was silencing
  ERC's unconnected-pin check; removing it makes u5 CC1/CC2 read as **unconnected
  (2 pins)**. That is the *correct* signal — those pins genuinely connect to
  nothing in the lossy cut and owe an **upstream net reconciliation** (same theme
  as the u3 floaters). The alternative — stamping a `no_connect` (E-B3) — would
  assert "intentionally unused," which the generator can't know. Left honest.
- Render: `experiments/greenfield_sch/renders/…-solar-cluster_u5/p.png`.

### E-B1b — suppress auto-named, fully-local nets. *DONE — shipped 2026-06-21.*
- **Rule (as landed):** the u4 labels come from the **pull-up motif** (R12 on RSEL
  = pull-down, R13 on EN), not the port path — so this is a post-emit filter in
  `auto_build` over `geom.labels`, not the port-loop guard. Drop a label iff the
  net is auto-named (`Net-(…)`), **not a port net**, and every endpoint is a part
  the recogniser **placed-and-wired** (`placed_parts` = the anchors ∪ all appendage
  refs in `plans`) — i.e. degree ≥ 2, fully local, no port / second anchor. Rail
  glyphs are `PowerSym` (not `LabelGlyph`), so they're never touched.
- **Measured result:**
  - cluster_u4 `label_over_pin` **2 → 0** (`Net-(R12-Pad1)`, `Net-(C23-Pad1)`);
    lex `(0,1,3,5) → (0,1,1,4)`, defects 9 → 6.
  - cluster_u3 (E-B1a + E-B1b combined): `(2,6,6) → (1,5,5)` — a clean improvement
    on all three axes (9 floater labels via E-B1a + a redundant local decap label
    via E-B1b clear one in_body, one graze, one value overlap). Seed-stable. u3 is
    the data-blocked cluster (broken netlist from the lossy cut) so its labels stay
    imperfect, but every suppressed one was provably redundant.
    *(NB: on the parent `greenfield-sch-motifs` branch, in-progress edits to the
    `_validate_solar_clusters` cut shift u3's spec and land `(1,7,4)` via a rail-
    anode variant flip — a HARD→SOFT trade. This branch isolates the work on the
    committed `0eab3e5` cut, where it's the clean `(1,5,5)`.)*
  - **All 7 synthetic fixtures byte-identical** (hashes unchanged) — `SDA`/`SCL`/
    `INT` (not `Net-(…)`) and `TPS25810_FAULT_N` (named) all survive the guard.
- **Connectivity-safe (verified):** the elec gate shows u4 `unconnected 0→0`,
  u3 `unconnected 9→9` and `shorts 1→1`, `netlist_ok` unchanged on both — the
  parts stay one wired node, so the labels were provably redundant.
- clutter_floor ratchet updated (u4 over_pin→0; u3 → 1/7/4) and **green** across
  seeds.
- Render: `…-solar-cluster_u4/p.png` — EN / RSEL/NC pin names now read clean.

### E-B1c — broadest: suppress any non-rail deg-2 net both ends wired. *REJECTED — 2026-06-21.*
- **Rule:** `not is_rail(io_net)` and `deg==2` and both endpoints are joined by the
  drawn wire (drops the auto-named restriction → also suppresses *named* deg-2
  local nets).
- **Diff-check result (no code written):** the nets B1c would suppress *beyond*
  B1b are exactly the human-meaningful signal names a reader needs —
  `SDA`/`SCL`/`INT`/`GND` (i2c), `nRESET`/`BOOT0` (mcu), `OUT`/`V+`/`V-` (opamp),
  `PG`/`PGIND` (regulator), `LOAD`/`DRAIN` (mosfet), and the `TPS25810_CC_POL` /
  `_LD_DET_N` / `_UFP_N` pull-up signals (the very labels Track A is about
  *keeping* and placing well). B1c strips all of them.
- **Verdict: stop at B1b** (as predicted). Auto-named is the right gate — a name a
  human chose carries intent; an auto `Net-(…)` does not.

**Shared method for Track B**
1. Thread `net_pins` (or a precomputed `net_degree` / `net_is_local` map) from
   `analyze` → the placers (`place_pull_resistors:225`, `place_pullup_bank:295`,
   `twin_pullup`) → `pullup_vertical`. Add a `label=True/False` (or
   `suppress_label` predicate) kwarg; default `True` keeps current behavior so the
   change is opt-in and byte-stable until switched on per-fixture.
2. Flip on for the synthetic + cluster fixtures; re-run `clutter_floor.py`.
3. **Tighten the DEBT entries** in `clutter_floor.py:71` for whatever clears.
4. Eyeball every fixture render; confirm no net that needs a name lost it.
5. Run the netlist-whole check (the suppression must be cosmetic-only — a wired
   net stays one net; an unwired/deg-1 net stays isolated).

**Why this is the right primitive:** the issue doc calls the labels "spurious …
causing a lot of unintended soft errors," and the data confirms it — most boxed
labels name nets that are dangling or fully local. This is a recogniser/emit
policy, not a geometry fight.

---

## Track A — fan the pull-ups down (case a, solar_charger-style)

The hand reference (solar_charger.pdf, U5 region) draws the FAULT/LD_DET/UFP/POL
pulls as a **vertical column displaced outboard**: each signal exits the pin
horizontally, the R taps *up* to a shared `+3V0` rail at the top, the signal wire
**continues past the R to a net label placed beyond the column**, well clear of
every body. Our generator instead stands each R directly outboard of its pin at a
fixed/stepped gap and anchors the label *between* pin and R — the collision.

Two structural moves, each its own experiment; A2 is the keystone.

### E-A0 — pull-DOWN orientation (rail = GND ⇒ rail-down). *DONE — 2026-06-21.*
*(User catch on the u4 render: R12 is a pull-down — tied to GND — and should point
down.)* **Where the polarity is decided:** recognition (`auto.py:489–522`) already
records it — a 2-pin R is classified by which net is a rail, and the appendage is
emitted `{"kind":"pullup", "rail": rail or gnd}`; for R12 that's `rail="GND"`. The
**gap was in placement**: both `place_pull_resistors` (`placer.py:269`) and
`place_single_edge_spread` (`placer.py:631`, the path the *chosen* u4 build takes)
called `pullup_vertical` with the default `rail_down=False` regardless of polarity,
so a GND pull was drawn rail-**up** with its GND glyph on top.
- **Fix:** pass `rail_down=_is_gnd_net(rail_net)` in both placers (the `rail_down`
  branch in `pullup_vertical` was previously unused — both call sites are new). Added
  a one-grid stub under the R's rail pin so the GND glyph clears the R's horizontal
  value field (else a HARD `power_symbol`-over-`50K` graze, 1.14 mm²).
- **Measured:** u4 R12 now hangs down (GND-down), freeing the space above for the OUT
  decaps; u4 stays `(0,0,1)`, lex `(0,1,1,4)→(0,1,1,2)`, `unconnected=0` (still
  wired). powertree's GND pull also rail-down, **elec clean** (netlist whole). u3 R1
  (GND) rail-down too → +1 value graze in the data-blocked floater region (`value
  5→6`, debt bumped) — correct orientation, incidental crowding on the broken cut.
  6 synthetic fixtures byte-identical; only powertree (its GND pull) changed.
- **Note for A1/A2:** this only fixes *orientation*. The OUT-decap column still grazes
  (soft `C21`/`0.1uF`), which the density fan-down (A1) addresses.

### E-A2 — anchor the label at the OUTBOARD end of the signal wire (past the R). *Keystone.*
- **Premise correction:** the issue doc says "the anchor stays at the pin tip `T`
  (it must, to connect electrically)." That is over-constrained — a net label
  connects anywhere on the net's wire. In `pullup_vertical` the signal wire runs
  `T → knee → R.signal_pin`. Extend it one segment past the R into open space and
  anchor the label *there*.
- **Mechanism:** in `pullup_vertical` (`motifs.py:1318`), after the R is placed,
  compute `L = R_far_x + label_clearance` along the outward axis, append a short
  wire stub `R.signal_side → L`, and emit `LabelGlyph(at=L, …)` instead of `at=T`.
  This is exactly where solar_charger puts `TPS25810_FAULT_N`.
- **Predicted effect:** label clears the R body (no `label_inside_body`) and the
  pin name (no `label_over_pin`) because it now lives outboard of the whole
  appendage. Works for the *kept* labels (FAULT_N etc.) that Track B does NOT
  suppress.
- **Success:** u5 FAULT/LD_DET/UFP/POL labels read beyond the R column; in_body
  and over_pin contributions from those nets → 0; no new wire-crossing (the stub
  runs along the existing outward axis — check `crossing`/short detectors).
- **Risk:** widens the schematic; the stub could graze a stacked neighbor R in a
  tight bank → pair with A1's fan spacing.

### E-A1 — density-triggered fan-down (the "oracle solver" the user described).
- **Trigger:** per IC edge, `n = count(pull-ups sharing the edge)`. When the
  radial/stepped bank would collide (n above a threshold, or measured label-area
  overlap > 0), switch to the **fanned column** placement.
- **Spacing from the count (the oracle):**
  - `span = |y(top pin) − y(bottom pin)|` available on the edge;
  - `pitch = max(min_R_pitch, span / max(1, n−1))`;
  - column x = `T_x + o·base_gap`; stack the N resistors vertically at `pitch`,
    each signal routed horizontally from its pin to the column, **one shared rail
    glyph** at the column top (`+3V0`), labels via A2 beyond the column.
- **Where:** new `place_pullup_fan` in `placer.py` (sibling of `place_pullup_bank`
  at `:295`), dispatched from `auto.py:804` when the density test fires; otherwise
  keep `place_pullup_bank` (i2c, bq stay on their measured-good paths).
- **Success:** u5 right-edge reads like the reference (single rail, clean label
  column); clutter_floor u5 in_body/over_pin → 0; **bq + i2c byte-identical**
  (their dispatch branch is unchanged — assert this).
- **Measurement of "logical spacing":** render u5 and overlay against the
  solar_charger crop; the column pitch + rail consolidation are the eyeball
  acceptance, the collision counts are the ratchet.

### E-A3 — bigger standoff only (the issue doc's option 1), as a cheap baseline.
- **Rule:** bump `gap` in `place_pull_resistors` / `pullup_vertical` so the label
  fits *between* pin and R (no relocation).
- **Purpose:** measure the floor — how much of the HARD count a pure-standoff
  change buys vs. the full fan-down, to justify A1/A2's complexity. Likely partial
  (the label still sits on the outward axis); run it to quantify, then prefer A2.

---

## Track C — the irreducible at-pin graze (case c)

`SDA`/`SCL`/`INT` are correctly placed, user-named, outward-growing labels; the
~2.27 mm² graze is intrinsic to anchoring at a pin whose name occupies the spot.

### E-C1 — micro-nudge the anchor (optional, low priority).
- Slide the label anchor one grid (1.27 mm) along the wire away from the pin name
  before it reaches the R. Measure whether the graze clears without crossing.
- **Default recommendation: accept (c).** Track A2 (label-at-far-end) already
  moves these off the pin name as a side effect *if* applied to the twin/bank
  paths — so C may close for free once A2 lands. Re-measure after A2 before
  spending effort here.

---

## Decision / sequencing

1. **E-B1a** (deg-1 suppression) — zero-risk, clears u5 HARD 3→0 by itself.
2. **E-B1b** (local-net suppression) — clears u4 SOFT 2→0; verify named nets kept.
3. **E-A2** (label-at-far-end) + **E-A1** (density fan-down) — the structural
   correctness for the *kept* labels (FAULT_N…), matches solar_charger; gate on
   bq/i2c byte-stability.
4. Re-measure **C**; accept if A2 already cleared the grazes.

Each step: re-run `clutter_floor.py`, tighten the DEBT entry it clears, eyeball
the render, and confirm netlist-whole + bq/i2c byte-identical. Track B is
recogniser policy (low risk, high payoff); Track A is geometry (higher payoff on
legibility, gated by the synthetic showcase's byte-stability).
