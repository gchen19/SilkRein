# sch_gd schematic-writing — next-session kickoff (2026-06-16)

**Read this with the 6/15c kickoff** (`sch_gd_next_session_kickoff_2026-06-15c.md`,
on this branch). 15c set the goal and it still holds: **emitted-schematic LEGIBILITY,
judged by eye against the hand-authored references, is THE goal — the lex is a proxy
that has been over-trusted.** This doc updates the punch list after the 6/16 session
landed the value-on-body fix and reframes a couple of items.

Branch `sch-gd-streamline-phase0` (PR SR-61). Tip `09d6238`.

## What landed this session (6/16)
- `2b4c72e` — **value/ref text now renders HORIZONTAL** regardless of body rotation
  (kickoff 15c #3). Root cause: KiCad renders a property's text at
  `symbol_rot + field_angle`, so a 90°/270°-rotated R/C with the emitter's hard-coded
  field angle `0` rendered its Value/Reference VERTICAL, piling it across the body and
  wires. Fix = a **final-emit-only `horizontal_fields` flag** (default OFF; opt-in only
  at `sch_writer.build_sch` + `golden.SERIALIZE_KW`). Kept OUT of every score-gated
  serialization so placement stays byte-identical (changing `emit_part_symbol`
  unconditionally feeds the refine passes → reflow → measured to add 2 wire lethals on
  crystal_rotated). Goldens regenerated **angle-only** (72 flips / 12 fixtures, zero
  geometry change).
- `0976b48` + `09d6238` — perf merge (in-memory pierce score + grid `score_pool`) +
  cleanup. Byte-identical; not relevant to legibility.
- **Full gate GREEN by real runs** (unloaded box, isolated venv): scorecard+floor+golden
  208, registry 24, scaffold 222 incl. determinism-across-hash-seeds.

Render to look at: `kicad_mcp/renders/streamline/corpus-20260616-fieldangle-final/`
(the SHIPPED horizontal output). Side-by-side hand refs:
`kicad_mcp/renders/streamline/handref-20260615-compare/`. **Open the PNGs.**

## THE KEYSTONE — make the metric track the eye (do FIRST)
The 6/16 fix made this gap sharp and concrete: the production floor
(`test_sch_gd_corpus_lethal_floor` → `serialized_lex` → `_serialized_lex` →
`serialize_to_file` with `horizontal_fields=False`) scores the **vertical / internal**
artifact, but we now **ship horizontal**. The floor is therefore BLIND to text/label
collisions in the artifact users actually get. Until the gate scores what ships, "green"
keeps lying (the project has relearned this every kickoff).

Fix: promote the diag-only eyeball detectors — `pin_text_pile`, `annotation_stack`,
value/ref/label-overlap, `wire_over_pin_text` — into a **real legibility gate keyed to
each hand-ref's count** (every hand ref renders ~clean, so the floor is legitimately ~0),
scoring the **shipped (horizontal)** artifact. EYEBALL each fixture when tightening (the
rotation-revert lesson: a metric drop can hide a connectivity break).
*(Tractable; gates everything below — without it you can't honestly measure the rest.)*

## Priority order (worst-first, legibility)

### P1 — Clear the 3 horizontal-annotation HARD grazes (debt from this session)
`bus_with_third_consumer`, `diff_pair_mirror`, `i2c_bidir_ports` each gained **+1 HARD
annotation-graze** when text went horizontal (wider text grazes a stacked neighbor),
currently invisible to the vertical floor. Fix: de-conflict horizontal annotations in
the placer (`serialize.py` `_annotation_overrides`), THEN flip the floor to score the
horizontal artifact (ties to the keystone). Verify against the hand refs by eye.
*(Tractable. This is the direct debt of `2b4c72e`.)*

### P2 — Net-label / pin-label over IC pins (15c #4)
Eyeball-confirmed 6/16: `VDD_3V3` over U1/U2 pins (dual_ldo_power_tree),
`GPIO`/`SENSE` over U1 pins (mosfet_gate_drive), `+3V3` over R1 (i2c / indicator).
Label-placement de-confliction against pins. *(Tractable.)*

### P3 — regulator vertical over-stretch + top label pile (15c #2)
`VIN/VIN/VIN` stacked on the power pins; the FB-divider + PG-indicator chain strung into
a near-full-sheet vertical span while the VOUT caps strand at the bottom. Needs (a)
net-label de-confliction at the IC power pins, (b) tighter vertical placement of the
divider/indicator chain. The hand ref is compact. *(Tractable-ish, fixture-specific.)*

### P4 — four_sided QFN pin-name pile (15c #1 — DECIDE THE APPROACH FIRST)
The 16 pin names render piled inside the 15.24 mm body. **Reframed 6/16: this is SYMBOL
geometry, and the HAND REF SHARES THE IDENTICAL PILE** — so "hand-ref parity" does NOT
define the fix (fixing it makes us *better* than the hand ref, which is fine, but the
hand ref is no longer the bar for this one item). The symbol's `_lib_symbols` block lives
in `kicad_mcp/tests/datasets/hand_authored_references/four_sided_chip/spec.json`
(`QFN16_SYM:QFN16`, rectangle -7.62..7.62, pins at radius 10.16, names drawn inboard).
Three options, none free:
  1. Enlarge the body so inboard names fit — but this MOVES pin connection points →
     cascades into placement/routing for every fixture using the symbol. Riskiest.
  2. Hide the pin names (`pin_names (hide yes)`) — loses functional labels.
  3. Draw names OUTBOARD of the pins.
*(Research-grade; pick an approach + assess the cascade before starting.)*

### P5 — Global cram / sheet usage (15c #5)
Every fixture packs into a tiny central region of the A4 sheet; the hand refs spread out
and give labels somewhere to go. The placer/centering is too tight — needs inter-cluster
whitespace. Interacts with P1/P2/P3. *(Research-grade — placement-density tuning.)*

## Root-cause / file map (so you don't re-derive it)
- **Field-angle render rule:** the parser models KiCad's combined orientation at
  `obstacle_pool_parser._register_symbol_property_text` ~L806: `eff_rot=(rot+symbol_rot)%360`.
  The emitter sets the field angle in `sch/emit.py emit_part_symbol` (the `prop_angle` /
  `horizontal_fields` block). `serialize.py serialize(horizontal_fields=...)` threads it.
- **Annotation placement (where P1/P2 de-confliction lives):** `serialize.py`
  `_annotation_overrides` (occupancy-aware ref/val placement) + `sch/text_layout.py`
  `property_offsets`. The placer already models annotations as horizontal
  (`annotation_text_bbox(rotation_deg=0)`), which is WHY the horizontal emit aligns with
  it — but it doesn't fully de-conflict when text is wide (the P1 grazes).
- **The floor / what to make honest:** `tests/test_sch_gd_corpus_lethal_floor.py`,
  `verification/invariants.serialized_lex`, `scoring._serialized_lex` (uses
  `serialize_to_file`, default `horizontal_fields=False`). Diag detectors live in the
  boundary scorer; `corpus_render` DIAG.md shows the eyeball-truth counts.

## Infra notes (learned the hard way 6/16)
- **Isolation that WORKS:** a dedicated `python -m venv .venv-gate` + `pip install -e
  kicad_mcp[dev]` (its own editable finder pinned to this worktree) — immune to the
  shared `.venv` editable-mapping being repointed by a concurrent session. This beats
  PYTHONPATH (the editable finder preempts PYTHONPATH). **Never touch the shared
  `~/SilkRoute/kicad_mcp/.venv` editable mapping** — a concurrent main-repo
  session depends on it, and auto-mode will (correctly) block edits to it.
- **Determinism test** (`test_pipeline_is_deterministic_across_hash_seeds`) self-contends
  (3 concurrent full-corpus runs) and blows its 2700 s/seed cap on a loaded box — it's
  the gate's tall pole. It PASSES on an unloaded box. For a quick determinism check on a
  busy box, emit `golden.emit_fixed` for all fixtures under `PYTHONHASHSEED` 1/2/3 and
  diff the hashes (fast, mapping-independent). Consider splitting it per-fixture or
  raising the cap.
- **Gate commands:** `scripts/sch_gd_gate_train.sh full` (set `PYTEST=<venv>/bin/pytest`).
  Or targeted: `pytest tests/test_sch_gd_scorecard.py tests/test_sch_gd_corpus_lethal_floor.py
  tests/test_golden_harness.py` (208), `tests/test_sch_gd_registry.py -m "slow or not slow"`
  (24), `tests/test_sch_gd_scaffold.py` (222).
- **Goldens:** `SCH_GD_UPDATE_GOLDENS=1 pytest tests/test_golden_harness.py::test_emit_golden_fast`
  regenerates `tests/goldens/sch_gd_emit/*.canon.sch`. After any legibility change, confirm
  the golden diff is what you expect and re-render the corpus + eyeball.

## Memory
`project_sch_gd_field_angle_horizontal_20260616.md` (the 6/16 fix + residuals),
`project_sch_gd_scoring_perf_20260616.md` (perf merge), and the feedback notes
`zero_wire_defects_and_render_diagnostics`, `dont_trust_lex_tuple_alone`,
`render_and_eyeball`.

**Recommended sequence:** keystone (honest gate) → P1 (clears the 6/16 debt and unblocks
honest measurement) → P2 → P3 → P4/P5 (research-grade). EYEBALL vs hand ref at every step;
the DIAG counts TRACK, the eye DECIDES done.
