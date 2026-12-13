# cluster_u3 (BQ25622 charger) — parts & nets

## Parts

- **C2** 10uF  `Device:C`
- **C3** 0.1uF  `Device:C`
- **C4** 47nF  `Device:C`
- **C5** 4.7uF  `Device:C`
- **C6** 10uF  `Device:C`
- **C7** 10uF  `Device:C`
- **C8** 10uF  `Device:C`
- **D5** Green LED  `Device:LED`
- **D6** Yellow LED  `Device:LED`
- **J7** DNP  `Connector_Generic:Conn_01x02`
- **L1** 1uH  `Device:L`
- **R1** 1K  `Device:R`
- **R11** 100K  `Device:R`
- **R2** 5.23K  `Device:R`
- **R29** 470  `Device:R`
- **R3** 30.1K  `Device:R`
- **R30** 470  `Device:R`
- **R7** 10K  `Device:R`
- **R8** 100K  `Device:R`
- **R9** 100K  `Device:R`
- **U3** BQ25622RYKR  `BQ25622RYKR:BQ25622RYKR`

## Nets (ref.pad members)

- **+3V0**: D5.2, D6.2, R11.1, R7.2, R9.1
- **+BATT**: C6.1, U3.8
- **+VSYS**: C7.1, C8.1, L1.1, U3.9
- **BQ25622_CE**: R8.1, U3.14
- **BQ25622_PG**: R29.2, R9.2, U3.3
- **BQ25622_QON**: R11.2, U3.7
- **BQ25622_STAT**: R30.2, R7.1, U3.10
- **GND**: C2.2, C3.2, C5.2, C6.2, C7.2, C8.2, J7.2, R1.2, R3.2, R8.2, U3.15
- **Net-(C4-Pad2)**: C4.2, U3.1
- **Net-(C5-Pad1)**: C5.1, U3.2
- **Net-(D5-Pad1)**: D5.1, R29.1
- **Net-(D6-Pad1)**: D6.1, R30.1
- **Net-(J7-Pad1)**: J7.1, R2.2, R3.1, U3.6
- **Net-(R1-Pad1)**: R1.1, U3.4
- **Net-(R2-Pad1)**: R2.1, U3.5
- **Net-(U3-Pad11)**: U3.11
- **Net-(U3-Pad12)**: U3.12
- **Net-(U3-Pad13)**: U3.13
- **Net-(U3-Pad17)**: U3.17, C2.1, C3.1
- **Net-(U3-Pad18)**: U3.18
- **SW**: C4.1, L1.2, U3.16

## U3 (BQ25622) pin map

- pin  1 **BTST** → Net-(C4-Pad2)
- pin  2 **REGN** → Net-(C5-Pad1)
- pin  3 **PG** → BQ25622_PG
- pin  4 **ILIM** → Net-(R1-Pad1)
- pin  5 **TS_BIAS** → Net-(R2-Pad1)
- pin  6 **TS** → Net-(J7-Pad1)
- pin  7 **QON** → BQ25622_QON
- pin  8 **BAT** → +BATT
- pin  9 **SYS** → +VSYS
- pin 10 **STAT** → BQ25622_STAT
- pin 11 **INT** → Net-(U3-Pad11)
- pin 12 **SDA** → Net-(U3-Pad12)
- pin 13 **SCL** → Net-(U3-Pad13)
- pin 14 **CE** → BQ25622_CE
- pin 15 **GND** → GND
- pin 16 **SW** → SW
- pin 17 **PMID** → Net-(U3-Pad17)
- pin 18 **VBUS** → Net-(U3-Pad18)
