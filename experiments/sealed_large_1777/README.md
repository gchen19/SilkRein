# SR-1777 — a sealed large-sheet test set from real hand-drawn designs

Lane 1 of `design/sch_gd_placement_eval_kickoff_2026-09-28.md`. Every large
corpus fixture is contaminated by SR-1735/SR-1743's five search rounds, so no
placement change on IC sheets could be adopted honestly. This directory is the
clean set.

## How it was made (in this order; each step committed before the next ran)

1. `carve.py` — for every sheet instance of 10 source designs (`kicad_demos/`
   vme-wren, RoyalBlue54L-Feather, CM5_MINIMA, video, multichannel,
   complex_hierarchy, tiny_tapeout, jetson-agx-thor-baseboard, openair-max,
   stickhub; plus `solar_charger/`), nets come from **kicad-cli's netlist**
   restricted to the sheet's parts, symbols from the sheet's own `lib_symbols`.
   A 9–40-part sheet is taken whole; a bigger sheet is cut into the designer's
   own blocks (single-linkage clusters of placed-symbol extents, gap ≤ 20 mm,
   no cluster > 40 parts). 119 candidates.
2. `select_split.py` — drop missing symbols and > 160 connected pins, dedupe
   repeated blocks by topology signature, cap 8 per design (seeded), then a
   seeded 60/40 **TEST / DEV** split → `manifest.json` (51 fixtures: 31 TEST,
   20 DEV). Designs already used by tests (ecc83, pic_programmer, sonde,
   interf_u, kit-dev-coldfire) are excluded at the source.
3. `parity.py` — build each spec through `build_project` (the shipped path)
   and require the emitted sheet's kicad-cli netlist partitions to equal the
   spec's; a failure drops the fixture with its reason. **Only parity, ERC and
   timing are recorded for TEST emits — never a render and never a lex.**

## Rules of use

* **TEST** fixtures are for **pre-registered adoption tests only** (design +
  analysis script committed before any verdict is read, §4 judging protocol of
  the kickoff). Do not render a TEST emit, read its diagnose lex, or tune on it.
* **DEV** fixtures may be rendered, judged, and iterated on freely.
* The original sheets are the human references (`reference.py` renders them —
  whole sheet, or the block's crop).

## Status (2026-09-29)

**Parity:** `sealed.json` lists the usable fixtures, **29 TEST and 17 DEV**.
- `vme_wren_flash` fails on every arm (SR-1785: an alternate body style gives the wrong pins).
- Four default builds hit the 3 h timeout in the lever sweep on a loaded box (load 60–110): DEV `rp2040` and `m_2_blk3`, TEST `slow_gpio` and `vme_buffers_aux`.

**DEV results:** SR-1635's `pin_aware_place` against rec, 3 blind judges, identical-pair controls 0/9 in both rounds.
- v1: 7 W / 10 L.
- v3: 9 W / 8 L.
- Data is in `data/judge_dev_*`.
- SR-1635 is parked; see that issue.

**For SR-1792 / SR-1810 (agent-authored vs MCP):** this set gives a held-out, human-referenced ledger at 9–40 parts. Use DEV for piloting and pre-register any TEST run.
