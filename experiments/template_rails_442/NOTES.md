# #442 — draw a template's rails as wires, not labels

Follow-up to #437 (datasheet-shaped symbols + reference-design templates). The
#437 template placed the parts the way the datasheet figure does, but the router
still named every net of more than three pins with labels (`max_wire_fanout=3`
in `classify_net`), so the LT8640 drawing carried 22 labels and the figure's
VIN rail, switch node and output rail were label soup.

## What changed

- A new `draw` entry, `{"rail": "<net>", "axis": "h"|"v", "at_mm": <c>}`
  (`layer2_templates/user_rail.py`, documented in
  `kicad_mcp/docs/draw_grammar.md`). It draws one net as a comb: a straight
  trunk, every pin tapping onto it with at most one bend. The rail is clean
  (no body, no foreign pin, no earlier wire), all-or-nothing, capped in length
  (1.5× the pins' half-perimeter plus a stub allowance), named at one end of
  the trunk with the text pointing away from it, and runs after every placing
  entry. It declines, with a reason in `diagnostics`, when the parts are not
  pinned, the net is a power net or already drawn, or no clean rail exists.
- Nothing changes without a `rail` entry: the default emit is byte-identical
  (gate train, goldens untouched).
- `experiments/datasheet_motifs_437`: `realise(..., rail_rows=True)` puts a
  two-terminal part's row on its larger net, so the rail's pins share a row;
  `run_poc.py` writes one `rail` entry per signal net, largest first.

## Results (`run.py`, `results.json`)

ERC 0/0 and the netlist identical to the spec on every drawing.

| part | drawing | #437 L/H/S | labels | #442 L/H/S | labels |
|---|---|---|---|---|---|
| LMR33630 | datasheet symbol | 0/0/3 | 12 | 0/0/2 | 6 |
| LMR33630 | stock symbol | 0/1/1 | 11 | 0/1/6 | 7 |
| LT8640 | datasheet symbol | 0/1/3 | 22 | 0/1/3 | 13 |
| LT8640 | stock symbol | 0/11/3 | 25 | 0/1/2 | 21 |
| (shipped LMR33630 / LT8640, for reference) | | 0/1/3, 0/2/8 | 11, 22 | | |

No drawing gains a hard defect; labels fall by 4–9 per drawing. The LT8640
datasheet drawing swaps its hard (`wire_along_own_pin` on BST) for one
`label_over_label` (BIAS against a VOUT label in the C4/C8 column, where VOUT
declined its rail). The stock LMR33630 gains soft defects around the BOOT/SW
pair (below).

Rails declined, with the reason recorded: LT8640 datasheet VOUT and BIAS (C4
and C8 share one column, a trunk would cross a body), LT8640 stock VIN (body),
SW (218 mm, over the 156 mm cap), FB and BST (a pin faces away from every
trunk). Each of those nets keeps its labels, as before.

## Blind judge (judge-schematic protocol, Opus both orders)

Six pairs plus four pixel-identical controls; $0.20.

| pair | verdict |
|---|---|
| LMR33630 datasheet, #437 vs #442 | **#442** |
| LMR33630 stock, #437 vs #442 | **#437** — "cluster around C3 and the switch node is confusing; BOOT and SW text sits on wires" |
| LT8640 datasheet, #437 vs #442 | TIE (orders split) |
| LT8640 stock, #437 vs #442 | **#442** |
| LMR33630 shipped vs #442 datasheet | **#442** |
| LT8640 shipped vs #442 datasheet | **#442** |

Head 4, tie 1, base 1; controls 0 false preferences. Fewer than 8 pairs: this is
evidence, not a gate.

## Measured and rejected

- Raising `max_wire_fanout` to 8 instead: labels 22 → 10 on LT8640, but the
  general router drew VIN1–VIN2 through the IC body (1 lethal, 4 hard).
- The name label where the naming pass puts it (mid-trunk): a hex label struck
  by its own wire on the long VIN rail. The rail now names itself at an end,
  on a short stub when the end itself is crowded.
- `rail_rows` on vertical parts only: worse on three of four drawings
  (LMR33630 datasheet grew a `label_struck_by_own_wire`, LT8640 stock three).

## Open

- The stock LMR33630 BOOT/SW cluster: BOOT and SW are adjacent pins on the
  stock symbol and the bootstrap cap's two nets both want its row. A BOOT/SW
  motif (the cap above the pin pair, as every buck figure draws it) is the fix,
  not a rail.
- VOUT and BIAS still have no rail on the LT8640 datasheet drawing (see the
  2026-12-21 follow-up): SW and BST wires now stand where the trunk would go.
- The `rail` entry is single-sheet; a hierarchical build declines it.

## Follow-up 2026-12-21: C4 and C8 no longer share a column

`realise(rail_rows=True)` moves a vertical part one column out when it would stand
end to end (within two pin pitches) with another net's vertical part. On the
LT8640 that separates C4 (BST-SW) from C8 (VOUT-FB). `results.json` and the tables
below are re-measured on current main; the tables above are the original run.

| LT8640 drawing, with rails | before L/H/S | labels | after L/H/S | labels |
|---|---|---|---|---|
| datasheet symbol | 0/1/3 | 13 | 0/0/3 | 14 |
| stock symbol | 0/1/2 | 21 | 0/2/3 | 22 |

ERC 0/0 and netlists identical; both LMR33630 drawings are unchanged. The stock
drawing gains a `label_over_label` (FB on BST). The blind judge (Opus, both orders,
four identical controls clean) prefers the new drawing on **both** pairs. Two pairs
are evidence, not a gate. The aim, rails for VOUT and BIAS, is not met.
