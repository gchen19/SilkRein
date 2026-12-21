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
		(start 26.67 46.428) (end 267.13 163.46)
		(stroke (width 0.15) (type solid) (color 120 120 120 180))
		(fill (type none))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "Device:C")
		(at 35.5600 68.5800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C1"
			(at 40.5920 68.5800 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "22uF"
			(at 30.5280 68.5800 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 35.5600 68.5800 0)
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
		(at 95.2500 135.8900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C2"
			(at 95.2500 139.6520 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "22uF"
			(at 90.2180 135.8900 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 95.2500 135.8900 0)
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
		(at 259.0800 106.6800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C3"
			(at 264.1120 106.6800 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "22uF"
			(at 269.1920 106.6800 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 259.0800 106.6800 0)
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
		(at 262.8900 118.1100 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C4"
			(at 267.9220 118.1100 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "22uF"
			(at 273.0020 118.1100 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 262.8900 118.1100 0)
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
		(at 43.1800 62.2300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C5"
			(at 48.2120 62.2300 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "22uF"
			(at 38.1480 62.2300 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_1206"
			(at 43.1800 62.2300 0)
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
		(at 91.4400 90.1700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C6"
			(at 96.4720 90.1700 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "47uF"
			(at 86.4080 90.1700 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 91.4400 90.1700 0)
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
		(at 95.2500 101.6000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C7"
			(at 95.2500 105.3620 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "47uF"
			(at 90.2180 101.6000 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 95.2500 101.6000 0)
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
		(at 99.0600 113.0300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C8"
			(at 88.9480 113.0300 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "47uF"
			(at 94.0280 113.0300 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 99.0600 113.0300 0)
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
		(at 99.0600 147.3200 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C9"
			(at 104.0920 147.3200 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "47uF"
			(at 104.0920 152.4000 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0805"
			(at 99.0600 147.3200 0)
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
		(at 31.7500 113.0300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R1"
			(at 35.7660 113.0300 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "40.2k"
			(at 31.7500 102.4100 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 31.7500 113.0300 0)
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
		(at 40.6400 134.6200 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R2"
			(at 44.6560 134.6200 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "40.2k"
			(at 36.6240 134.6200 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 40.6400 134.6200 0)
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
		(at 43.1800 118.1100 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R3"
			(at 47.1960 115.5700 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "40.2k"
			(at 47.1960 120.6500 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 43.1800 118.1100 0)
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
		(at 50.8000 137.1600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R4"
			(at 54.8160 134.6200 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "40.2k"
			(at 54.8160 139.7000 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 50.8000 137.1600 0)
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
		(at 124.4600 115.5700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 249.3800 124.4600 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "LTM4644"
			(at 180.3400 157.9400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "LTM4644_BGA77"
			(at 124.4600 115.5700 0)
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
		(at 149.8600 115.5700 0)
		(unit 2)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 173.1800 113.0300 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Value" "LTM4644"
			(at 173.1800 118.1100 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Footprint" "LTM4644_BGA77"
			(at 149.8600 115.5700 0)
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
		(at 185.4200 115.5700 0)
		(unit 3)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 208.7400 113.0300 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Value" "LTM4644"
			(at 208.7400 118.1100 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Footprint" "LTM4644_BGA77"
			(at 185.4200 115.5700 0)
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
		(at 226.0600 115.5700 0)
		(unit 4)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 249.3800 113.0300 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Value" "LTM4644"
			(at 249.3800 118.1100 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Footprint" "LTM4644_BGA77"
			(at 226.0600 115.5700 0)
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
		(at 139.7000 134.6200 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_0_GND"
			(at 142.7000 134.6200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 139.7000 138.1760 0)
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
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 139.7000 134.6200 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_flag_GND"
			(at 142.7000 134.6200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 139.7000 131.0640 0)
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
		(at 170.1800 134.6200 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_1_GND"
			(at 167.1800 134.6200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 170.1800 138.1760 0)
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
		(at 31.7500 119.3800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_2_GND"
			(at 31.7500 116.3800 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 31.7500 122.9360 0)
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
		(pts (xy 31.7500 116.8400) (xy 31.7500 119.3800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 40.6400 140.9700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_3_GND"
			(at 40.6400 137.9700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 40.6400 144.5260 0)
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
		(pts (xy 35.5600 72.3900) (xy 35.5600 74.9300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 43.1800 124.4600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_4_GND"
			(at 43.1800 121.4600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 43.1800 128.0160 0)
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
		(pts (xy 35.5600 72.3900) (xy 43.1800 72.3900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 50.8000 143.5100 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_5_GND"
			(at 50.8000 140.5100 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 50.8000 147.0660 0)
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
		(pts (xy 40.6400 138.4300) (xy 40.6400 140.9700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 35.5600 74.9300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_6_GND"
			(at 35.5600 71.9300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 35.5600 78.4860 0)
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
		(pts (xy 43.1800 66.0400) (xy 43.1800 72.3900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 95.2500 142.2400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_7_GND"
			(at 95.2500 139.2400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 95.2500 145.7960 0)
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
		(pts (xy 43.1800 121.9200) (xy 43.1800 124.4600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 91.4400 96.5200 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_8_GND"
			(at 91.4400 93.5200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 91.4400 100.0760 0)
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
		(pts (xy 50.8000 140.9700) (xy 50.8000 143.5100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 95.2500 107.9500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_9_GND"
			(at 95.2500 104.9500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 95.2500 111.5060 0)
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
		(pts (xy 91.4400 93.9800) (xy 91.4400 96.5200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 99.0600 119.3800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_10_GND"
			(at 99.0600 116.3800 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 99.0600 122.9360 0)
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
		(pts (xy 95.2500 105.4100) (xy 95.2500 107.9500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 99.0600 153.6700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_11_GND"
			(at 99.0600 150.6700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 99.0600 157.2260 0)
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
		(pts (xy 95.2500 139.7000) (xy 95.2500 142.2400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 259.0800 113.0300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_12_GND"
			(at 259.0800 110.0300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 259.0800 116.5860 0)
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
		(pts (xy 99.0600 116.8400) (xy 99.0600 119.3800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 262.8900 124.4600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_13_GND"
			(at 262.8900 121.4600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 262.8900 128.0160 0)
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
		(pts (xy 99.0600 151.1300) (xy 99.0600 153.6700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 105.4100 96.5200) (xy 114.3000 96.5200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 105.4100 99.0600) (xy 114.3000 99.0600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 105.4100 101.6000) (xy 114.3000 101.6000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 105.4100 109.2200) (xy 114.3000 109.2200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 105.4100 111.7600) (xy 114.3000 111.7600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 105.4100 119.3800) (xy 114.3000 119.3800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 105.4100 121.9200) (xy 114.3000 121.9200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 105.4100 124.4600) (xy 114.3000 124.4600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 105.4100 129.5400) (xy 114.3000 129.5400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 105.4100 132.0800) (xy 114.3000 132.0800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 105.4100 134.6200) (xy 114.3000 134.6200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 109.2200 114.3000) (xy 114.3000 114.3000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 139.7000 96.5200) (xy 139.7000 99.0600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 139.7000 99.0600) (xy 139.7000 104.1400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 139.7000 104.1400) (xy 139.7000 106.6800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 139.7000 106.6800) (xy 139.7000 111.7600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 139.7000 111.7600) (xy 139.7000 116.8400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 139.7000 116.8400) (xy 139.7000 119.3800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 139.7000 119.3800) (xy 139.7000 121.9200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 139.7000 121.9200) (xy 139.7000 127.0000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 139.7000 127.0000) (xy 139.7000 129.5400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 139.7000 129.5400) (xy 139.7000 134.6200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 96.5200) (xy 170.1800 101.6000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 101.6000) (xy 170.1800 104.1400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 104.1400) (xy 170.1800 106.6800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 106.6800) (xy 170.1800 111.7600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 111.7600) (xy 170.1800 114.3000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 114.3000) (xy 170.1800 119.3800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 119.3800) (xy 170.1800 124.4600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 124.4600) (xy 170.1800 127.0000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 127.0000) (xy 170.1800 132.0800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 132.0800) (xy 170.1800 134.6200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 259.0800 110.4900) (xy 259.0800 113.0300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 262.8900 121.9200) (xy 262.8900 124.4600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(label "FB1"
		(at 31.7500 109.2200 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 35.5600 64.7700 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB2"
		(at 40.6400 130.8100 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 43.1800 58.4200 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB3"
		(at 43.1800 114.3000 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB4"
		(at 50.8000 133.3500 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT1"
		(at 91.4400 86.3600 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT2"
		(at 95.2500 97.7900 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN2"
		(at 95.2500 132.0800 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT3"
		(at 99.0600 109.2200 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT4"
		(at 99.0600 143.5100 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VOUT1"
		(at 105.4100 96.5200 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT1"
		(at 105.4100 99.0600 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT1"
		(at 105.4100 101.6000 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT2"
		(at 105.4100 109.2200 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT2"
		(at 105.4100 111.7600 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT3"
		(at 105.4100 119.3800 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT3"
		(at 105.4100 121.9200 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT3"
		(at 105.4100 124.4600 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT4"
		(at 105.4100 129.5400 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT4"
		(at 105.4100 132.0800 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT4"
		(at 105.4100 134.6200 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VOUT2"
		(at 109.2200 114.3000 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 175.2600 109.2200 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 175.2600 111.7600 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 175.2600 114.3000 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN2"
		(at 175.2600 119.3800 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN2"
		(at 175.2600 121.9200 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN2"
		(at 175.2600 124.4600 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN3"
		(at 205.7400 109.2200 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN3"
		(at 205.7400 111.7600 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN3"
		(at 205.7400 114.3000 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN4"
		(at 205.7400 119.3800 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN4"
		(at 205.7400 121.9200 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN4"
		(at 205.7400 124.4600 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB1"
		(at 210.8200 99.0600 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN1"
		(at 210.8200 119.3800 180)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB2"
		(at 210.8200 129.5400 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "VIN2"
		(at 251.4600 104.1400 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB3"
		(at 251.4600 111.7600 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN3"
		(at 251.4600 132.0800 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "FB4"
		(at 251.4600 134.6200 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN4"
		(at 251.4600 144.7800 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN3"
		(at 259.0800 102.8700 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VIN4"
		(at 262.8900 114.3000 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(no_connect
		(at 210.8200 96.5200)
		(uuid "<UUID>")
	)
	(no_connect
		(at 210.8200 104.1400)
		(uuid "<UUID>")
	)
	(no_connect
		(at 210.8200 106.6800)
		(uuid "<UUID>")
	)
	(no_connect
		(at 210.8200 111.7600)
		(uuid "<UUID>")
	)
	(no_connect
		(at 210.8200 114.3000)
		(uuid "<UUID>")
	)
	(no_connect
		(at 210.8200 116.8400)
		(uuid "<UUID>")
	)
	(no_connect
		(at 210.8200 121.9200)
		(uuid "<UUID>")
	)
	(no_connect
		(at 210.8200 127.0000)
		(uuid "<UUID>")
	)
	(no_connect
		(at 210.8200 134.6200)
		(uuid "<UUID>")
	)
	(no_connect
		(at 210.8200 137.1600)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 96.5200)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 99.0600)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 101.6000)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 109.2200)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 116.8400)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 119.3800)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 124.4600)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 127.0000)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 129.5400)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 139.7000)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 142.2400)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 149.8600)
		(uuid "<UUID>")
	)
	(no_connect
		(at 251.4600 152.4000)
		(uuid "<UUID>")
	)
	(sheet_instances
		(path "/" (page "1"))
	)
)
