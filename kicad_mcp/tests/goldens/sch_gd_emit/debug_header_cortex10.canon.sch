(kicad_sch
	(version 20250114)
	(generator "kicad_mcp_sch_gd")
	(generator_version "0.1")
	(uuid "<UUID>")
	(paper "A4")
	(lib_symbols
	(symbol "DBG10_SYM:CONN_2X5_CORTEX"
		(pin_names
			(offset 1.016)
		)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(property "Reference" "U"
			(at 0 12.7 0)
			(effects (font (size 1.27 1.27)))
		)
		(property "Value" "CONN_2X5_CORTEX"
			(at 0 -12.7 0)
			(effects (font (size 1.27 1.27)))
		)
		(property "Footprint" ""
			(at 0 0 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Datasheet" ""
			(at 0 0 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(symbol "CONN_2X5_CORTEX_0_1"
			(rectangle
				(start -7.62 10.16)
				(end 7.62 -10.16)
				(stroke (width 0.254) (type default))
				(fill (type background))
			)
		)
		(symbol "CONN_2X5_CORTEX_1_1"
			(pin passive line
				(at -10.16 5.08 0)
				(length 2.54)
				(name "P1"
					(effects (font (size 1.27 1.27)))
				)
				(number "1"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at -10.16 2.54 0)
				(length 2.54)
				(name "P3"
					(effects (font (size 1.27 1.27)))
				)
				(number "3"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at -10.16 0 0)
				(length 2.54)
				(name "P5"
					(effects (font (size 1.27 1.27)))
				)
				(number "5"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at -10.16 -2.54 0)
				(length 2.54)
				(name "P9"
					(effects (font (size 1.27 1.27)))
				)
				(number "9"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at 10.16 5.08 180)
				(length 2.54)
				(name "P2"
					(effects (font (size 1.27 1.27)))
				)
				(number "2"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at 10.16 2.54 180)
				(length 2.54)
				(name "P4"
					(effects (font (size 1.27 1.27)))
				)
				(number "4"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at 10.16 0 180)
				(length 2.54)
				(name "P6"
					(effects (font (size 1.27 1.27)))
				)
				(number "6"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at 10.16 -2.54 180)
				(length 2.54)
				(name "P8"
					(effects (font (size 1.27 1.27)))
				)
				(number "8"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at 10.16 -5.08 180)
				(length 2.54)
				(name "P10"
					(effects (font (size 1.27 1.27)))
				)
				(number "10"
					(effects (font (size 1.27 1.27)))
				)
			)
		)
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
	(symbol "MCUC_SYM:MCUC"
		(pin_names
			(offset 1.016)
		)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(property "Reference" "U"
			(at 0 12.7 0)
			(effects (font (size 1.27 1.27)))
		)
		(property "Value" "MCUC"
			(at 0 -12.7 0)
			(effects (font (size 1.27 1.27)))
		)
		(property "Footprint" ""
			(at 0 0 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Datasheet" ""
			(at 0 0 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(symbol "MCUC_0_1"
			(rectangle
				(start -7.62 10.16)
				(end 7.62 -10.16)
				(stroke (width 0.254) (type default))
				(fill (type background))
			)
		)
		(symbol "MCUC_1_1"
			(pin passive line
				(at -10.16 5.08 0)
				(length 2.54)
				(name "PA0"
					(effects (font (size 1.27 1.27)))
				)
				(number "1"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at -10.16 2.54 0)
				(length 2.54)
				(name "PA1"
					(effects (font (size 1.27 1.27)))
				)
				(number "2"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at 10.16 5.08 180)
				(length 2.54)
				(name "SWDIO"
					(effects (font (size 1.27 1.27)))
				)
				(number "3"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at 10.16 2.54 180)
				(length 2.54)
				(name "SWCLK"
					(effects (font (size 1.27 1.27)))
				)
				(number "4"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at 10.16 0 180)
				(length 2.54)
				(name "SWO"
					(effects (font (size 1.27 1.27)))
				)
				(number "5"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at 10.16 -2.54 180)
				(length 2.54)
				(name "NRST"
					(effects (font (size 1.27 1.27)))
				)
				(number "6"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin power_in line
				(at 0 12.7 270)
				(length 2.54)
				(name "VDD"
					(effects (font (size 1.27 1.27)))
				)
				(number "98"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin power_in line
				(at 0 -12.7 90)
				(length 2.54)
				(name "GND"
					(effects (font (size 1.27 1.27)))
				)
				(number "99"
					(effects (font (size 1.27 1.27)))
				)
			)
		)
	)
	(symbol "power:+3V3"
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
			(at 0 -3.81 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Value" "+3V3"
			(at 0 3.556 0)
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
		(property "Description" "Power symbol creates a global label with name \"+3V3\""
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
		(symbol "+3V3_0_1"
			(polyline
				(pts
					(xy -0.762 1.27) (xy 0 2.54)
				)
				(stroke
					(width 0)
					(type default)
				)
				(fill
					(type none)
				)
			)
			(polyline
				(pts
					(xy 0 2.54) (xy 0.762 1.27)
				)
				(stroke
					(width 0)
					(type default)
				)
				(fill
					(type none)
				)
			)
			(polyline
				(pts
					(xy 0 0) (xy 0 2.54)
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
		(symbol "+3V3_1_1"
			(pin power_in line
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
		(start 108.07 73.86) (end 189.5475 135.52)
		(stroke (width 0.15) (type solid) (color 120 120 120 180))
		(fill (type none))
		(uuid "<UUID>")
	)
	(text_box "debug"
		(at 109.34 76.36 0)
		(size 78.9375 5.0)
		(stroke (width 0) (type solid))
		(fill (type none))
		(effects (font (size 2 2) (bold yes)) (justify left))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "DBG10_SYM:CONN_2X5_CORTEX")
		(at 171.4500 114.3000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "J1"
			(at 171.4500 127.4600 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "CONN_2X5_CORTEX"
			(at 171.4500 132.5400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical"
			(at 171.4500 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "2x5 1.27mm debug header, physical pad order."
			(at 171.4500 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "debug"
			(at 171.4500 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "3" (uuid "<UUID>"))
		(pin "5" (uuid "<UUID>"))
		(pin "9" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(pin "4" (uuid "<UUID>"))
		(pin "6" (uuid "<UUID>"))
		(pin "8" (uuid "<UUID>"))
		(pin "10" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "J1")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 153.6700 91.4400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R1"
			(at 157.6860 91.4400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "10k"
			(at 149.6540 91.4400 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "Resistor_SMD:R_0402_1005Metric"
			(at 153.6700 91.4400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "SWDIO pull-up (keeps the line defined when unplugged)."
			(at 153.6700 91.4400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "debug"
			(at 153.6700 91.4400 0)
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
		(lib_id "MCUC_SYM:MCUC")
		(at 125.7300 110.4900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 125.7300 123.6500 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "MCUC"
			(at 115.1100 110.4900 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "Package_QFP:LQFP-48_7x7mm_P0.5mm"
			(at 125.7300 110.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "MCU; SWDIO/SWCLK/SWO carry #385 role debug by name."
			(at 125.7300 110.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "debug"
			(at 125.7300 110.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(pin "3" (uuid "<UUID>"))
		(pin "4" (uuid "<UUID>"))
		(pin "5" (uuid "<UUID>"))
		(pin "6" (uuid "<UUID>"))
		(pin "98" (uuid "<UUID>"))
		(pin "99" (uuid "<UUID>"))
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
		(lib_id "power:+3V3")
		(at 151.1300 100.3300 180)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_0_+3V3"
			(at 151.1300 97.3300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "+3V3"
			(at 151.1300 103.8860 0)
			(effects (font (size 1.27 1.27)))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_0_+3V3")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 125.7300 95.2500) (xy 125.7300 97.7900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 125.7300 123.1900) (xy 125.7300 125.7300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 135.8900 87.6300) (xy 135.8900 105.4100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(junction
		(at 151.1300 100.3300)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 151.1300 97.7900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_flag_+3V3"
			(at 151.1300 94.7900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "+3V3"
			(at 151.1300 94.2340 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_flag_+3V3")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "power:+3V3")
		(at 125.7300 95.2500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_1_+3V3"
			(at 125.7300 98.2500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "+3V3"
			(at 125.7300 91.6940 0)
			(effects (font (size 1.27 1.27)))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_1_+3V3")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 135.8900 87.6300) (xy 153.6700 87.6300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 158.7500 111.7600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_2_GND"
			(at 161.7500 111.7600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 158.7500 115.3160 0)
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
		(pts (xy 135.8900 113.0300) (xy 135.8900 128.2700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 135.8900 128.2700) (xy 181.6100 128.2700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(junction
		(at 158.7500 111.7600)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 158.7500 109.2200 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_flag_GND"
			(at 161.7500 109.2200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 158.7500 105.6640 0)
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
		(at 125.7300 125.7300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_3_GND"
			(at 125.7300 122.7300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 125.7300 129.2860 0)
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
		(pts (xy 151.1300 97.7900) (xy 151.1300 100.3300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 151.1300 100.3300) (xy 153.6700 100.3300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 153.6700 87.6300) (xy 181.6100 87.6300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 153.6700 95.2500) (xy 153.6700 100.3300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 153.6700 95.2500) (xy 161.2900 95.2500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 158.7500 109.2200) (xy 158.7500 111.7600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 158.7500 111.7600) (xy 161.2900 111.7600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 161.2900 95.2500) (xy 161.2900 109.2200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 161.2900 111.7600) (xy 161.2900 114.3000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 181.6100 87.6300) (xy 181.6100 109.2200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 181.6100 119.3800) (xy 181.6100 128.2700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(label "SWCLK"
		(at 135.8900 107.9500 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "SWO"
		(at 135.8900 110.4900 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "SWCLK"
		(at 181.6100 111.7600 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "SWO"
		(at 181.6100 114.3000 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(no_connect
		(at 161.2900 116.8400)
		(uuid "<UUID>")
	)
	(no_connect
		(at 181.6100 116.8400)
		(uuid "<UUID>")
	)
	(no_connect
		(at 115.5700 105.4100)
		(uuid "<UUID>")
	)
	(no_connect
		(at 115.5700 107.9500)
		(uuid "<UUID>")
	)
	(sheet_instances
		(path "/" (page "1"))
	)
)
