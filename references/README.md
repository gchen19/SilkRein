# references/

Third-party hardware designs vendored as git submodules for use as
real-world testbeds. Read-only consumption — do not edit in place.

## Test matrix at a glance

| Board | Path | Sheets | Format | Role in 4c testing |
|---|---|---|---|---|
| MLX90640 Thermal Camera | `MLX90640-Thermal-Camera/PCB/` | 1 | `20230121` | baby-step — exercises R1/R2/R3/R4/R5/R7/R10/R19 with no cross-sheet machinery |
| solar_charger | `../solar_charger/` (not a submodule) | 4 | `20250114` | mid-complexity — multi-sheet via globals, no hierarchical ports |
| A64-OLinuXino | `OLINUXINO/HARDWARE/A64-OLinuXino/…/` | 4 (root + 3) | EESchema v4 (legacy) | high-complexity — real subsystem partitioning, connectivity sub-sheet covers USB/HDMI/Ethernet/WiFi/BT/LCD |
| **KiCad official demos** | `../kicad_demos/` (gitignored, local-only) | varies | `20250114` | **canonical model standards** — KiCad-team-maintained; authoritative prior art for every rule (see below) |

The matrix is deliberately layered: a rule that works on MLX90640
should also work on solar_charger (single-sheet behavior is a subset of
multi-sheet); a rule that works on solar_charger should generalize to
A64-OLinuXino. Failures at any step localize the problem.

The KiCad official demos sit *across* the layers, not at one tier —
they're the canonical "what the format intends" reference. When a rule's
expected output is unclear, look at the matching demo first.

## KiCad official demos (`../kicad_demos/`)

Source: <https://gitlab.com/kicad/code/kicad/-/tree/master/demos>
(typically vendored by KiCad the install or pulled separately).
**Local-only, 340 MB, gitignored.** Not vendored as a submodule by
choice — the demos turn over with KiCad releases, and tracking a
specific commit would lock us to a stale version.

These are the **canonical model standards** for what a well-formed
KiCad schematic looks like. The KiCad team maintains them as feature
demonstrations, so each one shows a primitive used the way the format
designers intended.

### Demo → rule map

| Demo | Sheets | Demonstrates | Maps to rules |
|---|---|---|---|
| `interf_u/` | 1 | small single-sheet board with custom title block | R1, R2, R10 — second simple testbed independent of MLX90640 |
| `complex_hierarchy/` | root + `ampli_ht.kicad_sch` | hierarchical sheets with `(sheet (pin …))` ports | **R8, R17 — canonical hierarchical-port reference** |
| `multichannel/` | `multichannel_mixer.kicad_sch` root + `channel_strip.kicad_sch` referenced N times | replicated channels via `(sheet_instances …)` | **R13, R14 — canonical sheet_instances reference** |
| `jetson-agx-thor-baseboard/` | root + 4 sub-sheets (csi, dcdc, expansion_connector, level_shifter_x8) | modern hand-partitioned board with mixed power / signal / connectivity sub-sheets | mid-complexity verifier; intermediate between solar_charger and A64-OLinuXino |
| `video/` | root + 6 sub-sheets (bus_pci, esvideo, graphic, modul, muxdata, pal-ntsc) | parallel signal buses across sheets | **R6 — bus + bus_entry reference** |
| `microwave/` | 1 (PCB-heavy) | RF microstrip layout | edge case; corpus stretch only |
| `pic_programmer/` | varies | small embedded board | rounding-out-corpus reference |
| `simulation/` | varies | parts with simulation properties | crosses Phase 7 territory; not 4c-relevant |

### How to consume

The demos are read-only references. To use one as a 4c testbed:

```bash
# copy into a workspace dir; never edit kicad_demos/ in place
cp -r ../kicad_demos/complex_hierarchy renders/phase_4c_3b/source_complex_hierarchy/
cd renders/phase_4c_3b/source_complex_hierarchy/
# format already 20250114; no upgrade needed
```

If kicad_demos is missing locally (fresh clone), populate via the
upstream repo or via a local KiCad install's bundled demos.

## MLX90640 Thermal Camera (`MLX90640-Thermal-Camera/`)

Source: <https://github.com/Circuit-Digest/MLX90640-Thermal-Camera>
Submodule path: `references/MLX90640-Thermal-Camera/`
Sparse-checkout filter: `PCB/` only (the parent repo also contains
firmware + docs; we only need the KiCad project).

Single-sheet design — perfect smallest valid 4c-1a testbed. Inspecting
`PCB/Thermal_Camera.kicad_sch` shows the author already uses the rule
engine vocabulary by hand:

| Primitive | Count | Maps to rule |
|---|---:|---|
| `(rectangle …)` | 47 | R1 — boundary / sub-block boxes |
| `(text …)` | 21 | R3 — inline annotations |
| `(no_connect …)` | 15 | R4 — explicit unwired pin intent |
| `(junction …)` | 40 | R5 — 3-way meet disambiguation |
| `(label …)` | 89 | R19 — sheet-local labels |
| `(global_label …)` | 2 | R9 — minimal global use, fits single-sheet design |

This is what the rule engine should output when fed an annotated spec.
Comparing our re-emit against the original is a direct quality bar.

Format `20230121` is one major version behind our target `20250114`.
Run `kicad-cli sch upgrade` into a workspace dir before consuming.

```bash
git submodule update --init --depth 1 references/MLX90640-Thermal-Camera
```

Initial pull ~6 MB after sparse filter.

## OLINUXINO (`OLINUXINO/`)

Source: <https://github.com/OLIMEX/OLINUXINO>
Submodule path: `references/OLINUXINO/`
Sparse-checkout filter: `HARDWARE/A64-OLinuXino` only (the parent repo
contains ~20 boards; we only need this one).

### Why this is here

Solar_charger is our day-to-day testbed (115 parts, 4 sheets,
hand-authored). The A64-OLinuXino is the next tier of complexity:
single-board computer based on Allwinner A64 SoC with DDR3, eMMC, USB
host/OTG, HDMI, Ethernet, audio, MIPI-DSI, LCD, GPIO. Real
mass-produced design with human-curated subsystem partitioning that 4c's
rule engine should be able to reproduce structurally.

### Path of interest

```
OLINUXINO/HARDWARE/A64-OLinuXino/1. Latest hardware revision/A64-OLinuXino hardware revision H/
```

Contains:
- `A64-OlinuXino_Rev_H.sch` — root schematic
- `NAND Flash , eMMC, T-Card and Audio.sch` — storage + audio sub-sheet
- `Power Supply, Extensions and MiPi-DSI .sch` — PMU + display sub-sheet
- `USB&HDMI,WiFi&BT,Ethernet,LCD.sch` — connectivity sub-sheet
- `A64-OlinuXino_Rev_H.kicad_pcb` — PCB
- `A64-OlinuXino_Rev_H_*_BOM.csv/ods/pdf` — BOMs across multiple memory variants
- `gerber/` — fab output

### Caveats

- **Format is KiCad EESchema v4 (legacy).** Our emitter targets format
  `20250114`. To use this as a 4c testbed, run `kicad-cli sch upgrade`
  to bump it to the modern S-expression format first. Don't commit the
  upgraded copy back into the submodule; emit upgraded files into a
  workspace dir under `renders/` or similar.
- The 3D models, gerbers, and BOMs are not version-controlled in our
  repo — they live in the submodule pointer and are pulled on
  `git submodule update --init --recursive`.
- Sparse-checkout means `git submodule foreach …` won't see the other
  boards in OLINUXINO. To temporarily un-narrow:
  `cd references/OLINUXINO && git sparse-checkout disable`

### Initialization

After cloning SilkRoute, fetch this submodule with:

```bash
git submodule update --init --depth 1 references/OLINUXINO
```

Initial pull is ~160 MB after sparse filter (~850 MB without).
