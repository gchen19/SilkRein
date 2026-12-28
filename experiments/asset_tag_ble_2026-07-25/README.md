# BLE asset tag — integrated antenna vs carrier PCB antenna

**Status 2026-07-25:** both boards PLACED, POURED and ROUTED, 0 DRC errors.
See `MCP_FEATURE_REQUESTS.md` for the capability gaps this build exposed.

| | **A — integrated antenna** | **B — carrier PCB antenna** |
|---|---|---|
| project | `boards/tag_int_antenna/` | `boards/tag_pcb_antenna/` |
| module | u-blox ANNA-B112 (nRF52832 SiP) | same part, internal antenna bypassed |
| antenna | in-SiP, certified | TI SWRA117D meander on our copper |
| board | 40 x 34 mm, 2-layer, 1.6 mm | 60 x 34 mm, 2-layer, **0.6 mm** |
| DRC | **0 errors**, 3 warnings | **0 errors**, 5 warnings |
| routed | 24 nets, 3 GND pour islands left | 27 nets, 1 left (RESET_N) |
| schematic | 0 ERC errors, lex 15 / 1 | 0 ERC errors, lex 16 / 1 |

Reproduce: `python scripts/final_build.py` then `python scripts/route_rf.py <B board>`.
`scripts/build_tags.py` pins the kicad_mcp checkout (see the note there — the shared
venv's editable finder otherwise resolves a sibling checkout).

## Changes since the first pass

* **Crystal removed.** `Device:Crystal` is emitted SHORTED (XL1 bonded to XL2);
  see MCP_FEATURE_REQUESTS A1. LFCLK now runs on the internal RC.
* **Author-declared sheets** (radio / debug / ui / buzzer / rf) instead of the
  auto-splitter: `wire_on_body` 22 -> 15 (A), 20 -> 16 (B).
* **RF chain fixed.** Both shunt caps were INLINE with the feed (their GND pads
  sat in the RF path) and the series inductor was reversed end-for-end. Shunts
  are now rotated 270 deg, L1 180 deg.
* **Antenna keep-out corrected** — it had swallowed the antenna's own ground pad.
* **Boards routed.** RF chain hand-drawn at 0.90 mm with a neck-down at the
  module pad; everything else Freerouting.
* Workarounds retired: `flip_back.py` (SR-491 fixed upstream) and the thermal half
  of `fix_zones.py` (SR-495 fixed upstream). Both kept as record.

## Baseline shift: `wire_on_body` 15/16 → 19/18 at current main (SR-969)

Re-running the unchanged script at a later `main` reports `wire_on_body`
19 (A) / 18 (B) against this experiment's recorded 15 / 16. **Do not cite the
recorded numbers as a regression baseline.** The delta is attributed
(bisected over 7226273b..main, probe = emit + `lethal_wire_on_body`):

* **Not the detector.** Today's detector on the boards committed here scores
  exactly 15 / 16 — byte-for-byte the recorded counts.
* **First bad commit: `e6048eae`** (PR SR-578, issue SR-545 — "keep net names bare
  on multi-sheet builds", merged 2026-07-26, one day after this experiment).
  SR-545 turns cross-sheet nets' LOCAL labels into GLOBAL labels (e.g. this
  experiment's `BUZZ_DRV` / `BUZZ_GATE` on the buzzer sheet); the different
  glyph/stub geometry adds wire segments that ride body edges: +1
  `wire_through_body` + +1 `wire_on_body` on each buzzer sheet, and on
  variant A +2 `wire_on_body` rides of the ANNA-B112 outline on radio_p1.
* The same commit is what removed all 35 real cross-sheet net conflicts
  (netlist correctness), so the trade is deliberate: a correct netlist with
  6 more cosmetic-lethal wire-body contacts across the two boards. The
  legacy-writer label-stub placement that produces them is tracked in SR-969.

## Both boards predate SR-3506: BT1's back-side graphics are y-mirrored (SR-3514)

`BT1` (`Battery:BatteryHolder_Keystone_3002_1x2032`) is the only footprint on
the back of either board. Both `boards/tag_int_antenna/tag_int_antenna.kicad_pcb`
and `boards/tag_pcb_antenna/tag_pcb_antenna.kicad_pcb` were emitted before
SR-3506 fixed how a `B.Cu` part is stored. Measured on `main` 9ebd0ab14 against
pcbnew 10.0.0's flip, the same on both boards:

* **Pads: 3 of 3 correct.** The solder pattern is right.
* **24 of 43 drawn shapes are the y-mirror of what KiCad stores** (10 `B.CrtYd`,
  8 `B.Fab`, 6 `B.SilkS`), and so are **three text anchors** (`Reference`,
  `${REFERENCE}`, `Value`). The holder's courtyard, body outline and silkscreen
  are drawn on the wrong side of its pad row.

This is the `lib_footprint_mismatch` warning in each board's `drc.json`.
Today's emitter writes `BT1` correctly.

**The boards are left as they are (decision on SR-3514, 2026-12-11).** They are
the record of what was emitted then, and `tag_pcb_antenna.kicad_pcb` is copied
verbatim into `evals/fixtures/rf_layout_seed/project/` as the seed of the
`rf_layout_rules` eval, whose pinned hash and stored baselines would move with
it. A 53-line correction of `BT1`'s block exists and was deliberately not
applied. Read where the holder's body is from its pads, not from its outline.

## Why one module covers both

ANNA-B112 System Integration Manual **UBX-18009821 Table 12** documents both
configurations on the same silicon:

| pin | external antenna | integrated, module in PCB corner |
|---|---|---|
| 1 ANT_PCB | GND | GND pattern |
| 2 ANT_GND1 | GND | NC |
| 3 ANT_GND2 | GND | NC |
| 5 ANT_INT | GND | **short to pin 6** |
| 6 ANT | 50 Ω line to the antenna | **short to pin 5** |

Variant A shorts 5↔6 on net `ANT_FEED` (nothing else on it, per the manual) and
grounds ANT_PCB. Variant B grounds 1/2/3/5 and routes pin 6 out. Both are
wired exactly that way in the emitted schematics.

The pinout used for U1 is the datasheet's **open-CPU Table 7** (52 pins),
verified pin-for-pin against the LCSC/EasyEDA symbol before use.

## The RF feed is the real engineering constraint in variant B

ANT pad → pi → antenna feed is ~16 mm. At 2.45 GHz in FR4 (λ ≈ 57 mm) that is
about a **quarter wave** — it must be a genuine 50 Ω line, not a convenient trace.

Closed-form (IPC-2141A, `analysis.impedance.microstrip_z0`), εr 4.5, 35 µm Cu:

| stackup | 50 Ω microstrip width |
|---|---|
| 1.6 mm 2-layer (core 1.51) | **2.75 mm** — absurd next to a 0.65 mm-pitch pad |
| 0.8 mm 2-layer (core 0.71) | 1.27 mm |
| **0.6 mm 2-layer (core 0.51)** | **0.90 mm** ← chosen |
| 4-layer, F.Cu→In1 0.20 mm | 0.33 mm |

First attempt asked for 50 Ω at 0.4 mm. The `controlled_impedance` solver
honoured it by thinning the dielectric to a 0.24 mm core → **0.31 mm total
board**, thinner than rigid FR4 can be built. Fixed by pinning
`target_thickness_mm: 0.6` and taking the width that stackup really gives.
Emitted board is 0.581 mm with the feed at **50.0 Ω**, confirmed by reading the
stackup back out of the `.kicad_pcb`.

`u-blox recommends exactly this pi placeholder` (UBX-18009821 §1.10.2: "good
practice to have a placeholder in the circuit with a 'pi' network, two shunt
components and a series component"). L1 ships as a 0 Ω jumper; C10/C11 are DNP
pads for tuning in the final enclosure.

## Antenna ground clearance

A PCB antenna only radiates if the ground plane stops short of it. The emitter's
own keep-out helper deliberately leaves `copperpour` **allowed** (it exists for
switcher victim-routing), so `antenna_keepout.py` writes a proper rule area —
pour, tracks and vias all barred on every copper layer — plus a `.kicad_dru`
rule so `kicad-cli pcb drc` enforces it. It provably works: the build log shows
**3 stitching vias pruned** from the antenna region, and DRC flagged
`items_not_allowed` against the rule before those vias were removed.

**The committed `tag_pcb_antenna` keep-out was changed on 2026-12-27 (#898).** KiCad
10.0.4 and later hold the zone's own flags against every net, the antenna feed included.
The `.kicad_dru` rule is now the one today's build writes (`ko_ANTENNA_KEEPOUT`, same
nets), and the zone's track and via flags are open, so that the rule alone bars the other
nets. Pour is still barred by the zone. `antenna_keepout.py` and the recorded `drc.json`
files are left as they were in July.

The coin cell is on the **back** and deliberately pushed right, clear of the
antenna near-field — battery metal behind a PCB antenna detunes and blinds it.

## Cost (analytical parametric model, bare board, USD/board)

| qty | A (40×34, 1.6 mm) | B (60×34, 0.6 mm, 50 Ω) | delta |
|---|---|---|---|
| 100 | 0.196 | 0.784 | +0.588 (4.0×) |
| 1 000 | 0.142 | 0.280 | +0.138 (2.0×) |
| 10 000 | 0.137 | 0.230 | +0.093 (1.7×) |
| 100 000 | 0.136 | 0.225 | +0.089 (1.7×) |

Decomposed at qty 1 000: **+$0.068 is area** (2040 vs 1360 mm²), the rest is the
controlled-impedance process adder. Dropping the impedance spec (B′) gives
$0.220 — but then the quarter-wave feed is uncontrolled, which is not a real
option here.

Assembly: $0.1115 → $0.1217 per board (20 → 22 placements). The antenna itself
is **free copper**: no BOM line.

**Not priced here:** component cost. No DigiKey/Mouser key is configured and the
LCSC backend is ID-only, so `estimate_pcba_cost` returned component cost 0 and
warned that 17–19 BOM lines had no price source. The module dominates BOM and
must be quoted separately.

## What actually decides this

The board delta (~$0.09–0.14 at volume) is small. The real costs are elsewhere:

- **Certification.** Variant A can inherit u-blox's Single-Modular-Transmitter
  approval — but only by copying the reference design *exactly*: listed antennas
  only, identical schematic and RF parts, **identical PCB layout**, u-blox's
  stackup ("RF traces on the carrier PCB are part of the certified design",
  UBX-18009821 Appendix B). Variant B is your own antenna, so per the manual
  "the OEM installer must certify his design with respective regulatory
  agencies" — full intentional-radiator testing.
- **Antenna tuning.** Variant B needs a VNA, tuning in the real enclosure, and a
  pi-network BOM decision per mechanical revision.
- **Module price.** Using one module for both isolates the antenna variable, but
  it means variant B does *not* capture the usual saving of buying a cheaper
  antenna-less module. Published ANNA-B112 is roughly $3.5–3.8 at 1 k; low-cost
  Nordic modules (e.g. Minew MS88SF-class) sit around $1 at similar volume. If
  the point of variant B is to unlock a cheaper module, that BOM swap — not the
  board — is where the money is.

⚠ **Variant A's copper at the antenna corner is an approximation.** u-blox's
certified pattern is Figures 27/28 of UBX-18009821, which are images — the
dimensioned copper cannot be extracted from the PDF text. What is emitted here
satisfies the constraints that *are* textual (module in the corner, ANT_PCB to
GND, ANT_GND1/2 NC, 5↔6 shorted, large ground plane). To actually claim u-blox's
certification, trace Figures 27/28 exactly or re-certify.

## Two repo defects found

1. **Back-side parts are not flipped.** A part with `layer: "B.Cu"` is emitted as
   `(footprint … (layer "B.Cu"))` but its pads and graphics keep their `F.*`
   layers, so DRC sees back-side copper on the front. Here the coin-cell holder's
   two 5.1 mm spring pads shorted every top-side net — 18 `shorting_items`.
   Worked around in `flip_back.py` (swap `F.*`↔`B.*`, negate local y). Worth an
   issue.
2. **`engine="sch_gd"` raises** `TypeError: argument of type 'NoneType' is not
   iterable` on this spec, on both variants.

Minor: `build_project` exposes `generate_pours` but not `pour_thermal`, so
thermal→solid zone connection had to be post-processed (`fix_zones.py`) to clear
6 `starved_thermal` errors — 0402 pads cannot make KiCad's 2 minimum spokes.

## Not done

**Routing.** Both boards are placed, poured, stitched and DRC-clean but the
signal nets are unrouted (28 and 32 unconnected). Another session was running
Freerouting (`git bisect run` over `-m freerouting`) for the whole of this work,
and running two Freerouting jobs at once on this box is a standing no. To finish:

```
cd ~/SilkRoute/kicad_mcp
FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java \
  .venv/bin/python -c "from kicad_mcp.server import autoroute; \
  print(autoroute(pcb='<board>.kicad_pcb'))"
```

Route the RF feed **by hand** at 0.90 mm before autorouting the rest, and keep the
autorouter out of the antenna area — the `.kicad_dru` rule already bars it.

## Files

- `build_tags.py` — spec builder (parts, nets, board config) for both variants
- `floorplan.py` — hand floorplan + overlap/containment/antenna-coverage checker
- `final_build.py` — build → ERC → DRC → render driver
- `flip_back.py`, `fix_zones.py`, `antenna_keepout.py` — post-emit fixes
- `final/tag_*/` — the two KiCad projects, ERC/DRC JSON reports
- `ds/` — ANNA-B112 datasheet + system integration manual (+ extracted text)
