# Arm E (agent layout, MCP mechanics) - afe4ch
Final: ERC 0 (erc.json); DRC 0 errors, 8 silk_overlap warnings, 0 unconnected, 0 parity items (drc.json, --schematic-parity --refill-zones). Freerouting via route_serial `best`: drc_clean, unconnected_after 0, 265 segments, 37 vias, 1 GND pour.
Build: 4 build_project iterations (~2 min each) + one 4.5 min route. Total ~1 h agent time.

## How layout was expressed
Schematic (gen.py -> spec.json): `place` for J1 (left of sheet), the five MCP6004 units (u1..u4 stacked vertically, u5 right), D2-D5 above their unit, U2/J2/U3, C9-C12, R17/D1, R19/R20; chains anchored on each op-amp pin: input (gap, shunt_down Cin, series Rin, label), inverting pin (shunt_down Rg), output (branch: series Rout -> shunt_down Cout -> label; shunt_down Rfb); R18 via shunt chain on U2.9. Board: constraints.json fixed+lock entry for all 42 refs, board.size_mm 88x62, place_board=True, generate_pours=True.
## Where tools did not do what layout said
- Initial `place` of U1 units declined (opamp_noninverting recognizer) until override:true was added.
- Chains for R19/R20 on U2 declined (pin-tip collisions) -> replaced by `place`.
- First input chain put C1 on R3 (anomaly) -> adjusted gaps.
- Most nets (AINn_F, FBn, ADCn, SDA...) end up as net labels / router-owned, not drawn wires: chains only claim a net when every pin is reached. FB loop and clamp-diode connections are by label. Input J1 fan-out is by label/short wires.
- Unit-body/pin geometry is only learned by building and rendering; no way to predict.
- Nothing moved on the board: locked positions honoured exactly. Board positions were chosen blind (I did not iterate on the PCB layout after the first legal result), so the PCB is a sparse, not-optimised arrangement; the schematic and PCB arrangements are independent.
## Assessment
Mechanics (ERC/parity/netlist/routing) worked first time; layout control in schematic is real but coarse: expect 3-4 build+render rounds for modest legibility, residual label clutter (J1 pin labels overlap wires, "FB"/AMP labels near op-amp pins) remains. PCB render hides tracks under pour. Cost: ~10 min of tool wall time, no search/lever budget.
