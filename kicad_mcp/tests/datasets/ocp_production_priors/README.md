# OCP production-board priors (SR-2297)

Numbers derived from the manufacturing outputs of OCP server boards that went
into production. The CAD is Cadence (Concept HDL + Allegro) and can't be
ingested. Their pick-and-place, test-point, stackup and artwork outputs are
plain text and spreadsheets, and those are what this dataset is built from.
Generator: `kicad_mcp/scripts/mine_ocp_priors.py`. Offline invariants:
`tests/test_ocp_priors_2297.py`.

| file | what |
|---|---|
| `priors.json` | per-board and pooled stats + per-file provenance |
| `revision_diff_lv_card.json` | Zaius LV card, EVT → DVT: what changed between two spins |

## Decision: derived numbers only, raw files fetched at pinned SHAs

**No upstream file is committed.** Catalina and RMC are under the *OWF CLA
0.9 Copyright Grant*. It is a copyright grant whose §2.2 makes attribution a
condition. It is not a code licence like MIT, so redistributing the raw files
from our tree is a step this PR does not take. The miner fetches every source
at a pinned commit into `~/.cache/silkroute/third_party/<repo>/<sha>/`
(`raw.githubusercontent.com`; Zaius zips are Git LFS and go through the LFS
batch API, sha256-checked against the pointer). Only the derived statistics land
here, each with the path and sha256 of the file it came from. This is the
conservative default and can be overturned: vendoring the raw files would need
the CLA's attribution line next to them and a decision that the grant covers
redistribution in a test corpus.

Attribution (OWF CLA §2.2): *Derived from Open Compute Project contributions:
OCP Server Catalina Compute Tray (`ocp-server-catalina-compute-tray` @
`890a6fdc9c4ace7e1de69aad83ba53e93da56e5d`) and OCP Server RMC Tray
(`ocp-server-rmc-tray` @ `c80e25586eed69d9a328a2b8f653dd002ce13c70`).* The
revision diff uses `zaius-barreleye-g2` @
`125c5c264c26f97550da8c19539becb71cf7dc6c` (OCPHL Permissive 1.0).

Nothing downloaded is executed. Files are parsed as text, zip entries are
extracted with their paths flattened, and `.xls` files are read by an `xlrd`
subprocess (`--xls-python`, a scratch venv). `xlrd` is deliberately kept out
of the product dependencies.

## What was mined

12 distinct boards (16 board folders; **RMC's `05_DC-SCM/*` is byte-identical to
Catalina's `03_DC-SCM/*`**, so the DC-SCM, sensor, BSM and TPM boards are deduped by the
sha256 of their component report and counted once). 10,585 on-board parts,
2,814 cm² of board, 6,104 test points, 1,621 decap candidates.

| board | layers / mm / material | area cm² | parts | parts/cm² | R | C | U | decap n (U) | decap→IC p25/p50/p90 mm | opp. side | TP | TP/cm² |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| catalina:01_PDB | 16 / 2.4 / IT-170GT | 585.0 | 3307 | 5.65 | 2.79 | 1.94 | 0.24 | 477 (140) | 3.75/4.37/9.13 | 161 | 1697 | 2.90 |
| catalina:02_FIO | 6 / 1.6 / IT-170GT | 20.4 | 133 | 6.51 | 4.11 | 1.03 | 0.24 | 7 (5) | 3.36/3.63/14.46 | 4 | 72 | 3.52 |
| catalina:03_DC-SCM/01_DC-SCM | 12 / 1.57 / IT-170GRA1 | 104.0 | 1355 | 13.03 | 7.69 | 3.96 | 0.49 | 292 (51) | 3.3/5.49/10.43 | 201 | 775 | 7.45 |
| catalina:03_DC-SCM/02_Sensor board | 4 / 1.0 / IT-170GT | 2.3 | 12 | 5.21 | 3.90 | 0.43 | 0.43 | 1 (1) | 2.07/2.07/2.07 | 1 | 4 | 1.74 |
| catalina:03_DC-SCM/03_BSM | 6 / 0.8 / EM-828G | 6.4 | 65 | 10.16 | 6.72 | 2.50 | 0.62 | 13 (4) | 5.23/6.48/8.37 | 7 | 61 | 9.53 |
| catalina:03_DC-SCM/04_TPM | 4 / 1.57 / IT-170GT | 4.2 | 47 | 11.20 | 8.58 | 1.91 | 0.24 | 5 (1) | 6.26/7.49/8.69 | 4 | 13 | 3.10 |
| catalina:04_OSFP carrier board | 6 / 1.57 / IT-170GT | 253.9 | 575 | 2.27 | 1.32 | 0.61 | 0.15 | 66 (37) | 3.24/3.88/7.7 | 7 | 412 | 1.62 |
| catalina:05_NVMe E1.s backplane | 14 / 2.4 / IT-968G | 38.9 | 428 | 11.01 | 7.00 | 2.47 | 0.69 | 74 (27) | 2.53/3.07/8.61 | 29 | 0 | 0.00 |
| rmc:01_RMC baseboard | 10 / 2.36 / IT-170GRA1 | 1571.4 | 3887 | 2.47 | 1.48 | 0.57 | 0.14 | 584 (225) | 3.7/4.65/9.64 | 214 | 2513 | 1.60 |
| rmc:02_LED board | 6 / 2.36 / IT-170GT | 94.2 | 420 | 4.46 | 2.27 | 0.67 | 0.93 | 62 (88) | 3.65/4.27/4.27 | 26 | 307 | 3.26 |
| rmc:03_Rear IO board | 8 / 2.36 / IT-170GRA1 | 87.9 | 143 | 1.63 | 0.93 | 0.10 | 0.03 | 9 (3) | 7.33/10.91/18.31 | 0 | 111 | 1.26 |
| rmc:04_Fan board | 6 / 2.36 / IT-170GT | 45.6 | 213 | 4.68 | 2.55 | 1.16 | 0.24 | 31 (11) | 3.29/4.55/12.59 | 2 | 139 | 3.05 |

**Pooled:** 3.76 parts/cm² (per-board min 1.63 / median 5.43 / max 13.03). By
class per cm²: R 2.11 · C 1.02 · U 0.21 · D 0.12 · L 0.11 · Q 0.066 · J 0.044 ·
H 0.044. Decap→IC median of the board medians is **4.46 mm**, range 2.07–10.91
across 12 boards. Test points: 2.17/cm² pooled.

### What each number means

- **Area** is the polygon area of the board outline film (`outline.art`,
  DESIGN_OUTLINE + CUTOUT), with inner loops subtracted. It is not the
  placement bbox. Arcs are tessellated at 5°. A loop with about the outer
  loop's area is the outline drawn twice (BSM's film does this), and it is not
  treated as a cutout.
- **Parts** are the rows of the Allegro *Component Report* whose centre lies in
  the outline bbox. Parts parked off the board are excluded and listed per
  board in `off_board_excluded`: mating cable connectors, PCB-number labels,
  `DB*` debug parts, and 42 J on the NVMe backplane. On TPM the film is not in
  the placement frame (offset origin), so no filtering is done there and the
  record says so.
- **Units.** The component report has no unit header. The miner infers mils,
  then checks that 85–100 % of parts land inside the outline bbox
  (`placements_inside_outline_bbox`). The test-point report states "mil & mm"
  and agrees.
- **Class** is the leading letters of the refdes. These designs prefix the
  power section with `P` (PC/PR/PU/PQ/PL/PD/PJ), and those are folded into
  C/R/U/Q/L/D/J. The raw prefixes are kept in `components_by_prefix`.
- **Decap→IC.** The inference rule: a **C** whose parsed value is in
  **[1 nF, 1 µF]**, distance **centre to centre** to the **nearest U** on
  either side (`nearest_ic_same_side_mm` is the same-side variant). Failure
  modes:
  1. It is centre-to-centre, not pad-to-pin. A cap at the edge of a big BGA
     reads as 5–10 mm while it sits next to the pins, so large ICs inflate
     p50/p90.
  2. No net information is used. Filter, timing and AC-coupling caps in the
     range count as decaps, and a decap is paired with the nearest IC, which
     need not be the one it serves.
  3. The value range misses 2.2–22 µF bulk decoupling by design.

  `nearest_ic_on_opposite_side` is the count whose nearest IC is on the other
  side. That is decaps under BGAs: 201/292 on the DC-SCM and 161/477 on the
  PDB. Most boards ship an IPC-D-356 netlist in their artwork zip
  (`ipc356_netlist_in_artwork`), so net-exact pairing is possible and is the
  obvious next step.
- **Layer count vs thickness** comes from the stackup sheet: layer rows and the
  "Total" mil figure, cross-checked against the filename (`<n>L_<t>mm_<mat>`).
  All 12 agree. The finding is that **thickness follows the chassis, not the
  layer count**: every RMC board is 2.36 mm whether 6, 8 or 10 layers, the
  DC-SCM is 12 layers at 1.57 mm, and both 14- and 16-layer boards are
  2.4 mm. A "thickness from layer count" prior would be wrong here.
  `plane_layers` counts GND/VCC-named layers.
- **Test points** are the rows of the Allegro testprep report's TESTPIN table.
  Mostly vias used as probe targets (`padstacks`); every board's parsed count
  equals the report's own TOTAL. `spacing_bins_mil` copies the report's
  pair-spacing histogram (< 39, 39–50, 50–75 mil). The NVMe backplane has
  none.

## Revision diff: Zaius LV card, EVT → DVT

`fidelity_diff` in this repo is a **footprint**-level dataset
(`tests/datasets/fidelity_diff/*.kicad_mod`, `test_footprint_diff.py`), so a
Gerber spin diff doesn't fit it. Recorded here instead
(`revision_diff_lv_card.json`). The LV card is the one Zaius board with two
spins of casual size (1.9 + 2.1 MB; the MB zip is 162 MB). Each GBR zip nests
a FAB zip (DXF/PDF drawings) and an MDF zip: 12 films (4 copper: CMP, GD2,
GD3, SLD), an NC-drill tape, an Allegro extract (`.cad`) and IPC-D-356.

| | EVT (X00, 2016-08) | DVT (X01, 2017-04) |
|---|---|---|
| parts (extract) | 34 | 33 |
| nets (IPC-356) | 40 | 40 — no net added or removed |
| drill | 142 × 0.254 PTH, 1 × 3.3 NPTH, … | 144 × 0.254 PTH, **2 × 3.3 NPTH**, … |

- **Parts.** Mounting hole **H7 was added**, and the drill table gains exactly
  the one 3.3 mm NPTH: two independent files agree. Fiducials **FD11 and FD21
  were removed**. **13 parts moved**: 11 resistors (R1–R12 except R6, by
  9–22 mm) and fiducials FD12/FD20 (6.9 mm). **5 were rotated** (J1, J2, R1–R3). None changed side, part
  number or footprint.
- **Films.** All 12 are present in both spins. Object counts moved on every
  film. The largest change is inner layer GD3 (8,532 → 7,974 objects), a
  plane rework. Aperture sets changed by ±1 on 5 films. The mask films' bbox
  shrank at the top edge (TSK by 1.05 mm, BSK by 0.16 mm).
- The DVT zip's MDF files are named `Zaius-PVT-LV_Card.*`. The upstream naming
  is inconsistent; the folder and the X01 revision say DVT.

**Finding: `inspect_gerbers` sees nothing.** It gathers files by
gerbonara-recognised name and extension, and Allegro films are `*.art`, so it
reports "no gerber/drill files" for both spins (pinned in the test). The
per-film stats above come from opening each `.art` with gerbonara directly,
which parses them fine.

A real Gerber-vs-Gerber spin diff would need to be built:

1. a layer matcher that pairs films across spins by function rather than
   filename (Allegro names are per-design);
2. a per-layer geometric XOR (copper added/removed, as area and as regions);
3. a drill-hit diff by tool and position.

What this PR does is bookkeeping: counts, bboxes, tool quantities, plus the
placement and net diffs from the non-Gerber files. Nothing was filed for this.

## Did any of this feed a rubric? (ask 4)

**No placement or judge rubric was changed by this PR.** Candidates, in the order
they look useful:

- **Decap→IC distance** (p50 ≈ 3–5.5 mm, p90 ≈ 8–10 mm on the dense boards, and
  ~40–70 % of decaps on the opposite side under BGAs) could set the scale of a
  "decap too far" placement penalty, once paired by net through the IPC-356
  files. As centre-to-centre to the nearest U it is too loose to gate on.
- **Density by class** (median 5.4 parts/cm², R ≈ 2× C) is a sanity band for
  `place_board` output on server-class boards. Our boards are 2-4 layer hobby
  scale, so it is a reference, not a target.
- **Thickness ≠ f(layer count)** is a negative result. Any stackup prior
  should key on the enclosure or slot, not on layer count.
- **Test points/cm²** (1.3–9.5, typically 1.6–3.5) suits a DFT-coverage judge
  rubric for production boards. `plan_test_points` doesn't target a density
  today.

## Known gaps

- Components only by refdes class. Device types and packages are in the
  report but not tabulated.
- Decap pairing is nearest-IC by centre (see above). IPC-356 net pairing is
  not done.
- TPM's outline film sits in a different frame from its placements, so it
  gets no off-board filtering.
- Zaius placement/stackup priors were not mined. Only the LV card revision
  diff uses Zaius.
- The Zaius FPDB has EVT + PVT Gerber spins (6.2 + 7.2 MB) that could be a
  second diff case; not fetched.
