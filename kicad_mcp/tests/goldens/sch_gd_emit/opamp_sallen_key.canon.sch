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
		(start 111.88 73.74) (end 184.03 121.412)
		(stroke (width 0.15) (type solid) (color 120 120 120 180))
		(fill (type none))
		(uuid "<UUID>")
	)
	(text_box "filter"
		(at 113.15 76.24 0)
		(size 69.61 5.0)
		(stroke (width 0) (type solid))
		(fill (type none))
		(effects (font (size 2 2) (bold yes)) (justify left))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "Device:C")
		(at 132.0800 107.9500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C1"
			(at 137.1120 107.9500 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "2.2nF"
			(at 127.0480 107.9500 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 132.0800 107.9500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Bootstrap (feedback) cap: MID (R1-R2 node) -> OUT. THE Sallen-Key signature -- drawn as a wire over the top to OUT, owned in handled_nets, never label-routed."
			(at 132.0800 107.9500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "filter"
			(at 132.0800 107.9500 0)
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
		(at 146.0500 104.1400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C2"
			(at 151.0820 104.1400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "1.0nF"
			(at 151.0820 99.0600 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 146.0500 104.1400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Shunt cap on the +IN node to GND (second filter cap). NOT a decoupler/RC-lowpass -- the +IN filter network. role=filter exempts it from the decoupler de-collision."
			(at 146.0500 104.1400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Role" "filter"
			(at 146.0500 104.1400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "filter"
			(at 146.0500 104.1400 0)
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
		(at 166.3700 116.8400 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Cvn"
			(at 166.3700 121.8720 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "100nF"
			(at 166.3700 126.9520 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 166.3700 116.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "V- supply bypass cap (pin 4). Dual-rail -> V- gets its own decap."
			(at 166.3700 116.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Role" "decoupling"
			(at 166.3700 116.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "filter"
			(at 166.3700 116.8400 0)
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
		(at 166.3700 85.0900 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Cvp"
			(at 166.3700 90.1220 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "100nF"
			(at 166.3700 80.0580 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 166.3700 85.0900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "V+ supply bypass cap (pin 8). Dual-rail -> V+ gets its own decap."
			(at 166.3700 85.0900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Role" "decoupling"
			(at 166.3700 85.0900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "filter"
			(at 166.3700 85.0900 0)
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
		(at 124.4600 100.3300 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R1"
			(at 124.4600 96.0140 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "16k"
			(at 124.4600 104.6460 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 124.4600 100.3300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "First series resistor: V_IN -> MID (the R1-R2 junction node)."
			(at 124.4600 100.3300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "filter"
			(at 124.4600 100.3300 0)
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
		(at 135.8900 100.3300 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R2"
			(at 135.8900 96.3140 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "16k"
			(at 135.8900 101.3940 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:R_0402"
			(at 135.8900 100.3300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Second series resistor: MID -> +IN (pin 3 of U1). Sets the filter pole with R1/C1/C2."
			(at 135.8900 100.3300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "filter"
			(at 135.8900 100.3300 0)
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
		(lib_id "Amplifier_Operational:LM358")
		(at 168.9100 102.8700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 176.9900 100.3300 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "LM358"
			(at 176.9900 105.4100 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:SOIC-8_3.9x5.08mm_P1.27mm"
			(at 168.9100 102.8700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Op-amp as a unity-gain Sallen-Key low-pass. Gate A (unit 1): 1=OUT, 2=-IN, 3=+IN. Supply (unit 3): 8=V+, 4=V-. OUT shorted to -IN; +IN driven by R2/C2; C1 bootstraps the R1-R2 node to OUT."
			(at 168.9100 102.8700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "filter"
			(at 168.9100 102.8700 0)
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
		(at 168.9100 102.8700 0)
		(unit 3)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 176.9900 100.3300 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Value" "LM358"
			(at 176.9900 105.4100 0)
			(effects (font (size 1.27 1.27)) (justify left) (hide yes))
		)
		(property "Footprint" "kicad_mcp:SOIC-8_3.9x5.08mm_P1.27mm"
			(at 168.9100 102.8700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Op-amp as a unity-gain Sallen-Key low-pass. Gate A (unit 1): 1=OUT, 2=-IN, 3=+IN. Supply (unit 3): 8=V+, 4=V-. OUT shorted to -IN; +IN driven by R2/C2; C1 bootstraps the R1-R2 node to OUT."
			(at 168.9100 102.8700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "filter"
			(at 168.9100 102.8700 0)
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
		(at 166.3700 95.2500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_0_V+"
			(at 166.3700 98.2500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "V+"
			(at 166.3700 91.6940 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_0_V+")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 166.3700 110.4900 180)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_1_V-"
			(at 166.3700 107.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "V-"
			(at 166.3700 114.0460 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_1_V-")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 118.1100 100.3300 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_2_V_IN"
			(at 121.1100 100.3300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "V_IN"
			(at 114.5540 100.3300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_2_V_IN")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 118.1100 100.3300) (xy 120.6500 100.3300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 146.0500 110.4900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_3_GND"
			(at 146.0500 107.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 146.0500 114.0460 0)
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
		(pts (xy 128.2700 100.3300) (xy 132.0800 100.3300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 151.1300 110.4900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_flag_GND"
			(at 151.1300 107.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 151.1300 106.9340 0)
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
	(wire
		(pts (xy 132.0800 100.3300) (xy 132.0800 104.1400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(junction
		(at 146.0500 110.4900)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 172.7200 116.8400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_4_GND"
			(at 169.7200 116.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 172.7200 120.3960 0)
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
		(pts (xy 132.0800 111.7600) (xy 132.0800 137.1600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 172.7200 85.0900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_5_GND"
			(at 169.7200 85.0900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 172.7200 88.6460 0)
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
		(pts (xy 132.0800 137.1600) (xy 161.2900 137.1600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 139.7000 100.3300) (xy 146.0500 100.3300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 146.0500 100.3300) (xy 161.2900 100.3300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 146.0500 107.9500) (xy 146.0500 110.4900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 146.0500 110.4900) (xy 151.1300 110.4900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 161.2900 105.4100) (xy 161.2900 137.1600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 161.2900 137.1600) (xy 176.5300 137.1600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 162.5600 85.0900) (xy 162.5600 95.2500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 162.5600 95.2500) (xy 166.3700 95.2500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 162.5600 110.4900) (xy 162.5600 116.8400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 162.5600 110.4900) (xy 163.8300 110.4900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 163.8300 110.4900) (xy 166.3700 110.4900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 85.0900) (xy 172.7200 85.0900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 116.8400) (xy 172.7200 116.8400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 176.5300 102.8700) (xy 176.5300 137.1600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(label "V_IN"
		(at 120.6500 100.3300 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "V+"
		(at 162.5600 85.0900 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "V-"
		(at 163.8300 110.4900 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(junction
		(at 161.2900 137.1600)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(sheet_instances
		(path "/" (page "1"))
	)
)
