# S0 — stitch-net census (result)

**Status: GREEN, deterministic.** Reproduce from `kicad_mcp/`:
`.venv/bin/python ../experiments/greenfield_sch/stitch_census.py` (self-gating — `sys.exit(1)`
on any tier-count or reconcile drift; the gate values live in `_EXPECTED`).

Board: **115 parts, 114 nets, 12 clusters.** No schematic emitted (analysis only).

## Net-scope taxonomy (the forward classifier the emitter will use)
| Tier | Count | → stitch primitive | basis |
|---|---|---|---|
| `GLOBAL_SIGNAL` | 24 | **global label** | source `net_style='global'`, `direction='in'` — the human's own choice |
| `POWER` | 8 | **power symbol** | `GND`, `+3V0`, `+3V0_Display`, `+5V`, `+VSYS`, `+BATT`, `VBUS`, `+VDC` |
| `SPLIT` | 3 | **reconcile → named** | U3 pins on isolated nets whose real named net is elsewhere |
| `AUTONAMED_CROSS` | 7 | **label (auto-name)** | whole 2-node cross-cluster `Net-(X-PadN)` |
| `NAMED_CROSS_NOSTYLE` | 0 | — | (none — every named cross net carries a style) |
| `LOCAL` | 72 | plain wire / local label | single-cluster |

The classifier needs **no heuristics for the signal tier** — the source `net_style` already
encodes it. solar_charger is all-`global` (no hierarchical labels), matching the working 4b-3
R9 default → **flat mode is the faithful first target** (SCOPE S1/S2).

## Key result — board-wide reconcile beats the local one
`reconcile_split_pin_nets`, run on the **whole board**, merges **3** isolated U3 pins:
```
Net-(U3-Pad10) -> BQ25622_STAT
Net-(U3-Pad11) -> BQ25622_INT     <-- NOT caught by the u3-local reconcile barrier
Net-(U3-Pad14) -> BQ25622_CE
```
SPLIT → **0** after reconcile.

The reconcile *barrier* I shipped earlier (build_subspec, per-cluster) only fixed **STAT + CE**
— it **missed U3.INT** because `BQ25622_INT`'s named net has nodes only in `j1`/`u1`, so it is
absent from u3's isolated cut and there was nothing to merge into. Run board-wide, the named
net is present and U3.INT merges correctly. **No product code changed** — same
`reconcile_split_pin_nets`, broader input. This confirms the SCOPE hypothesis: stitching
(board-wide connectivity) **subsumes and improves** the local reconcile, and is the right place
for the split-net repair to live permanently.

## The 7 `AUTONAMED_CROSS` nets are *whole*, not split
`Net-(C28-Pad2)`, `Net-(D4-Pad2)`, `Net-(J8-Pad5..8)`, `Net-(U2-Pad7)` — all 2-node
cross-cluster, both endpoints present (caps/diodes/connectors, which reconcile correctly leaves
alone — it only repairs ≥3-pin IC anchor pins). They are electrically correct already; stitching
just needs to emit a label with the auto-name on each sheet (KiCad binds by name). They are
*ugly* (auto-names), not *broken* — a later polish slice could give them readable local names.

## Implication for the next slices
- **S1/S2 = flat mode**, global labels for the 24 signals + power symbols for the 8 rails +
  labels for the 7 autonamed nets. No hierarchical plumbing needed for fidelity.
- **Run the board-wide reconcile before cutting** so all 12 sheets see U3's STAT/INT/CE as their
  real named nets — this is what should make the stitched u3 *more* connected than standalone
  (the data-block partially dissolves once cross-sheet nets exist).
- Correctness bar for S2 stays: stitched full-board netlist == original extracted netlist.
