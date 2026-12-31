(kicad_sch
	(version 20250114)
	(generator "kicad_mcp_sch_gd")
	(generator_version "0.1")
	(uuid "<UUID>")
	(paper "A4")
	(lib_symbols
	(symbol "Device:C"
		(pin_numbers
			(hide yes)
		)
		(pin_names
			(offset 0.254)
		)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(in_pos_files yes)
		(duplicate_pin_numbers_are_jumpers no)
		(property "Reference" "C"
			(at 0.635 2.54 0)
			(show_name no)
			(do_not_autoplace no)
			(effects
				(font
					(size 1.27 1.27)
				)
				(justify left)
			)
		)
		(property "Value" "C"
			(at 0.635 -2.54 0)
			(show_name no)
			(do_not_autoplace no)
			(effects
				(font
					(size 1.27 1.27)
				)
				(justify left)
			)
		)
		(property "Footprint" ""
			(at 0.9652 -3.81 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Datasheet" ""
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Description" "Unpolarized capacitor"
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "ki_keywords" "cap capacitor"
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "ki_fp_filters" "C_*"
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(symbol "C_0_1"
			(polyline
				(pts
					(xy -2.032 0.762) (xy 2.032 0.762)
				)
				(stroke
					(width 0.508)
					(type default)
				)
				(fill
					(type none)
				)
			)
			(polyline
				(pts
					(xy -2.032 -0.762) (xy 2.032 -0.762)
				)
				(stroke
					(width 0.508)
					(type default)
				)
				(fill
					(type none)
				)
			)
		)
		(symbol "C_1_1"
			(pin passive line
				(at 0 3.81 270)
				(length 2.794)
				(name ""
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin passive line
				(at 0 -3.81 90)
				(length 2.794)
				(name ""
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
		)
		(embedded_fonts no)
	)
	(symbol "Device:R"
		(pin_numbers
			(hide yes)
		)
		(pin_names
			(offset 0)
		)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(in_pos_files yes)
		(duplicate_pin_numbers_are_jumpers no)
		(property "Reference" "R"
			(at 2.032 0 90)
			(show_name no)
			(do_not_autoplace no)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Value" "R"
			(at 0 0 90)
			(show_name no)
			(do_not_autoplace no)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Footprint" ""
			(at -1.778 0 90)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Datasheet" ""
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Description" "Resistor"
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "ki_keywords" "R res resistor"
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "ki_fp_filters" "R_*"
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(symbol "R_0_1"
			(rectangle
				(start -1.016 -2.54)
				(end 1.016 2.54)
				(stroke
					(width 0.254)
					(type default)
				)
				(fill
					(type none)
				)
			)
		)
		(symbol "R_1_1"
			(pin passive line
				(at 0 3.81 270)
				(length 1.27)
				(name ""
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin passive line
				(at 0 -3.81 90)
				(length 1.27)
				(name ""
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
		)
		(embedded_fonts no)
	)
	(symbol "LTM4644:LTM4644"
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(in_pos_files yes)
		(duplicate_pin_numbers_are_jumpers no)
		(property "Reference" "U"
			(at 0 5.08 0)
			(show_name no)
			(do_not_autoplace no)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Value" "LTM4644"
			(at 0 -5.08 0)
			(show_name no)
			(do_not_autoplace no)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Footprint" "kicad_mcp_lcsc:BGA-77_L15.0-W9.0-R11-C7-P1.27-TL"
			(at 0 -7.62 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Datasheet" "https://lcsc.com/product-detail/DC-DC-Converters_LINEAR_LTM4644EY-PBF_LTM4644EY-PBF_C108020.html"
			(at 0 -10.16 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Description" ""
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Manufacturer" "ADI(亚德诺)"
			(at 0 -12.7 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "MPN" "LTM4644"
			(at 0 -15.24 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "LCSC Part" "C108020"
			(at 0 -17.78 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "ki_keywords" "Power Modules"
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(symbol "LTM4644_1_1"
			(rectangle
				(start -5.08 21.59)
				(end 10.16 -21.59)
				(stroke
					(width 0)
					(type default)
				)
				(fill
					(type background)
				)
			)
			(pin unspecified line
				(at -10.16 19.05 0)
				(length 5.08)
				(name "VOUT1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "A1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 16.51 0)
				(length 5.08)
				(name "VOUT1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "A2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 13.97 0)
				(length 5.08)
				(name "VOUT1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "A3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 6.35 0)
				(length 5.08)
				(name "VOUT2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "C1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 3.81 0)
				(length 5.08)
				(name "VOUT2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "D1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 1.27 0)
				(length 5.08)
				(name "VOUT2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "D2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -3.81 0)
				(length 5.08)
				(name "VOUT3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "F1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -6.35 0)
				(length 5.08)
				(name "VOUT3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "G1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -8.89 0)
				(length 5.08)
				(name "VOUT3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "G2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -13.97 0)
				(length 5.08)
				(name "VOUT4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "J1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -16.51 0)
				(length 5.08)
				(name "VOUT4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "K1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -19.05 0)
				(length 5.08)
				(name "VOUT4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "K2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
		)
		(symbol "LTM4644_2_1"
			(rectangle
				(start -5.08 21.59)
				(end 15.24 -21.59)
				(stroke
					(width 0)
					(type default)
				)
				(fill
					(type background)
				)
			)
			(pin unspecified line
				(at -10.16 19.05 0)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "A4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 16.51 0)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "A5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 11.43 0)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "B1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 8.89 0)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "B2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 3.81 0)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "C5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -1.27 0)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "D3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -3.81 0)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "D4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -6.35 0)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "D5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -11.43 0)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "E1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -13.97 0)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "E2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 19.05 180)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "F5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -19.05 0)
				(length 5.08)
				(name "SGND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "F7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 13.97 180)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "G3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 11.43 180)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "G4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 8.89 180)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "G5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 3.81 180)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "H1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 1.27 180)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "H2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 -3.81 180)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "J5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 -8.89 180)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "K3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 -11.43 180)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "K4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 -16.51 180)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "L1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 -19.05 180)
				(length 5.08)
				(name "GND"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "L2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
		)
		(symbol "LTM4644_3_1"
			(rectangle
				(start -5.08 8.89)
				(end 15.24 -11.43)
				(stroke
					(width 0)
					(type default)
				)
				(fill
					(type background)
				)
			)
			(pin unspecified line
				(at -10.16 6.35 0)
				(length 5.08)
				(name "VIN1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "B3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 3.81 0)
				(length 5.08)
				(name "VIN1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "B4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 1.27 0)
				(length 5.08)
				(name "SVIN1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "B5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -3.81 0)
				(length 5.08)
				(name "VIN2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "E3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -6.35 0)
				(length 5.08)
				(name "VIN2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "E4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -10.16 -8.89 0)
				(length 5.08)
				(name "SVIN2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "E5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 6.35 180)
				(length 5.08)
				(name "VIN3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "H3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 3.81 180)
				(length 5.08)
				(name "VIN3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "H4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 1.27 180)
				(length 5.08)
				(name "SVIN3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "H5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 -3.81 180)
				(length 5.08)
				(name "VIN4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "L3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 -6.35 180)
				(length 5.08)
				(name "VIN4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "L4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 20.32 -8.89 180)
				(length 5.08)
				(name "SVIN4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "L5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
		)
		(symbol "LTM4644_4_1"
			(rectangle
				(start -10.16 21.59)
				(end 20.32 -39.37)
				(stroke
					(width 0)
					(type default)
				)
				(fill
					(type background)
				)
			)
			(pin unspecified line
				(at -15.24 19.05 0)
				(length 5.08)
				(name "TRACK/SS1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "A6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 16.51 0)
				(length 5.08)
				(name "FB1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "A7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 11.43 0)
				(length 5.08)
				(name "MODE1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "B6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 8.89 0)
				(length 5.08)
				(name "COMP1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "B7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 3.81 0)
				(length 5.08)
				(name "PGOOD2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "C2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 1.27 0)
				(length 5.08)
				(name "PGOOD1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "C3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 -1.27 0)
				(length 5.08)
				(name "INTVCC1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "C4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 -3.81 0)
				(length 5.08)
				(name "RUN1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "C6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 -6.35 0)
				(length 5.08)
				(name "CLKIN"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "C7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 -11.43 0)
				(length 5.08)
				(name "TRACK/SS2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "D6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 -13.97 0)
				(length 5.08)
				(name "FB2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "D7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 -19.05 0)
				(length 5.08)
				(name "MODE2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "E6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at -15.24 -21.59 0)
				(length 5.08)
				(name "COMP2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "E7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 19.05 180)
				(length 5.08)
				(name "PGOOD3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "F2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 16.51 180)
				(length 5.08)
				(name "TEMP"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "F3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 13.97 180)
				(length 5.08)
				(name "INTVCC2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "F4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 11.43 180)
				(length 5.08)
				(name "RUN2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "F6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 6.35 180)
				(length 5.08)
				(name "TRACK/SS3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "G6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 3.81 180)
				(length 5.08)
				(name "FB3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "G7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -1.27 180)
				(length 5.08)
				(name "MODE3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "H6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -3.81 180)
				(length 5.08)
				(name "COMP3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "H7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -8.89 180)
				(length 5.08)
				(name "PGOOD4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "J2"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -11.43 180)
				(length 5.08)
				(name "CLKOUT"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "J3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -13.97 180)
				(length 5.08)
				(name "INTVCC3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "J4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -16.51 180)
				(length 5.08)
				(name "RUN3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "J6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -19.05 180)
				(length 5.08)
				(name "FB4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "J7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -24.13 180)
				(length 5.08)
				(name "INTVCC4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "K5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -26.67 180)
				(length 5.08)
				(name "TRACK/SS4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "K6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -29.21 180)
				(length 5.08)
				(name "RUN4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "K7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -34.29 180)
				(length 5.08)
				(name "MODE4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "L6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin unspecified line
				(at 25.4 -36.83 180)
				(length 5.08)
				(name "COMP4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "L7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
		)
		(embedded_fonts no)
	)
	(symbol "power:GND"
		(power global)
		(pin_numbers
			(hide yes)
		)
		(pin_names
			(offset 0)
			(hide yes)
		)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(in_pos_files yes)
		(duplicate_pin_numbers_are_jumpers no)
		(property "Reference" "#PWR"
			(at 0 -6.35 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Value" "GND"
			(at 0 -3.81 0)
			(show_name no)
			(do_not_autoplace no)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Footprint" ""
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Datasheet" ""
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Description" "Power symbol creates a global label with name \"GND\" , ground"
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "ki_keywords" "global power"
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(symbol "GND_0_1"
			(polyline
				(pts
					(xy 0 0) (xy 0 -1.27) (xy 1.27 -1.27) (xy 0 -2.54) (xy -1.27 -1.27) (xy 0 -1.27)
				)
				(stroke
					(width 0)
					(type default)
				)
				(fill
					(type none)
				)
			)
		)
		(symbol "GND_1_1"
			(pin power_in line
				(at 0 0 270)
				(length 0)
				(name ""
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
		)
		(embedded_fonts no)
	)
	(symbol "power:PWR_FLAG"
		(power global)
		(pin_numbers
			(hide yes)
		)
		(pin_names
			(offset 0)
			(hide yes)
		)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(in_pos_files yes)
		(duplicate_pin_numbers_are_jumpers no)
		(property "Reference" "#FLG"
			(at 0 1.905 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Value" "PWR_FLAG"
			(at 0 3.81 0)
			(show_name no)
			(do_not_autoplace no)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Footprint" ""
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Datasheet" ""
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Description" "Special symbol for telling ERC where power comes from"
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "ki_keywords" "flag power"
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(symbol "PWR_FLAG_0_0"
			(pin power_out line
				(at 0 0 90)
				(length 0)
				(name ""
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "1"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
		)
		(symbol "PWR_FLAG_0_1"
			(polyline
				(pts
					(xy 0 0) (xy 0 1.27) (xy -1.016 1.905) (xy 0 2.54) (xy 1.016 1.905) (xy 0 1.27)
				)
				(stroke
					(width 0)
					(type default)
				)
				(fill
					(type none)
				)
			)
		)
		(embedded_fonts no)
	)
	)
	(rectangle
		(start 29.21 52.778) (end 268.478 155.84)
		(stroke (width 0.15) (type solid) (color 120 120 120 180))
		(fill (type none))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "Device:C")
		(at 38.1000 74.9300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C1"
			(at 43.1320 74.9300 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "22uF"
			(at 33.0680 74.9300 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 38.1000 74.9300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "C1")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:C")
		(at 113.0300 124.4600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C2"
			(at 107.9980 124.4600 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "22uF"
			(at 102.9180 124.4600 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 113.0300 124.4600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "C2")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:C")
		(at 257.8100 105.4100 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C3"
			(at 262.8420 105.4100 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "22uF"
			(at 262.8420 110.4900 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 257.8100 105.4100 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "C3")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:C")
		(at 261.6200 116.8400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C4"
			(at 266.6520 116.8400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "22uF"
			(at 271.7320 116.8400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 261.6200 116.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "C4")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:C")
		(at 45.7200 68.5800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C5"
			(at 50.7520 68.5800 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "22uF"
			(at 50.7520 73.6600 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_1206"
			(at 45.7200 68.5800 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "C5")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:C")
		(at 109.2200 93.9800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C6"
			(at 114.2520 93.9800 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "47uF"
			(at 104.1880 93.9800 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 109.2200 93.9800 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "C6")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:C")
		(at 97.7900 115.5700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C7"
			(at 97.7900 124.4120 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "47uF"
			(at 92.7580 115.5700 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 97.7900 115.5700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "C7")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:C")
		(at 107.9500 121.9200 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C8"
			(at 102.9180 121.9200 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "47uF"
			(at 102.9180 127.0000 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 107.9500 121.9200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "C8")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:C")
		(at 109.2200 139.7000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C9"
			(at 109.2200 143.4620 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "47uF"
			(at 99.1080 139.7000 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 109.2200 139.7000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "C9")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 34.2900 111.7600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R1"
			(at 38.3060 109.2200 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "40.2k"
			(at 38.3060 104.1400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 34.2900 111.7600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "R1")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 43.1800 133.3500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R2"
			(at 47.1960 133.3500 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "40.2k"
			(at 39.1640 133.3500 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 43.1800 133.3500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "R2")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 45.7200 116.8400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R3"
			(at 49.7360 114.3000 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "40.2k"
			(at 49.7360 119.3800 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 45.7200 116.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "R3")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 53.3400 135.8900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R4"
			(at 57.3560 133.3500 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "40.2k"
			(at 57.3560 138.4300 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 53.3400 135.8900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "R4")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "LTM4644:LTM4644")
		(at 127.0000 114.3000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 182.8800 156.6700 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "LTM4644"
			(at 182.8800 159.2100 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "LTM4644_BGA77"
			(at 127.0000 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "A1" (uuid "<UUID>"))
		(pin "A2" (uuid "<UUID>"))
		(pin "A3" (uuid "<UUID>"))
		(pin "C1" (uuid "<UUID>"))
		(pin "D1" (uuid "<UUID>"))
		(pin "D2" (uuid "<UUID>"))
		(pin "F1" (uuid "<UUID>"))
		(pin "G1" (uuid "<UUID>"))
		(pin "G2" (uuid "<UUID>"))
		(pin "J1" (uuid "<UUID>"))
		(pin "K1" (uuid "<UUID>"))
		(pin "K2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "U1")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "LTM4644:LTM4644")
		(at 152.4000 114.3000 0)
		(unit 2)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 175.7200 111.7600 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Value" "LTM4644"
			(at 175.7200 116.8400 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Footprint" "LTM4644_BGA77"
			(at 152.4000 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "A4" (uuid "<UUID>"))
		(pin "A5" (uuid "<UUID>"))
		(pin "B1" (uuid "<UUID>"))
		(pin "B2" (uuid "<UUID>"))
		(pin "C5" (uuid "<UUID>"))
		(pin "D3" (uuid "<UUID>"))
		(pin "D4" (uuid "<UUID>"))
		(pin "D5" (uuid "<UUID>"))
		(pin "E1" (uuid "<UUID>"))
		(pin "E2" (uuid "<UUID>"))
		(pin "F5" (uuid "<UUID>"))
		(pin "F7" (uuid "<UUID>"))
		(pin "G3" (uuid "<UUID>"))
		(pin "G4" (uuid "<UUID>"))
		(pin "G5" (uuid "<UUID>"))
		(pin "H1" (uuid "<UUID>"))
		(pin "H2" (uuid "<UUID>"))
		(pin "J5" (uuid "<UUID>"))
		(pin "K3" (uuid "<UUID>"))
		(pin "K4" (uuid "<UUID>"))
		(pin "L1" (uuid "<UUID>"))
		(pin "L2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "U1")
					(unit 2)
				)
			)
		)
	)
	(symbol
		(lib_id "LTM4644:LTM4644")
		(at 187.9600 114.3000 0)
		(unit 3)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 211.2800 111.7600 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Value" "LTM4644"
			(at 211.2800 116.8400 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Footprint" "LTM4644_BGA77"
			(at 187.9600 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "B3" (uuid "<UUID>"))
		(pin "B4" (uuid "<UUID>"))
		(pin "B5" (uuid "<UUID>"))
		(pin "E3" (uuid "<UUID>"))
		(pin "E4" (uuid "<UUID>"))
		(pin "E5" (uuid "<UUID>"))
		(pin "H3" (uuid "<UUID>"))
		(pin "H4" (uuid "<UUID>"))
		(pin "H5" (uuid "<UUID>"))
		(pin "L3" (uuid "<UUID>"))
		(pin "L4" (uuid "<UUID>"))
		(pin "L5" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "U1")
					(unit 3)
				)
			)
		)
	)
	(symbol
		(lib_id "LTM4644:LTM4644")
		(at 228.6000 114.3000 0)
		(unit 4)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 251.9200 111.7600 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Value" "LTM4644"
			(at 251.9200 116.8400 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Footprint" "LTM4644_BGA77"
			(at 228.6000 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "A6" (uuid "<UUID>"))
		(pin "A7" (uuid "<UUID>"))
		(pin "B6" (uuid "<UUID>"))
		(pin "B7" (uuid "<UUID>"))
		(pin "C2" (uuid "<UUID>"))
		(pin "C3" (uuid "<UUID>"))
		(pin "C4" (uuid "<UUID>"))
		(pin "C6" (uuid "<UUID>"))
		(pin "C7" (uuid "<UUID>"))
		(pin "D6" (uuid "<UUID>"))
		(pin "D7" (uuid "<UUID>"))
		(pin "E6" (uuid "<UUID>"))
		(pin "E7" (uuid "<UUID>"))
		(pin "F2" (uuid "<UUID>"))
		(pin "F3" (uuid "<UUID>"))
		(pin "F4" (uuid "<UUID>"))
		(pin "F6" (uuid "<UUID>"))
		(pin "G6" (uuid "<UUID>"))
		(pin "G7" (uuid "<UUID>"))
		(pin "H6" (uuid "<UUID>"))
		(pin "H7" (uuid "<UUID>"))
		(pin "J2" (uuid "<UUID>"))
		(pin "J3" (uuid "<UUID>"))
		(pin "J4" (uuid "<UUID>"))
		(pin "J6" (uuid "<UUID>"))
		(pin "J7" (uuid "<UUID>"))
		(pin "K5" (uuid "<UUID>"))
		(pin "K6" (uuid "<UUID>"))
		(pin "K7" (uuid "<UUID>"))
		(pin "L6" (uuid "<UUID>"))
		(pin "L7" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "U1")
					(unit 4)
				)
			)
		)
	)
	(symbol
		(lib_id "power:GND")
		(at 142.2400 133.3500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_0_GND"
			(at 145.2400 133.3500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 142.2400 136.9060 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_0_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 34.2900 115.5700) (xy 34.2900 118.1100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(junction
		(at 92.7100 121.9200)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 92.7100 119.3800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_flag_GND"
			(at 95.7100 119.3800 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 92.7100 115.8240 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_flag_GND")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "power:GND")
		(at 172.7200 133.3500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_1_GND"
			(at 169.7200 133.3500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 172.7200 136.9060 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_1_GND")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "power:GND")
		(at 34.2900 118.1100 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_2_GND"
			(at 34.2900 115.1100 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 34.2900 121.6660 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_2_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 38.1000 68.5800) (xy 38.1000 71.1200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 43.1800 139.7000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_3_GND"
			(at 43.1800 136.7000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 43.1800 143.2560 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_3_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 38.1000 78.7400) (xy 38.1000 81.2800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 45.7200 123.1900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_4_GND"
			(at 45.7200 120.1900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 45.7200 126.7460 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_4_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 38.1000 78.7400) (xy 45.7200 78.7400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 53.3400 142.2400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_5_GND"
			(at 53.3400 139.2400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 53.3400 145.7960 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_5_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 43.1800 137.1600) (xy 43.1800 139.7000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 38.1000 81.2800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_6_GND"
			(at 38.1000 78.2800 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 38.1000 84.8360 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_6_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 45.7200 62.2300) (xy 45.7200 64.7700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 113.0300 130.8100 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_7_GND"
			(at 113.0300 127.8100 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 113.0300 134.3660 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_7_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 45.7200 72.3900) (xy 45.7200 78.7400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 106.6800 97.7900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_8_GND"
			(at 106.6800 94.7900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 106.6800 101.3460 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_8_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 45.7200 110.4900) (xy 45.7200 113.0300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 92.7100 121.9200 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_9_GND"
			(at 92.7100 118.9200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 92.7100 125.4760 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_9_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 45.7200 120.6500) (xy 45.7200 123.1900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 53.3400 139.7000) (xy 53.3400 142.2400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 102.8700 128.2700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_10_GND"
			(at 102.8700 125.2700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 102.8700 131.8260 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_10_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 92.7100 119.3800) (xy 92.7100 121.9200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 92.7100 121.9200) (xy 97.7900 121.9200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 109.2200 146.0500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_11_GND"
			(at 109.2200 143.0500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 109.2200 149.6060 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_11_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 97.7900 119.3800) (xy 97.7900 121.9200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 257.8100 111.7600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_12_GND"
			(at 257.8100 108.7600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 257.8100 115.3160 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_12_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 102.8700 128.2700) (xy 107.9500 128.2700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 261.6200 123.1900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_13_GND"
			(at 261.6200 120.1900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 261.6200 126.7460 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_13_GND")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 106.6800 80.0100) (xy 106.6800 95.2500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 106.6800 80.0100) (xy 115.5700 80.0100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 106.6800 97.7900) (xy 109.2200 97.7900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 106.6800 110.4900) (xy 116.8400 110.4900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 107.9500 125.7300) (xy 107.9500 128.2700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 109.2200 87.6300) (xy 109.2200 90.1700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 109.2200 100.3300) (xy 116.8400 100.3300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 109.2200 143.5100) (xy 109.2200 146.0500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 113.0300 114.3000) (xy 113.0300 120.6500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 113.0300 128.2700) (xy 113.0300 130.8100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 115.5700 80.0100) (xy 115.5700 95.2500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 115.5700 95.2500) (xy 116.8400 95.2500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 115.5700 133.3500) (xy 116.8400 133.3500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 142.2400 95.2500) (xy 142.2400 97.7900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 142.2400 97.7900) (xy 142.2400 102.8700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 142.2400 102.8700) (xy 142.2400 105.4100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 142.2400 105.4100) (xy 142.2400 110.4900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 142.2400 110.4900) (xy 142.2400 115.5700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 142.2400 115.5700) (xy 142.2400 118.1100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 142.2400 118.1100) (xy 142.2400 120.6500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 142.2400 120.6500) (xy 142.2400 125.7300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 142.2400 125.7300) (xy 142.2400 128.2700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 142.2400 128.2700) (xy 142.2400 133.3500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 172.7200 95.2500) (xy 172.7200 100.3300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 172.7200 100.3300) (xy 172.7200 102.8700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 172.7200 102.8700) (xy 172.7200 105.4100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 172.7200 105.4100) (xy 172.7200 110.4900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 172.7200 110.4900) (xy 172.7200 113.0300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 172.7200 113.0300) (xy 172.7200 118.1100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 172.7200 118.1100) (xy 172.7200 123.1900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 172.7200 123.1900) (xy 172.7200 125.7300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 172.7200 125.7300) (xy 172.7200 130.8100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 172.7200 130.8100) (xy 172.7200 133.3500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 254.0000 102.8700) (xy 255.2700 102.8700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 255.2700 87.6300) (xy 255.2700 102.8700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 255.2700 87.6300) (xy 261.6200 87.6300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 257.8100 109.2200) (xy 257.8100 111.7600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 261.6200 87.6300) (xy 261.6200 102.8700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 261.6200 120.6500) (xy 261.6200 123.1900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(label "FB1"
		(at 34.2900 107.9500 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 38.1000 68.5800 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB2"
		(at 43.1800 129.5400 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 45.7200 62.2300 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB3"
		(at 45.7200 110.4900 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB4"
		(at 53.3400 132.0800 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT2"
		(at 97.7900 111.7600 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT1"
		(at 106.6800 95.2500 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT2"
		(at 106.6800 110.4900 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT3"
		(at 107.9500 118.1100 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT1"
		(at 109.2200 87.6300 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT1"
		(at 109.2200 100.3300 180)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT4"
		(at 109.2200 135.8900 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN2"
		(at 113.0300 114.3000 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT4"
		(at 115.5700 133.3500 90)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT1"
		(at 116.8400 97.7900 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT2"
		(at 116.8400 107.9500 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT2"
		(at 116.8400 113.0300 180)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT3"
		(at 116.8400 118.1100 180)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT3"
		(at 116.8400 120.6500 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT3"
		(at 116.8400 123.1900 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT4"
		(at 116.8400 128.2700 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT4"
		(at 116.8400 130.8100 180)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 177.8000 107.9500 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 177.8000 110.4900 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 177.8000 113.0300 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN2"
		(at 177.8000 118.1100 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN2"
		(at 177.8000 120.6500 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN2"
		(at 177.8000 123.1900 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN3"
		(at 208.2800 107.9500 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN3"
		(at 208.2800 110.4900 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN3"
		(at 208.2800 113.0300 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN4"
		(at 208.2800 118.1100 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN4"
		(at 208.2800 120.6500 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN4"
		(at 208.2800 123.1900 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB1"
		(at 213.3600 97.7900 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 213.3600 118.1100 180)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB2"
		(at 213.3600 128.2700 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "FB3"
		(at 254.0000 110.4900 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN3"
		(at 254.0000 130.8100 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB4"
		(at 254.0000 133.3500 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN4"
		(at 254.0000 143.5100 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN3"
		(at 257.8100 101.6000 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN2"
		(at 261.6200 102.8700 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN4"
		(at 261.6200 113.0300 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(no_connect
		(at 213.3600 95.2500)
		(uuid "<UUID>")
	)
	(no_connect
		(at 213.3600 102.8700)
		(uuid "<UUID>")
	)
	(no_connect
		(at 213.3600 105.4100)
		(uuid "<UUID>")
	)
	(no_connect
		(at 213.3600 110.4900)
		(uuid "<UUID>")
	)
	(no_connect
		(at 213.3600 113.0300)
		(uuid "<UUID>")
	)
	(no_connect
		(at 213.3600 115.5700)
		(uuid "<UUID>")
	)
	(no_connect
		(at 213.3600 120.6500)
		(uuid "<UUID>")
	)
	(no_connect
		(at 213.3600 125.7300)
		(uuid "<UUID>")
	)
	(no_connect
		(at 213.3600 133.3500)
		(uuid "<UUID>")
	)
	(no_connect
		(at 213.3600 135.8900)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 95.2500)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 97.7900)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 100.3300)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 107.9500)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 115.5700)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 118.1100)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 123.1900)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 125.7300)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 128.2700)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 138.4300)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 140.9700)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 148.5900)
		(uuid "<UUID>")
	)
	(no_connect
		(at 254.0000 151.1300)
		(uuid "<UUID>")
	)
	(sheet_instances
		(path "/" (page "1"))
	)
)
