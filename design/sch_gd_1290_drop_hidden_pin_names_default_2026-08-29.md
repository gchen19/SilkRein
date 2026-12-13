# SR-1290 — `drop_hidden_pin_names` becomes the production default

The implementation lane for the decision recorded in SR-1260
(`design/sch_gd_1260_soft_tier_adjudication_2026-08-29.md`). Measured on
`main` at `c095803b`, i.e. **after SR-1288** landed the mirrored-caption fix, so
none of these numbers are contaminated by that ruler change.

---

## The change

`score_schematic`'s `drop_hidden_pin_names` used to default to "follow
`faithful_pin_text`", which itself defaults False. It now defaults **True**.
`drop_hidden_pin_names=False` is preserved as the pre-SR-1290 escape hatch.

A symbol carrying `(pin_names (hide yes))` renders no pin-name glyph. The
default pool registered a PIN_TEXT keepout there anyway, so a wire crossing
blank canvas scored `wire_over_pin_text` SOFT. SR-692 already singled this flag
out as *the* faithful behaviour an emission-deciding gate may take, for exactly
this reason: "a gate scoring against phantom pin text judges its own output
against a sheet nobody receives."

Three call sites are aligned in the same commit, because after the flip a pool
and the score taken on it would otherwise describe different sheets:

| site | why |
|---|---|
| `glue.py` `_ship_lex_and_cost` | the cost pool must be the scored pool — otherwise the `spec is not None` branch prices a strict subset of what the `spec is None` branch prices |
| `schematic_inspect` ×2 | `resolve_item_names` looks violations' items up in the pool; `describe_schematic_region` lists obstacles to an agent. Listing a keepout for text the symbol hides sends the reader looking for ink that is not drawn |
| `schematic_refine` `_score` | goes through `score_pool`, which the `score_schematic` default cannot reach — without this the refine descent keeps optimizing against the phantom |

**Deliberately NOT changed:** `build_pool_from_sch`'s own default.
`obstacle_pool_from_geometry` carries a documented byte-identity contract —
"identical to `build_pool_from_sch(serialize(...))`" — and moving one side of
it alone breaks the contract. Aligning both is a larger lane; filed separately.

---

## Scoring delta (emission held fixed)

101 fixtures, ship frame, `emit_fixed` at the recorded combo, **one process,
one code version**, toggling only the flag:

```
                  before ->  after
  LETHAL             0   ->      0
  HARD               4   ->      4
  SOFT            1103   ->    430    (673 removed, 61.0 %)
  COSMETIC         620   ->    615

  wire_over_pin_text   739 -> 274
  label_over_pin_text  303 ->  95
  critical_attach_far   60 ->  60
  inter_net_label_ovl    1 ->   1

  fixtures whose LETHAL/HARD moved:  0   <- on all 101
  fixtures whose SOFT moved:        72
```

Measuring both columns in one process matters: an earlier run of this census
imported the module before the flip and kept running after it, which can mix
two code frames inside one measurement. The A/B above cannot — it holds the
interpreter and the artifact fixed and changes one argument.

---

## `beats_reference` was comparing two different rulers

The scorecard's own artifact score (`_serialize_and_score`) has passed
`faithful_pin_text=True` since 2026-06-19. The **hand reference** it is
compared against (`scorecard.py`, the `hand_score` used for
`s8.reference` / `beats_reference`) did **not** — it relied on the default.

So `beats_reference` charged the machine a faithful score and the human a
phantom-inflated one. Measured across the 18 hand references:

```
  hand references whose lex was inflated by phantoms: 17/18
  total SOFT on the human side:  159 -> 26
  LETHAL/HARD moved:               0
```

e.g. `mosfet_gate_drive` (0,0,**12**,3) → (0,0,**0**,3);
`signal_bus_crossing` (0,0,**12**,0) → (0,0,**0**,0);
`flasher_astable` (0,1,**12**,8) → (0,1,**0**,8).

The flip removes the handicap: both sides now use one ruler. Note this is a
*different* hand-scoring path from `hand_reference_metrics`, which already
passed `faithful_pin_text=True` — so **`_HAND_GOLD` was always faithful and is
unaffected**; only the live `beats_reference` comparison was skewed. Two hand
scorers with two rulers is the `sch_gd_two_emit_frames` hazard in another
costume.

---

## Emission moves — this is not a measurement-only change

The refine passes score through `score_schematic` (`glue`'s `_score_fn` and
`_ship_lex_and_cost`), so removing the phantom changes what refine accepts.
First observed instance: `bjt_current_mirror`'s `IOUT` label moves 1.27 mm
(`165.10` → `163.83`) — the pass no longer pays to dodge a keepout that
defends nothing.

That is why this lane needs the **full** train and a golden re-record, and why
SR-1260 shipped the decision without the flip.

`_GD_FLOOR` moves only insofar as emission moves: the scorecard already scored
faithfully, so the flip changes the artifact it measures, not the ruler it
measures with. Slots [0:2] are the hard ratchet (and a lethal/HARD
*improvement* also fails, forcing the win to be locked in); slots [2:4] are
report-only.

---

## Retest

```bash
cd kicad_mcp
.venv/bin/python -m pytest tests/test_golden_harness.py -q -n 8 --dist=loadfile
SCH_GD_UPDATE_GOLDENS=1 .venv/bin/python -m pytest tests/test_golden_harness.py -q   # re-record
scripts/sch_gd_gate_train.sh                       # FULL — mandatory for this lane
../.github/lint_ratchet.py --vs-base origin/main
```
