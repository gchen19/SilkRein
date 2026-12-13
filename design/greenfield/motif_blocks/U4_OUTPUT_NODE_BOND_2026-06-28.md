# U4 buck output node bonded — L3.2/U4.5 unbonded gap CLOSED (item A)

**Branch:** `greenfield-sch-motifs` · file: `experiments/greenfield_sch/motifs.py`
(`buck_output_stage`, full-bridge path). Eval: `_eval_corpus.py oracle` / `diag`.

## Symptom

`_eval_corpus.py` reported **U4 `(0,0,2,9)` but `netlist_ok=False`** — 0 lethal / 0 hard,
yet a netlist break. `diag` localized it:

```
spec_only  ({C21.1, C22.1, L3.2, TP6.1, U4.5})          # one rail node expected
emit_only  ({L3.2, U4.5}) , ({C21.1, C22.1, TP6.1})     # emit split into TWO islands
```

The `+3V0` output rail fragmented: the inductor-output / VOUT-pin node `{L3.2, U4.5}` was
**wired but unnamed**, while the output caps + test point `{C21, C22, TP6}` carried the
`+3V0` name on a remote by-name band. Two nets, no merge.

This was the root cause of the "item A oracle 1-crossing" symptom in the kickoff: because the
**default** was netlist-BROKEN, the oracle was forced toward the only netlist-whole strategy
(`route_vconf=relocate`, `(1,0,3,10)` — 1 lethal), then the kicad-cli backstop found *that*
broken too and fell back to the broken default. Fixing coverage dissolves the whole chain.

## Root cause

In `buck_output_stage`'s full-bridge path, `_emit_bridge_leg` for the rail leg **wires** the
VOUT pin → inductor (returns `True`) and places **no** `+3V0` glyph — it relies on "the bridged
pin carrying the rail name via its own glyph." On a **crowded-VOUT buck** (`vout_pin == rail_pin`;
the VOUT edge is shared with EN/RSEL + R12/R13, so the caps fan to a remote band and tie back BY
NAME, not by a wire to the pin) that glyph never lands on the pin. The `rail_wired` return was
**captured but never used** — the smoking gun.

`+3V0` is not a recognized power net (`power_symbol_for('+3V0') is None`), so the rail name is a
local `LabelGlyph`; an unnamed wired node simply auto-names and islands off it.

## Fix (motifs.py, full-bridge path)

```python
if rail_wired and vout_pin == rail_pin:
    _rail_marker_outboard(geom, l_rail_end, (0.0, -1.0), rail_net)
```

When the rail leg wired AND it's a crowded buck, anchor the rail name on the inductor's rail end
(a `+3V0` marker up off `l_rail_end`) so the bridge node unifies with the by-name cap band.
Symmetric with the fall-through marker `_emit_bridge_leg` already places when it labels.

**Gated on the crowded buck** (`vout_pin == rail_pin`): a BOOST (U2) names its VIN rail leg via
the bypass caps and puts VOUT on a separate pin, so it needs no extra marker. Without the gate the
fix also re-named U2's VIN node (redundant-but-correct, but byte-changing); with it, U2 is
byte-identical.

## Verification

- `_eval_corpus.py oracle`: **U4 `(0,0,2,9)` netlist_ok=True** (was False), no backstop fallback —
  the default itself is now netlist-whole. Corpus totals lethal=0 hard=0, every cluster
  `netlist_ok=True`.
- `diag`: U4 netlist diff **empty** (no spec_only/emit_only partitions).
- Byte-identity: U2/U3/U5/toy SHA-256 unchanged with vs. without the fix; only U4 changes.
- Floors: `erc_floor` cluster_u4 `netlist_ok=True [COMPLETE]`; `clutter_floor` u4 all zeros
  (no clutter from the marker); `oracle_floor` SEMANTIC FLOOR OK.
- Eyeball (`renders/evalcorpus-U4/p.png`): the `+3V0` marker sits cleanly above L3; the rail is
  one unified node (bridge → OUT → C21/C22 → TP6/TP1).

## Note — the "never ship worse than default" guard is now moot

The kickoff proposed an oracle guard as the cheap win. With the coverage gap fixed, the default
is netlist-whole AND 0-lethal, so the oracle keeps it on the tie and U4 ships clean — the guard
would have shipped the *broken* default. Root-cause fix supersedes it; the guard remains a
reasonable future backstop but is not needed for U4.
