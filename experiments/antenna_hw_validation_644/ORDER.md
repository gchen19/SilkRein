# Order checklist (#644)

**On hold. Do not order yet:** first pass steps 1 to 3 of `TEST_PROCEDURE.md`.

Nothing has been ordered. Order all four boards in one cart, on one day, so that they are
likely to come from the same laminate.

## Boards

| # | design | gerbers | BOM | placement | boards | assembled |
|---|---|---|---|---|---|---|
| 1 | A tuned | `fab/ifa_a_tuned/ifa_a_tuned-gerbers.zip` | `ifa_a_tuned-bom-jlcpcb.csv` | `ifa_a_tuned-cpl-jlcpcb.csv` | 5 | 5 |
| 2 | B middle | `fab/ifa_b_mid/ifa_b_mid-gerbers.zip` | `ifa_b_mid-bom-jlcpcb.csv` | `ifa_b_mid-cpl-jlcpcb.csv` | 5 | 5 |
| 3 | C untuned | `fab/ifa_c_untuned/ifa_c_untuned-gerbers.zip` | `ifa_c_untuned-bom-jlcpcb.csv` | `ifa_c_untuned-cpl-jlcpcb.csv` | 5 | 5 |
| 4 | calibration | `fab/cal_oslt/cal_oslt-gerbers.zip` | `cal_oslt-bom-jlcpcb.csv` | `cal_oslt-cpl-jlcpcb.csv` | 5 | 2 or more |

Three units per design are needed; the other two are spares for bad joints.

## Options, the same for all four (JLCPCB's names)

- [ ] Before uploading: `python analyze.py --check` prints `ok` (the files are the frozen ones).
- [ ] Base material FR-4, 2 layers, size 40.0 x 36.3 mm, 1 design per file, delivery as
      single pieces (no panel).
- [ ] Thickness **0.8 mm**. (The gerber job file says 0.87 mm, the 0.8 mm laminate the design
      declares plus copper. If the fab asks, 0.8 mm finished is right.) Outer copper **1 oz**. Leave the material brand at the default and
      write down what it says.
- [ ] Solder mask **green**, silkscreen white. Vias **tented**.
- [ ] Surface finish **ENIG**, or lead-free HASL if the assembly form does not offer ENIG at
      0.8 mm (the fab's pages disagree). The **same finish on all four**. It only touches the
      connector and resistor pads.
- [ ] **Impedance control: no.** With it the fab may change trace widths or the build.
- [ ] Order number: **specify a location** (`JLCJLCJLCJLC` is on the silkscreen, over the
      ground plane).
- [ ] Confirm production file: **yes**. Reject any change to copper, outline or mask opening.
- [ ] No castellations, no edge plating, no gold fingers. Electrical test: the default.

## Assembly, top side only, "economic"

The fab lists 0.8-1.6 mm, single boards from 10 x 10 mm and 2-50 pieces, no rails needed.

- [ ] U.FL connector: Hirose U.FL-R-SMT-1(10), LCSC C88373. One per antenna board, five on a
      calibration board. LCSC marks it "not recommended for new designs"; it was in stock
      when this was written. Do not accept a substitute.
- [ ] 100 ohm 1 % 0402: UNI-ROYAL 0402WGF1000TCE, LCSC C25076. Two per calibration board.
- [ ] In the placement preview the connector's small signal pad points **toward the antenna**
      (toward the line). The rotations in the CPL files were not checked against JLCPCB's
      own part orientation; correct them in the preview if they are off.
- [ ] If the fab adds rails or tooling holes, they must be **outside** the outline and removed
      cleanly before delivery.

Boards can also be bought bare and soldered by hand; the package files are the same.

## Bench parts

- [ ] 4 U.FL-plug to SMA pigtails, 50 ohm, 1.13 mm or 1.32 mm coax, about 100 mm, all the same
      type; e.g. DFRobot FIT0833. Check that the SMA end mates with your VNA cable or
      buy the adapter. One per session, one for DC checks.
- [ ] 2 Fair-Rite 2661540002 ferrite sleeves (material 61, 6.35 mm bore).
- [ ] U.FL extraction tool, e.g. Hirose U.FL-LP-N-2.
- [ ] Low-density foam block, about 100 mm high, at least 100 x 100 mm.
- [ ] If you do not have them: a VNA to 3.6 GHz (3.4 GHz is the minimum), SMA calibration kit,
      SMA torque wrench. A NanoVNA-H or -H4 does not reach this band with usable range.

## Price, as far as it is known

Read from public pages on 2026-12-23, US dollars, before shipping, duty and tax. No quote was
requested.

| item | price |
|---|---|
| bare boards, 2 layers, five of a design | from 2 per design; the finish may add to it |
| assembly: set-up 8.18, stencil 1.53, one extended part 3.07 | 12.78 per design, 51.12 for four |
| solder joints, 0.0016 each | under 1 in total |
| U.FL connectors (at least 25) and resistors | not found; see the quote |
| pigtail, FIT0833 | about 4.90 each, 20 for four; some sellers pack two |
| ferrite sleeve | about 0.85-1.85 each |

So about 60 for the boards before connectors, finish and shipping. The VNA, calibration kit and
torque wrench are not counted.

## When the boards arrive

- [ ] Check the outline, 40.0 x 36.3 mm, and that the copper matches the render.
- [ ] Follow `PROTOCOL.md`.
