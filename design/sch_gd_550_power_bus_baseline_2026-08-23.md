# SR-550 — same-net power pins: measured baseline on the DEFAULT engine

Lane 2 of `design/sch_gd_aesthetics_next_kickoff_2026-08-23.md` (epic SR-1006).
Measured 2026-08-23 at `main@b8d5c55f`. **No product behaviour changed** — this
lane's deliverable is the baseline plus a toy, because the measurement moved the
design target.

The issue asks for a shared ground bus so a module with 18 GND pins draws one
glyph instead of 18. Its numbers are **legacy-engine** and predate the
SR-710/SR-987 flip, so the first job was re-establishing them on `sch_gd`.

## 1. The engine flip already delivered the ask — on multi-unit symbols

`ltm4644`'s U1 carries **22 GND pins on a dedicated power unit**. A/B through
the production emit path, same spec, ship-frame serialize, `diagnose` census:

| engine | GND glyphs | `same_net_power_symbol_overlap` | `dense_anchor_cluster` | lex |
|---|---|---|---|---|
| legacy | **35** — exactly one per GND pin | 10 | 7 | (16, 40, 4, 29) |
| sch_gd | **13** — U1's 22 collapse to **zero** | 0 | 0 | (0, 9, 16, 10) |

All 13 remaining glyphs belong to the caps and resistors; U1 draws none. The
render (`renders/schematic/2026-08-23/550_power_bus_baseline/`) shows the pin
column railed into one glyph per side. Both engines are **netlist-exact** under
`kicad-cli` (`netlist.compare()` → True on ltm4644, tps546c23, adp5052), so this
is a drawing difference, not connectivity.

So the issue's headline case is fixed by the default engine. The legacy numbers
in the issue body were true when filed and are no longer the shipped behaviour.

## 2. The residue is the SINGLE-UNIT symbol — and pad order is not the knob

`tps546c23` (U1 is a 41-pin `Connector_Generic` stand-in for a QFN) emits **21
glyphs for 21 GND pins** — none collapsed. The toy in
`tests/test_same_net_power_bus_550.py` reproduces it at 13-for-13.

A plausible hypothesis — "it collapses contiguous pin runs" — was **measured and
refuted** on the toy:

| toy GND pads | GND glyphs | `same_net_power_symbol_overlap` |
|---|---|---|
| scattered 1,3,5…15 | 13 | 2 |
| contiguous 1..8 | 13 | 4 |
| contiguous 5..12 | 13 | 7 |

Contiguity changes nothing and the contiguous run scores *worse*. The
discriminator is **multi-unit-with-a-dedicated-power-unit vs single-unit**.

⚠ **Which code path performs the multi-unit collapse is not yet identified.**
`routing._rail_power_net` cannot explain it: it rails only
`len(group) == 2 and group[0][0] != group[1][0]` — a clean 2-pin pair on
distinct parts — and documents why 3+ is refused ("weaves through intervening
foreign pins and bridges nets (GND/VCC short)"). Finding the real path is the
**first task** of any lever lane, because extending it is probably cheaper than
building a new rung, and its short-safety argument is already paid for.

## 3. The ruler cannot see any of this — the real rung 0

This is the finding that should reorder the lane.

**`same_net_power_symbol_overlap` is untiered.** It is absent from `KIND_TIER`,
`RESCUE_KINDS` and `LEGIBILITY_KINDS`, so `tier_lex({kind: 25}) == (0, 0, 0)`.
The legibility floor cannot ratchet it and the rescue ladder cannot gate a rung
on it — a rung's accept demands a strict tier drop, which a zero-priced kind can
never express. **A lever built for SR-550 today could not be accepted by the
ladder.**

Corpus census (80 of 103 fixtures; the `solar_*` trio and ~20 others were not
measured — the probe process was killed on the large fixtures, so treat the
totals as a lower bound):

* **27 of 77** fixtures in the completed sweep carry the kind, **34 instances**.
* Tiering it would move `tier_lex` on **all 27** — this is not a free change and
  needs a full-corpus sweep plus the canonical gate train.
* Counts are low and broadly sprinkled: mostly k=1–2, max k=4 (`tps546c25`).

**But tiering it is not enough, because the kind measures the wrong thing.**
It counts *overlapping glyph pairs*, not glyph *population* — and SR-550's
complaint is population ("18 GND glyphs dominate the sheet"). The proof:

| fixture | GND glyphs emitted | `same_net_power_symbol_overlap` |
|---|---|---|
| adp5052 | **28** | 1 |
| tps546c23 | **21** | 3 |
| tps546c25 | 19 | 4 |
| lt8640 | 14 | 2 |
| ltm4644 | 13 | 0 |

A tidy row of 28 glyphs scores 1. **No existing kind prices glyph population.**
`dense_anchor_cluster` (HARD, ladder-visible) is the closest and reads 0 on
every sch_gd carrier except `tps546c25`.

## Recommended rung order

1. **Rung 0 — give the ruler a population term.** Either a new kind
   (`same_net_glyph_population`, fired when one part's same-net power pins
   exceed N glyphs) or extend `dense_anchor_cluster`'s reach. Enroll on the
   SR-325/SR-985 discipline: `KIND_TIER` + `RESCUE_KINDS`, deliberately **not**
   `LEGIBILITY_KINDS`, so the floor baseline stays byte-stable. Without this
   there is nothing for a lever's accept gate to strictly reduce.
2. **Rung 1 — find and extend the multi-unit collapse path** (§2) to the
   single-unit case, gated on rung 0's term, with the GND/VCC short risk
   `_rail_power_net` cites as the explicit adversarial test.
3. Only then consider a new lever.

Do **not** start at step 3 — that was the shape the kickoff assumed, and the
measurement says the accept gate would be blind.

## What this lane shipped

* `kicad_mcp/tests/test_same_net_power_bus_550.py` — the toy (one 16-pin
  single-unit module, 8 GND pins) with the negative control, plus tripwires on
  the untiered kind and on the 2-pin rail bound, so neither can change silently.
* This note. No product file touched.
