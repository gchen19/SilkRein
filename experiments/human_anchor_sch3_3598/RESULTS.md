# Ballot 3 results: one-defect pairs (SR-3598, part B of SR-3584)

Voted 2026-12-13, 43 of 43 answered, 20 min. Answers: `answers.json`. The tables below are the unedited
output of `score_ballot.py` (judge unsealed after the vote).

## Result

- **Valid.** All 4 identical controls were TIE.
- **The human saw the defect on 33 of 39 pairs** and never preferred the defect side (clean 33 / TIE 6 / defect 0).
- **The judge agreed on 32 of 39** (judge: clean 38, TIE 1, defect 0; 0 of 4 false preferences on controls).
  It never picked the defect side either.
- **All 39 pairs are below part A's salience floor (0.065)**, at 0.003–0.045. The human detected 85 % of them.

## What this means

1. **Part A's ink measure cannot separate a visible defect from an invisible nudge.** Ballot 2's label
   nudges (0.001–0.035, human 0 of 36 noticed) and this ballot's single defects (0.003–0.045, human 33 of 39
   noticed) occupy the same range. With the floor on by default (PR SR-3597 as opened), every pair here would
   have been scored TIE before the judge saw it, discarding 32 correct judge calls. **The floor must not be on
   by default**; how much ink changed is not what a reader responds to.
2. **The judge is good at what a reader sees.** On a recognisable single defect it matches the human closely
   (32 of 39, no opposite calls). Ballot 2's problem was not judge sensitivity in general; it was that the
   SR-2387 / SR-2310 changes did not add or remove anything a reader recognises as a defect.
3. **So the target for the layout algorithm is the defect, not the clearance.** What humans flagged here:
   wires into or through bodies, dangling stubs, detours, crossings, symbols on bodies, overlapping
   references, and — in their own words, on 7 pairs — "unnecessary / duplicate / redundant" labels. Clearance
   margins between text that already does not overlap (ballot 2) did not register.
4. **Pre-registered tier flags** (n = 3 per kind, so each is a lead, not a verdict):
   - re-tier UP: `annotation_over_annotation` (soft, 3/3), `label_over_pin_text` (soft, 2/3),
     `wire_detour` (untiered, 3/3), `unconnected_wire_endpoint` (untiered in the floor, 3/3);
   - re-tier DOWN: `inter_net_power_symbol_overlap` (lethal, 1/3; the injection was a redundant second power
     symbol, which two of three times did not read as wrong).

43 of 43 answered

## 1. controls

4 of 4 TIE; 0 false preference(s) -> ballot VALID

## 2. per kind (human)

| kind | current tier | n | clean / TIE / defect | detection | flag | changed_frac | judge clean / TIE / defect |
|---|---|---|---|---|---|---|---|
| label_over_pin_text | soft | 3 | 2 / 1 / 0 | 0.67 | RE-TIER UP | 0.004–0.009 | 2 / 1 / 0 |
| label_over_label | hard | 3 | 2 / 1 / 0 | 0.67 |  | 0.003–0.008 | 3 / 0 / 0 |
| annotation_over_foreign_body | hard | 3 | 2 / 1 / 0 | 0.67 |  | 0.009–0.012 | 3 / 0 / 0 |
| inter_net_power_symbol_overlap | lethal | 3 | 1 / 2 / 0 | 0.33 | RE-TIER DOWN | 0.003–0.011 | 3 / 0 / 0 |
| wire_on_body | lethal | 3 | 3 / 0 / 0 | 1.00 |  | 0.006–0.017 | 3 / 0 / 0 |
| power_glyph_on_body | lethal | 3 | 3 / 0 / 0 | 1.00 |  | 0.003–0.005 | 3 / 0 / 0 |
| label_over_annotation | hard | 3 | 3 / 0 / 0 | 1.00 |  | 0.004–0.009 | 3 / 0 / 0 |
| wire_detour | untiered (soft in diagnose) | 3 | 3 / 0 / 0 | 1.00 | RE-TIER UP | 0.008–0.025 | 3 / 0 / 0 |
| inter_net_wire_crossing | lethal | 3 | 3 / 0 / 0 | 1.00 |  | 0.015–0.045 | 3 / 0 / 0 |
| label_inside_body | hard | 3 | 2 / 1 / 0 | 0.67 |  | 0.004–0.005 | 3 / 0 / 0 |
| unconnected_wire_endpoint | untiered (hard in diagnose) | 3 | 3 / 0 / 0 | 1.00 | RE-TIER UP | 0.003–0.004 | 3 / 0 / 0 |
| annotation_over_annotation | soft | 3 | 3 / 0 / 0 | 1.00 | RE-TIER UP | 0.004–0.041 | 3 / 0 / 0 |
| wire_through_own_power_body | hard | 3 | 3 / 0 / 0 | 1.00 |  | 0.010–0.034 | 3 / 0 / 0 |

pooled: clean 33 / TIE 6 / defect 0 of 39

## 3. salience vs detection (reported only)

| page | pair | kind | changed_frac | below floor | human | judge |
|---|---|---|---|---|---|---|
| p02 | d16_debug_header_bdm26 | label_over_label | 0.0030 | yes | TIE | clean |
| p16 | d34_debug_header_cortex10 | unconnected_wire_endpoint | 0.0031 | yes | clean | clean |
| p32 | d09_debug_header_cortex10 | power_glyph_on_body | 0.0035 | yes | clean | clean |
| p41 | d11_mcu_quad_decoupling | inter_net_power_symbol_overlap | 0.0035 | yes | TIE | clean |
| p21 | d24_usb_front_end_c | label_over_annotation | 0.0036 | yes | clean | clean |
| p25 | d18_mcu_quad_decoupling | label_over_label | 0.0037 | yes | clean | clean |
| p20 | d36_i2c_bidir_ports | unconnected_wire_endpoint | 0.0038 | yes | clean | clean |
| p13 | d19_usb_front_end_c | label_inside_body | 0.0038 | yes | clean | clean |
| p26 | d21_ldo_3v3_board | label_inside_body | 0.0040 | yes | clean | clean |
| p19 | d29_usb_front_end_c | label_over_pin_text | 0.0042 | yes | clean | TIE |
| p27 | d35_opamp_sallen_key | unconnected_wire_endpoint | 0.0043 | yes | clean | clean |
| p30 | d32_mcu_quad_decoupling | annotation_over_annotation | 0.0043 | yes | clean | clean |
| p07 | d07_common_source_amp | power_glyph_on_body | 0.0045 | yes | clean | clean |
| p31 | d20_debug_header_cortex10 | label_inside_body | 0.0053 | yes | TIE | clean |
| p42 | d08_usb_front_end_c | power_glyph_on_body | 0.0053 | yes | clean | clean |
| p08 | d23_flasher_astable | label_over_annotation | 0.0057 | yes | clean | clean |
| p22 | d04_mcu_quad_decoupling | wire_on_body | 0.0059 | yes | clean | clean |
| p04 | d12_ldo_3v3_board | inter_net_power_symbol_overlap | 0.0060 | yes | TIE | clean |
| p01 | d28_flasher_astable | label_over_pin_text | 0.0061 | yes | TIE | clean |
| p38 | d17_i2c_bidir_ports | label_over_label | 0.0078 | yes | clean | clean |
| p15 | d38_usb_front_end_c | wire_detour | 0.0082 | yes | clean | clean |
| p17 | d30_ldo_3v3_board | label_over_pin_text | 0.0087 | yes | clean | clean |
| p33 | d26_opamp_sallen_key | annotation_over_foreign_body | 0.0089 | yes | clean | clean |
| p03 | d25_common_source_amp | annotation_over_foreign_body | 0.0089 | yes | TIE | clean |
| p12 | d22_common_source_amp | label_over_annotation | 0.0091 | yes | clean | clean |
| p28 | d14_opamp_sallen_key | wire_through_own_power_body | 0.0101 | yes | clean | clean |
| p23 | d10_debug_header_cortex10 | inter_net_power_symbol_overlap | 0.0111 | yes | clean | clean |
| p37 | d27_crystal_load_caps | annotation_over_foreign_body | 0.0119 | yes | clean | clean |
| p06 | d06_ldo_3v3_board | wire_on_body | 0.0123 | yes | clean | clean |
| p34 | d33_crystal_load_caps | annotation_over_annotation | 0.0128 | yes | clean | clean |
| p29 | d15_crystal_load_caps | wire_through_own_power_body | 0.0140 | yes | clean | clean |
| p11 | d01_opamp_sallen_key | inter_net_wire_crossing | 0.0151 | yes | clean | clean |
| p10 | d05_i2c_bidir_ports | wire_on_body | 0.0175 | yes | clean | clean |
| p35 | d37_flasher_astable | wire_detour | 0.0236 | yes | clean | clean |
| p09 | d39_opamp_sallen_key | wire_detour | 0.0250 | yes | clean | clean |
| p43 | d13_i2c_bidir_ports | wire_through_own_power_body | 0.0344 | yes | clean | clean |
| p24 | d31_common_source_amp | annotation_over_annotation | 0.0406 | yes | clean | clean |
| p39 | d02_crystal_load_caps | inter_net_wire_crossing | 0.0446 | yes | clean | clean |
| p14 | d03_flasher_astable | inter_net_wire_crossing | 0.0447 | yes | clean | clean |

below the floor (0.065): human detected 33 of 39 (0.85)

## 4. reasons

- **label_over_pin_text**
  - p01 flasher_astable: human TIE — (none); judge clean — LEFT has a 'GND' net label crammed against J1 that overlaps the connector body and its pin-2 wire, making it hard to read; RIGHT is otherwis
  - p17 ldo_3v3_board: human clean — GND netlabel is unnecesssary; judge clean — In LEFT, the GND net label under U1 collides with the GND pin's number '1' and its lead, making that text illegible. RIGHT drops the label a
  - p19 usb_front_end_c: human clean — unnecessary GND netlabel; judge TIE — The two drawings are identical except for a redundant GND net label on U1 pin 8 in LEFT, which sits right next to a ground symbol and change
- **label_over_label**
  - p02 debug_header_bdm26: human TIE — (none); judge clean — In LEFT, a rotated DSO label overlaps the DSI label at U1 pins 5/6, making both hard to read and unclear about which pin each belongs to. RI
  - p25 mcu_quad_decoupling: human clean — redundant GND netlabel on A; judge clean — In LEFT, a rotated 'GND' label is drawn on top of the nREST net label, making both illegible and leaving it unclear which wire the GND belon
  - p38 i2c_bidir_ports: human clean — SCL SDA overlap; judge clean — LEFT has a stray vertical 'SCL' label overlapping the 'SDA' label near R1, making both illegible and confusing the nets; RIGHT is otherwise 
- **annotation_over_foreign_body**
  - p03 common_source_amp: human TIE — (none); judge clean — In LEFT, the Cin reference sits on top of Q1's MOSFET symbol, far from its own capacitor, which makes it both illegible and misleading. RIGH
  - p33 opamp_sallen_key: human clean — confusing C1 C2 overlap; judge clean — In LEFT the C1 reference sits right against the middle capacitor (C2), so the two references look like they name the same part. RIGHT places
  - p37 crystal_load_caps: human clean — weird Cl1 label; judge clean — In LEFT the Cl1 reference sits on top of the crystal Y1's body and lead, which makes it hard to read and unclear which part it names. RIGHT 
- **inter_net_power_symbol_overlap**
  - p04 ldo_3v3_board: human TIE — (none); judge clean — RIGHT adds a second ground symbol on J2 pin 2's wire that sits crowded against the +3V3 label and power arrow, which reads ambiguously. LEFT
  - p23 debug_header_cortex10: human clean — duplicate 3V3 label on P1; judge clean — LEFT adds a redundant rotated +3V3 symbol at J1 pin 1 whose label collides with the power flag and the pin 3 ground wiring, making that area
  - p41 mcu_quad_decoupling: human TIE — (none); judge clean — The two drawings are identical except at the Cbulk/C3 group. There RIGHT adds a redundant second ground symbol hanging off the ground wire, 
- **wire_on_body**
  - p06 ldo_3v3_board: human clean — AMS117 wire to C2 crossed over C2 symbol; judge clean — In LEFT the VO output wire runs into C2 between its plates, which hides how C2 actually connects. RIGHT routes VO up and onto C2's top lead,
  - p10 i2c_bidir_ports: human clean — SDA wire overlap on R1; judge clean — In RIGHT, the SDA wire is routed straight through R1's body, which misleadingly suggests a connection across the resistor. LEFT connects SDA
  - p22 mcu_quad_decoupling: human clean — weird wire on R1 to nRESET; judge clean — LEFT routes the nRESET wire up and into the middle of R1's body, which makes the connection ambiguous. RIGHT places the nRESET label directl
- **power_glyph_on_body**
  - p07 common_source_amp: human clean — weird 5V symbol; judge clean — LEFT has a +5V power symbol and a stray symbol overlapping the Cout capacitor body, which garbles the text and implies a false connection at
  - p32 debug_header_cortex10: human clean — weird gnd symbol placement on R1; judge clean — LEFT has an extra arrow/flag symbol sitting on top of R1's body, which clutters the part and makes its connections unclear. RIGHT draws R1 c
  - p42 usb_front_end_c: human clean — +3v3 netlabel confusion on A; judge clean — RIGHT has a stray +3V3 power symbol drawn on top of R1's body, which falsely suggests R1 connects to 3V3 and obscures the resistor. LEFT is 
- **label_over_annotation**
  - p08 flasher_astable: human clean — GND label overlap on A; judge clean — The two drawings are otherwise identical, but in LEFT the GND label at Q2's emitter collides with the MMBT3904 value text and is hard to rea
  - p12 common_source_amp: human clean — weird OUT netlabel on B; judge clean — LEFT has an extra vertical 'OUT' label crammed against the Cout right pin, overlapping the wire and the '100n' value text, which makes it il
  - p21 usb_front_end_c: human clean — GND netlabel on U2 not needed; judge clean — The two drawings are identical except at U2 pin 2. In LEFT, a stray "GND" label sits on the pin-2 wire and crowds the "U2" reference, which 
- **wire_detour**
  - p09 opamp_sallen_key: human clean — weird V_IN wire.; judge clean — Both drawings share the same layout and the same flaw (R2's 16k value overlapping its body). RIGHT adds a pointless loop: the V_IN input wir
  - p15 usb_front_end_c: human clean — weird wire of USB_DP_CONN to R1; judge clean — Both sheets are otherwise the same. RIGHT routes the USB_DP_CONN wire to R1 on a pointless upward detour that ends near the USBLC6-2SC6 valu
  - p35 flasher_astable: human clean — weird wire on Q2 pin 2; judge clean — Both drawings are the same apart from Q2's emitter. On the LEFT it runs straight down to ground. On the RIGHT it takes a pointless loop out 
- **inter_net_wire_crossing**
  - p11 opamp_sallen_key: human clean — V- wire overlap on Pin2 of opamp; judge clean — In RIGHT, Cvn's wire to the V- pin detours left and crosses the pin-2 feedback wire twice with no junction dots, which makes the connectivit
  - p14 flasher_astable: human clean — wire overlap of A; judge clean — In RIGHT a long wire runs straight through Q1's body and crosses Q2's base line on a detour down to y≈930, which misleads about connectivity
  - p39 crystal_load_caps: human clean — weird wire of Y1 clock connection to  MCU; judge clean — RIGHT routes the crystal wire in a long loop up through the VCC/decoupling area. It crosses the VCC wires and the 100nF label, and passes ne
- **label_inside_body**
  - p13 usb_front_end_c: human clean — weird 3V3 netlabel on A; judge clean — RIGHT has an extra rotated '+3V3' label crammed against U1's body near the VDD pin, where it overlaps the part outline and pin text. LEFT ke
  - p26 ldo_3v3_board: human clean — duplicate VIN on B; judge clean — LEFT has a second "VIN" label at U1 pin 3 that overlaps the red pin number "3" and crowds the wire, making it hard to read. RIGHT omits that
  - p31 debug_header_cortex10: human TIE — (none); judge clean — LEFT has an extra '+3V3' net label sitting on J1's top-left corner beside pin 1. It overlaps the connector body and suggests a wrong connect
- **unconnected_wire_endpoint**
  - p16 debug_header_cortex10: human clean — weird wire of P3; judge clean — Both drawings are otherwise identical. At J1 pins 3/5, RIGHT has a dangling wire stub rising from the junction dot, which suggests a connect
  - p20 i2c_bidir_ports: human clean — weird wire on U1 pin 1; judge clean — LEFT has a stray junction dot with a dangling wire stub off the +3V3 line near U1, which suggests a connection that isn't there. RIGHT is ot
  - p27 opamp_sallen_key: human clean — weird wire on V- on A; judge clean — The two drawings are otherwise identical, but RIGHT adds a dangling vertical wire stub with a junction dot at Cvn's ground side. That stub s
- **annotation_over_annotation**
  - p24 common_source_amp: human clean — 2N7002 label overlap; judge clean — In RIGHT, Q1's '2N7002' value label has been moved far from the transistor. It now sits across the Rb1 resistor body and overlaps Cin's '100
  - p30 mcu_quad_decoupling: human clean — C1 C2 overlap; judge clean — LEFT draws the C1 and C2 references on top of each other ('C2C1'), which is unreadable, and leaves the third decoupling cap with no referenc
  - p34 crystal_load_caps: human clean — 22pF U1 overlap; judge clean — RIGHT places a stray 'U1' reference far from the MCU, where it overlaps Cl1's '22pF' value text. LEFT keeps U1 beside its part with no overl
- **wire_through_own_power_body**
  - p28 opamp_sallen_key: human clean — GND symbol overlaps wire in A; judge clean — In LEFT, C2's ground symbol is drawn upside down and sits on top of C2's lead at the junction, so it reads like a supply arrow and its attac
  - p29 crystal_load_caps: human clean — GND symbol wire overlap on A; judge clean — Both drawings are otherwise identical, but they differ at Cl2's ground. LEFT points that ground symbol downward in the usual way. RIGHT turn
  - p43 i2c_bidir_ports: human clean — 3V3 power label wire overlap; judge clean — In LEFT, R1's +3V3 power symbol is turned sideways: its rotated label lands on its own wire and arrow, and the wire runs past the arrow, so 

## 5. judge (unsealed)

judge control false preferences: 0 of 4; human = judge on 32 of 39 defect pairs

time: 20 min
