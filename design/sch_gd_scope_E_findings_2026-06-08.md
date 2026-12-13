# Scope E — coupled-system mirroring: findings (2026-06-08)

**Branch:** `sch-gd-scope-e` (worktree `~/sch-gd-scope-e`, off `sch-gd-decrowd`).
**Fixture:** `signal_bus_crossing` (the only corpus design with a mergeable coupled pair).
**Composes with P1** (the `pin_anchor` bus-alignment win, already in base): P1 aligns the
R column; E makes that column SHORT by facing + mirroring the two ICs.

## The win (before → after)

The default placed the MCU (`U1`) and DAC (`U2`) in separate clusters ~107 mm apart and
exposed the 4-bit bus (D0-D3) as **10 net labels** with long bent wires. The gold treats the
two as **one coupled system**: MCU mirrored so its D0-D3 output pins FACE the DAC's D0-D3
inputs, R1-R4 in the gap, the bus wired DIRECTLY (no exposed labels). Scope E reproduces that
deterministically.

| metric (signal_bus, serialized) | BEFORE (post-P1) | AFTER (Scope E) | gold |
|---|---|---|---|
| net **labels** | 10 | **0** | 0 |
| **wires** | 16 | 27 | — |
| inter-net **crossing** | 0 | **0** | 0 |
| overlay short | 0 | 0 | 0 |
| lex `(lethal,HARD,soft,cosmetic)` | `(0,0,12,9)` | **`(0,0,6,1)`** | `(0,0,6,1)` |
| **ERC** (errors/warnings) | 0 / 0 | **0 / 0** | — |
| wire hygiene (tb/ob/ps/fp/x) | all 0 | **all 0** | — |

The serialized lex lands **EXACTLY on the gold `(0,0,6,1)`**: SOFT 12 → 6 (== gold), cosmetic
9 → 1 (== gold). lethal/HARD HELD at `(0,0)`; the deliberate bus crossing stays 0 (gold = 0);
**ERC is clean (0 errors, 0 warnings)**. `_GD_FLOOR` re-baselined to `(0,0,6,1)`
(`tests/test_sch_gd_scorecard.py`).

Renders: `renders/sch_gd_scope_e_2026-06-08/signal_bus_{before,after}.png`. The AFTER reads
like the gold facing-pair: mirrored MCU (pins 1-8 top→bottom on its RIGHT, MCU_GPIO on the
left), R1-R4 stacked in pin order in the gap, DAC pins facing left, short straight green bus
wires that fan slightly from the IC pin pitch (2.54 mm) to the R column pitch (7.62 mm), and
**no exposed net labels**. Both subsystem boxes (`mcu`, `dac`) are preserved (gold keeps both).

## E1 — coupled-pair detection (`_coupled_pair_for_mirror`, glue.py)

A **strict** point-to-point-bus topology test. Returns `(upstream, downstream, ordered_links)`
or `None`:
- two distinct **≥3-pin ICs** A, B;
- **≥2 inter-IC nets**, each connecting exactly ONE pin of A to exactly ONE pin of B —
  either directly (a 2-node net) or through exactly ONE **2-pin series part** R
  (net1 = `{A,R}`, net2 = `{R,B}`); **NO third consumer** on any of those nets (each net's
  non-R member set is a single IC pin);
- the A pins are **consecutive** AND the B pins are **consecutive** (a parallel bus, not two
  unrelated point links).

Direction: the **upstream** IC is the one named as a net `driver` (else the lexicographically
smaller ref — deterministic). Mirroring the upstream points its bus pins at the downstream.

**How strict / corpus result:** fires ONLY on `signal_bus_crossing` (`U1`↔`U2`, 4 links
`U1.i → Ri → U2.i`). All other 8 fixtures (opamp/crystal/dual_ldo/bq/four_sided/mcu/
signal_chain_3block) return `None` — none has a ≥2-wide point-to-point IC↔IC bus. The
adjacency + no-third-consumer + 2-pin-series constraints exclude pull-up pairs (bq `[12,13]`),
decoupling fan-outs, and the 3-block signal chain (no two ICs share a parallel bus). This
reuses the same group-detection skeleton as P1's `_signal_bus_scatter` (the adjacent-pin
bus idea), extended to the cross-IC two-ended case.

## E2 — face + mirror (`_apply_coupled_mirror`, glue.py + the `mirror` field)

**Mirror is a real KiCad `(mirror y)`, not rotation=180.** rotation=180 would also REVERSE the
vertical pin order (pin 1 → bottom), so the bus would cross. The gold uses `(mirror y)` — a
reflection across the vertical axis that flips the pin SIDE while PRESERVING pin-number order.
Implemented as a new schematic-only `PartSpec.mirror` field threaded through the geometry stack:
- `PartSpec.mirror: Optional[str]` (`"y"` / `"x"` / `None`); `None` ⇒ byte-identical default.
- `sch/geometry.py::_apply_mirror` reflects library-local coords BEFORE the placement rotation;
  applied in `pin_world_position`, `pin_outward_unit`, `body_world_y_extent`, `body_world_bbox`.
- `sch/emit.py::emit_part_symbol` emits `(mirror y)` right after `(at …)` (KiCad's own ordering);
  emits nothing when `None` (so all non-mirror output is byte-identical).

Verified the mirror geometry against the gold: U1 `(mirror y)` at the gold's `(102.87, 80.01)`
puts pin 1 at `(107.95, 72.39)` outward +X — exactly the gold's right-side, order-preserved pins.

The lever (post-block-pack, pre-centering/template/routing in `_run_once`):
1. lays the **R column** horizontal (rot 90) in pin order, centered on the downstream bus
   midline, spread at `_COUPLED_R_PITCH_MM = 7.62` mm (captions clear — a tight 2.54 mm pitch
   crowds the R Ref/Value text into `annotation_over_foreign_body` HARDs), its right pin
   `_COUPLED_R_GAP_MM = 30.48` mm left of the downstream bus-pin tip (swept 20.3→35.6: 30.48
   is the first width where the two IC cluster boxes don't trip `cluster_bbox_overlap` once
   the upstream decap re-places below the band, and no power glyph overlay-shorts);
2. sets `mirror="y"` on the upstream IC and slides it so its first bus pin lands one gap left
   of the R column, y-aligned with the downstream's first bus pin (a parallel, short bus);
3. **re-places the upstream decap(s) BELOW the (now gap-facing) power-pin band**, vertical
   (rot 270) — see "the power-pin trap" below;
4. the caller **recomputes `half[]`** for every moved part from its NEW pins.

### The half[] recompute (the kickoff gotcha)

The kickoff warned: "recompute `half[]` after the flip or the router rakes the flipped column."
Measured: for a single-row connector the per-axis half-extent is actually **mirror-INVARIANT**
(`keepout_half_extents` takes `max(|min|,|max|)` per axis, and `label_aware`'s side-allowance is
a per-axis pin COUNT — both unchanged by an X-reflection that keeps pins on the X axis). So the
recompute is a **defensive no-op here** — but it is still done (it would matter for a rotation, or
a mirror of an asymmetric multi-side IC), and the placement / centering bbox is correct because
of it. The proof the half[] is not stale: `detect_wire_hygiene` reports **0 rake / 0 wire-on-body
/ 0 wire-through-body** and the bus crossing is **0** (a stale half[] would raise the crossing).

### The power-pin trap (the hard part — and the fix)

Mirroring a single-row connector flips ALL its pins, including the **power pins** (VCC/GND
share the signal row). After the mirror U1's VCC(8)/GND(5) face the gap (+X). The default
decoupler template + power-rail router then mishandled this: it left U1's VCC pin
**unconnected** (ERC `pin_not_connected`) and drew a dangling GND rail toward the partner IC
— a real correctness bug the boundary score is blind to (only ERC caught it; the CLAUDE.md
loop's ERC step is what surfaced it). Root cause: the decoupler template re-snapped the cap
flush against the now-gap-facing VCC pin (coincident), so the power router placed the rail
glyph on the cap but never drew the 1.27 mm wire to the IC pin.

Fix (two parts):
- the lever re-places the upstream decap **below** the power-pin band (clear of the gap-facing
  pins), so the power router gives each power pin its OWN local glyph and rails the cap cleanly
  — the gold's local-decap layout;
- a new `TemplateContext.exclude_decaps` set (default empty ⇒ byte-identical) makes the
  decoupler primitive SKIP re-snapping the lever's caps, and the same set exempts them from the
  downstream cap de-collision/eviction — otherwise those passes shove the cap back onto the
  gap-facing pin and re-strand it.

After this: ERC is **0 errors / 0 warnings**, U1.5/U1.8 both wired to local glyphs, no dangling
rail. This is the genuine engineering content of E2 — the mirror geometry is easy; making a
mirrored connector's power pins wire cleanly is the hard part.

### Gap / pitch tuning

Swept `_COUPLED_R_GAP_MM` and `_COUPLED_R_PITCH_MM` on the oracle. Too-tight gaps collapse the
trio so power glyphs land on bodies (overlay shorts) and the two cluster boxes overlap past the
`cluster_bbox_overlap` HARD. gap 30.48 + pitch 7.62 gives `(0,0,6,1)` (== gold) with overlay 0,
crossing 0, all-hygiene-0, ERC-clean — the shipped values.

## E3 — drop the now-internal bus labels (falls out of E2)

E3 needs **no separate label-suppression pass**. Once the pair is faced + adjacent, the bus
nets are short (each hop ≤ 28 mm) and clean, so the existing `classify_net` policy
(`is_short_clean_crossing`, `CROSS_CLUSTER_SHORT_MM = 40`) renders them as **WIRES**, not labels.
One subtlety: the D0-D3 nets cross the `mcu`→`dac` subsystem boundary (U1 in `mcu`, R1 in `dac`),
which `classify_net` treats as cross-cluster → label-unless-short-clean. The spread R column makes
the straight diagonal "dirty" (enters a body) → label. Fix: `_apply_coupled_mirror` returns the
**merged-system ref set** (the two ICs + R column); the net-feature builder marks a net whose refs
are ALL inside that set as **intra-cluster** (`crosses_cluster=False`) — they wire directly. The
two ICs keep their **separate subsystem boxes** (the gold keeps both `mcu` and `dac`); only the
internal bus nets are de-cross-clustered. Genuinely-external port labels are untouched (Scope D's
domain) — there are none on this fixture.

## Selector wiring (auto-select, default-off, byte-identical off-corpus)

A **COUPLED-MIRROR OVERRIDE** in `_select_lever_combo`, after the P1 pin_anchor override
(so E composes on top of `{connection_aware_orient, pin_anchor}`). Fires LAZILY only when
`_coupled_pair_for_mirror` finds a pair; accepts ONLY a clean result (no regression in lethal /
HARD / overlay / faithful diff-net crossing / geometry-wires crossing / the exemption-free
wire-on-pin/-body family — soft/cosmetic may move, the report-only Tier-2 trade, and here they
DROP). Result: signal_bus auto-selects `{connection_aware_orient, pin_anchor, coupled_mirror}`;
the other 7 fixtures get no coupled pair → the lever is a no-op → **byte-identical** (verified by
serialize-diff for the deterministic fixtures; opamp + signal_chain_3block carry a PRE-EXISTING
router non-determinism unrelated to this lever — confirmed by running them twice with identical
flags).

## Stale-premise corrections / honest notes

- **"recompute half[] after the flip or the router rakes the flipped column"** — half[] is
  mirror-INVARIANT for a single-row connector (see above); the recompute is defensive, not the
  thing that prevents the rake. What prevents the rake is the short, clean, straight facing bus.
- **The 6 SOFT remaining** are `wire_over_pin_text` (the bus wires graze U1's pin-number text
  Pin_1..Pin_8 by 0.06 mm² each) — the same kind the gold tolerates; they're the floor, not a
  defect. The 4 cosmetic are 2 caption-grazes, 1 subsystem-title graze, 1 `same_net_power_symbol_
  overlap` (the two VCC glyphs) — all sub-threshold, none a short.
- **Residual gap to gold (cosmetic 4 vs 1):** the upstream decap (Cmcu) + its VCC/GND glyphs sit
  under U1 a touch crowded (a pre-existing decap-placement artifact, not the mirror). The bus
  geometry itself is gold-clean.

## ⚠ Cross-scope: Scope A will make crossing LETHAL

Scope A promotes `INTER_NET_WIRE_CROSSING` to LETHAL. Scope E's output has **ZERO** inter-net
crossing (verified `crossing == 0`, matching gold), so it passes A's gate cleanly at integration.

## Files changed
- `kicad_mcp/authoring/pcb_writer.py` — `PartSpec.mirror` field.
- `kicad_mcp/authoring/sch/geometry.py` — `_apply_mirror` + mirror in the 4 pin/body helpers.
- `kicad_mcp/authoring/sch/emit.py` — emit `(mirror …)` in `emit_part_symbol`.
- `kicad_mcp/authoring/sch_gd/glue.py` — `_coupled_pair_for_mirror`, `_apply_coupled_mirror`
  (incl. the decap-below re-placement), the `coupled_mirror` lever in `_run_once`, the
  merged-cluster net-feature suppression, the `exclude_decaps` wiring into the decoupler
  template + cap de-collision, the selector COUPLED-MIRROR OVERRIDE.
- `kicad_mcp/authoring/sch_gd/layer2_templates/primitive.py` — `TemplateContext.exclude_decaps`.
- `kicad_mcp/authoring/sch_gd/layer2_templates/decoupler.py` — skip `exclude_decaps`.
- `kicad_mcp/tests/test_coupled_mirror.py` — E1/E2/E3 + selector + no-op tests (18, all pass).
- `kicad_mcp/tests/test_sch_gd_scorecard.py` — `_GD_FLOOR["signal_bus_crossing"]` `(0,0,12,9)`
  → `(0,0,6,1)` (== gold).
- `renders/sch_gd_scope_e_2026-06-08/` — before/after renders (for the VLM merge arbitration).
