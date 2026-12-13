(kicad_sch
	(version 20250114)
	(generator "kicad_mcp_sch_gd")
	(generator_version "0.1")
	(uuid "<UUID>")
	(paper "A4")
	(lib_symbols
	(symbol "Amplifier_Operational:LM358"
		(property "ki_locked" ""
			(at 0 0 0)
			(show_name no)
			(do_not_autoplace no)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Reference" "U"
			(at 0 5.08 0)
			(show_name no)
			(do_not_autoplace no)
			(effects
				(font
					(size 1.27 1.27)
				)
				(justify left)
			)
		)
		(property "Value" "LM358"
			(at 0 -5.08 0)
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
		(property "Datasheet" "http://www.ti.com/lit/ds/symlink/lm2904-n.pdf"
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
		(property "Description" "Low-Power, Dual Operational Amplifiers, DIP-8/SOIC-8/TO-99-8"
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
		(property "ki_keywords" "dual opamp"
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
		(property "ki_fp_filters" "SOIC*3.9x4.9mm*P1.27mm* DIP*W7.62mm* TO*99* OnSemi*Micro8* TSSOP*3x3mm*P0.65mm* TSSOP*4.4x3mm*P0.65mm* MSOP*3x3mm*P0.65mm* SSOP*3.9x4.9mm*P0.635mm* LFCSP*2x2mm*P0.5mm* *SIP* SOIC*5.3x6.2mm*P1.27mm*"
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
		(pin_names
			(offset 0.127)
		)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(in_pos_files yes)
		(duplicate_pin_numbers_are_jumpers no)
		(symbol "LM358_1_1"
			(polyline
				(pts
					(xy -5.08 5.08) (xy 5.08 0) (xy -5.08 -5.08) (xy -5.08 5.08)
				)
				(stroke
					(width 0.254)
					(type default)
				)
				(fill
					(type background)
				)
			)
			(pin output line
				(at 7.62 0 180)
				(length 2.54)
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
			(pin input line
				(at -7.62 -2.54 0)
				(length 2.54)
				(name "-"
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
			(pin input line
				(at -7.62 2.54 0)
				(length 2.54)
				(name "+"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "3"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
		)
		(symbol "LM358_2_1"
			(polyline
				(pts
					(xy -5.08 5.08) (xy 5.08 0) (xy -5.08 -5.08) (xy -5.08 5.08)
				)
				(stroke
					(width 0.254)
					(type default)
				)
				(fill
					(type background)
				)
			)
			(pin input line
				(at -7.62 2.54 0)
				(length 2.54)
				(name "+"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "5"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin input line
				(at -7.62 -2.54 0)
				(length 2.54)
				(name "-"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "6"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin output line
				(at 7.62 0 180)
				(length 2.54)
				(name ""
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "7"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
		)
		(symbol "LM358_3_1"
			(pin power_in line
				(at -2.54 -7.62 90)
				(length 3.81)
				(name "V-"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "4"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)
			(pin power_in line
				(at -2.54 7.62 270)
				(length 3.81)
				(name "V+"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "8"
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
		(start 124.41 72.47) (end 171.33 133.78)
		(stroke (width 0.15) (type solid) (color 120 120 120 180))
		(fill (type none))
		(uuid "<UUID>")
	)
	(text_box "summer"
		(at 125.68 74.97 0)
		(size 44.38 5.0)
		(stroke (width 0) (type solid))
		(fill (type none))
		(effects (font (size 2 2) (bold yes)) (justify left))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "Device:C")
		(at 153.6700 115.5700 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Cvn"
			(at 153.6700 120.6020 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "100nF"
			(at 153.6700 125.6820 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 153.6700 115.5700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "V- supply bypass cap (pin 4). DUAL-RAIL: V- is its own negative rail, so it gets a decap + PWR_FLAG."
			(at 153.6700 115.5700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Role" "decoupling"
			(at 153.6700 115.5700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "summer"
			(at 153.6700 115.5700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "Cvn")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:C")
		(at 153.6700 83.8200 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Cvp"
			(at 153.6700 88.8520 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "100nF"
			(at 153.6700 78.7880 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 153.6700 83.8200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "V+ supply bypass cap (pin 8)."
			(at 153.6700 83.8200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Role" "decoupling"
			(at 153.6700 83.8200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "summer"
			(at 153.6700 83.8200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "Cvp")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 156.2100 129.5400 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Rf"
			(at 156.2100 133.5560 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "10k"
			(at 156.2100 138.6360 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 156.2100 129.5400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Feedback resistor: OUT (pin 1) -> -IN (pin 2). Sets the summing gain. THE TEST: drawn as a wire on a run below the body, owned in handled_nets, never label-routed."
			(at 156.2100 129.5400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "summer"
			(at 156.2100 129.5400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "Rf")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 137.1600 104.1400 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Rin1"
			(at 137.1600 99.8240 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "10k"
			(at 137.1600 108.4560 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 137.1600 104.1400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Input resistor 1: V1 -> -IN (pin 2 of U1). Top row of the fan-in column."
			(at 137.1600 104.1400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "summer"
			(at 137.1600 104.1400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "Rin1")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 137.1600 116.8400 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Rin2"
			(at 142.7000 116.8400 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "10k"
			(at 137.1600 120.8560 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 137.1600 116.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Input resistor 2: V2 -> -IN (pin 2 of U1). Middle row of the fan-in column."
			(at 137.1600 116.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "summer"
			(at 137.1600 116.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "Rin2")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 137.1600 129.5400 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Rin3"
			(at 137.1600 133.5560 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "10k"
			(at 137.1600 125.5240 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 137.1600 129.5400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Input resistor 3: V3 -> -IN (pin 2 of U1). Bottom row of the fan-in column."
			(at 137.1600 129.5400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "summer"
			(at 137.1600 129.5400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "Rin3")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Amplifier_Operational:LM358")
		(at 156.2100 101.6000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 164.2900 99.0600 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "LM358"
			(at 164.2900 104.1400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:SOIC-8_3.9x5.08mm_P1.27mm"
			(at 156.2100 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Op-amp wired as an inverting summing amplifier. Gate A (unit 1): pin 1=OUT, 2=-IN, 3=+IN. Supply (unit 3): pin 8=V+, 4=V-. -IN is the virtual ground summing node; +IN is grounded; OUT exits right."
			(at 156.2100 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "summer"
			(at 156.2100 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(pin "3" (uuid "<UUID>"))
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
		(lib_id "Amplifier_Operational:LM358")
		(at 156.2100 101.6000 0)
		(unit 3)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 164.2900 99.0600 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Value" "LM358"
			(at 164.2900 104.1400 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Footprint" "kicad_mcp:SOIC-8_3.9x5.08mm_P1.27mm"
			(at 156.2100 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Op-amp wired as an inverting summing amplifier. Gate A (unit 1): pin 1=OUT, 2=-IN, 3=+IN. Supply (unit 3): pin 8=V+, 4=V-. -IN is the virtual ground summing node; +IN is grounded; OUT exits right."
			(at 156.2100 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "summer"
			(at 156.2100 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "4" (uuid "<UUID>"))
		(pin "8" (uuid "<UUID>"))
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
		(lib_id "power:PWR_FLAG")
		(at 133.3500 104.1400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_0_V1"
			(at 136.3500 104.1400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "V1"
			(at 133.3500 100.5840 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_0_V1")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 133.3500 116.8400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_1_V2"
			(at 136.3500 116.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "V2"
			(at 133.3500 113.2840 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_1_V2")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 133.3500 129.5400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_2_V3"
			(at 136.3500 129.5400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "V3"
			(at 133.3500 125.9840 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_2_V3")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 153.6700 93.9800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_3_V+"
			(at 153.6700 96.9800 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "V+"
			(at 153.6700 90.4240 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_3_V+")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 153.6700 109.2200 180)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_4_V-"
			(at 153.6700 106.2200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "V-"
			(at 153.6700 112.7760 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_4_V-")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "power:GND")
		(at 160.0200 83.8200 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_5_GND"
			(at 157.0200 83.8200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 160.0200 87.3760 0)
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
		(pts (xy 130.8100 104.1400) (xy 133.3500 104.1400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 160.0200 83.8200 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_flag_GND"
			(at 157.0200 83.8200 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 160.0200 80.2640 0)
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
		(at 146.0500 99.0600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_6_GND"
			(at 149.0500 99.0600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 146.0500 102.6160 0)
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
		(pts (xy 130.8100 116.8400) (xy 133.3500 116.8400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 160.0200 115.5700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_7_GND"
			(at 157.0200 115.5700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 160.0200 119.1260 0)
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
		(pts (xy 130.8100 129.5400) (xy 133.3500 129.5400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 140.9700 104.1400) (xy 140.9700 116.8400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 140.9700 104.1400) (xy 140.9700 129.5400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 140.9700 104.1400) (xy 148.5900 104.1400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 140.9700 129.5400) (xy 152.4000 129.5400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 146.0500 99.0600) (xy 148.5900 99.0600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 149.8600 83.8200) (xy 149.8600 93.9800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 149.8600 93.9800) (xy 153.6700 93.9800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 149.8600 109.2200) (xy 149.8600 115.5700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 149.8600 109.2200) (xy 153.6700 109.2200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 157.4800 83.8200) (xy 160.0200 83.8200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 157.4800 115.5700) (xy 160.0200 115.5700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 160.0200 129.5400) (xy 163.8300 129.5400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 163.8300 101.6000) (xy 163.8300 129.5400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(label "V1"
		(at 130.8100 104.1400 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "V2"
		(at 130.8100 116.8400 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "V3"
		(at 130.8100 129.5400 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "V+"
		(at 149.8600 83.8200 0)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "V-"
		(at 149.8600 115.5700 0)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "OUT"
		(at 163.8300 129.5400 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(junction
		(at 140.9700 104.1400)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(junction
		(at 140.9700 116.8400)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(sheet_instances
		(path "/" (page "1"))
	)
)
