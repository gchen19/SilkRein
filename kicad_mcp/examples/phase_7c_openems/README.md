# Phase 7c — openEMS validation board: 50 Ω microstrip

The "hello world" for full-wave bring-up. Before pointing openEMS at anything
real, prove the toolchain on a structure whose answer we already know in closed
form.

## What's here

| file | what |
|---|---|
| `make_microstrip.py` | generates the board + `expected.json` (deterministic; uses the shipped `analysis.impedance` module so geometry and the known answer can't drift apart) |
| `microstrip_50ohm.kicad_pcb` | the structure: a 0.33 mm trace on F.Cu, over a 0.20 mm / εr 4.4 dielectric, to a solid B.Cu ground plane; 40 mm long; ports P1/P2 at the trace ends |
| `expected.json` | the **known answer** openEMS must reproduce |

## The structure

```
   P1 ─────────── 0.33 mm trace (F.Cu) ─────────── P2      net RF
   ══════════════ 0.20 mm FR4, εr 4.4 ══════════════
   ████████████ solid ground plane (B.Cu) ████████████     net GND
```

A single-ended microstrip. Closed-form (Hammerstad-Jensen, lossless, constant εr):

- **Z₀ ≈ 51.84 Ω** at the coupon's 0.33 mm. The width was solved for 50 Ω with
  IPC-2141A when the fixture was made (50.04 Ω by that formula) and is pinned,
  because every recorded FDTD result here is of this copper; SR-3037 moved the
  repo's reading model, not the board. The recorded FDTD port Z₀ is 50.9 Ω.
- **εeff ≈ 3.29** → **6.05 ps/mm** → **242 ps** one-way over 40 mm. These
  three are the zero-thickness (t = 0) form, the sheet the MSL-port rig draws
  (SR-3160); Z₀ above carries the board's 35 µm copper. With the copper the
  form gives εeff 3.1596 / 237.2 ps. `expected.json` records both under
  `thickness_convention`; the three board-export gates that read it are
  zero-thickness comparisons on a mesh that cannot tell the two apart (SR-3491).
- S11 at 50 Ω ports ≈ 0 (matched); |S21| ≈ 1; S21 phase = −360·f·242 ps

## How openEMS validates against it

1. Export this board to CSXCAD (the 7c geometry exporter), put a **microstrip
   (MSL) port** at each trace end referenced to the B.Cu plane.
2. Excite with a Gaussian pulse, run the FDTD, extract:
   - the port's **characteristic impedance** → compare to `z0_ohm` (±5 %),
   - **S21 phase slope** → compare to the delay formula.
3. Agreement both ways means the engine + exporter + ports + mesh are sound —
   *and* it cross-checks our analytical `analyze_impedance` against a field
   solver. Then, and only then, move to a real structure.

`make_microstrip.py` already round-trips through our own analyzer
(`analyze_impedance` reads the emitted board back as 51.84 Ω / 242 ps), so the
board is self-consistent; openEMS supplies the independent first-principles
confirmation.

## Notes / caveats

- **Lossless, constant εr.** Real FR4 is lossy (loss tangent ~0.02) and
  dispersive (εr drops with frequency). The first openEMS run should match this
  lossless model; a lossy run will diverge by a few percent — expected.
- Regenerate after any edit: `python make_microstrip.py`.
- Full setup + architecture: `design/phase_7c_openems_scope.md`.
