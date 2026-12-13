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
	(symbol "MCU8_SYM:MCU8"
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
		(property "Value" "MCU8"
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
		(symbol "MCU8_0_1"
			(rectangle
				(start -7.62 10.16)
				(end 7.62 -10.16)
				(stroke (width 0.254) (type default))
				(fill (type background))
			)
		)
		(symbol "MCU8_1_1"
			(pin input line
				(at -10.16 5.08 0)
				(length 2.54)
				(name "NRST"
					(effects (font (size 1.27 1.27)))
				)
				(number "1"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at -10.16 2.54 0)
				(length 2.54)
				(name "BOOT0"
					(effects (font (size 1.27 1.27)))
				)
				(number "2"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at -10.16 -2.54 0)
				(length 2.54)
				(name "XTAL1"
					(effects (font (size 1.27 1.27)))
				)
				(number "3"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at -10.16 -5.08 0)
				(length 2.54)
				(name "XTAL2"
					(effects (font (size 1.27 1.27)))
				)
				(number "4"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at 10.16 5.08 180)
				(length 2.54)
				(name "PA0"
					(effects (font (size 1.27 1.27)))
				)
				(number "5"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin passive line
				(at 10.16 2.54 180)
				(length 2.54)
				(name "PA1"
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
				(number "7"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin power_in line
				(at 0 -12.7 90)
				(length 2.54)
				(name "GND"
					(effects (font (size 1.27 1.27)))
				)
				(number "8"
					(effects (font (size 1.27 1.27)))
				)
			)
		)
	)
	(symbol "SUP3_SYM:RSTSUP"
		(pin_names
			(offset 1.016)
		)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(property "Reference" "U"
			(at 0 7.62 0)
			(effects (font (size 1.27 1.27)))
		)
		(property "Value" "RSTSUP"
			(at 0 -7.62 0)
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
		(symbol "RSTSUP_0_1"
			(rectangle
				(start -5.08 5.08)
				(end 5.08 -5.08)
				(stroke (width 0.254) (type default))
				(fill (type background))
			)
		)
		(symbol "RSTSUP_1_1"
			(pin power_in line
				(at 0 -7.62 90)
				(length 2.54)
				(name "GND"
					(effects (font (size 1.27 1.27)))
				)
				(number "1"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin open_collector line
				(at 7.62 0 180)
				(length 2.54)
				(name "~{RESET}"
					(effects (font (size 1.27 1.27)))
				)
				(number "2"
					(effects (font (size 1.27 1.27)))
				)
			)
			(pin power_in line
				(at 0 7.62 270)
				(length 2.54)
				(name "VCC"
					(effects (font (size 1.27 1.27)))
				)
				(number "3"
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
		(start 104.93 71.828) (end 191.65 138.06)
		(stroke (width 0.15) (type solid) (color 120 120 120 180))
		(fill (type none))
		(uuid "<UUID>")
	)
	(text_box "mcu_reset"
		(at 106.2 74.328 0)
		(size 84.18 5.0)
		(stroke (width 0) (type solid))
		(fill (type none))
		(effects (font (size 2 2) (bold yes)) (justify left))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "Device:C")
		(at 146.0500 87.6300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C1"
			(at 151.0820 87.6300 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "100nF"
			(at 151.0820 92.7100 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "Capacitor_SMD:C_0402_1005Metric"
			(at 146.0500 87.6300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Reset shunt cap NRST -> GND (ST AN4488)."
			(at 146.0500 87.6300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Role" "filter"
			(at 146.0500 87.6300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "mcu_reset"
			(at 146.0500 87.6300 0)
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
		(lib_id "Device:R")
		(at 121.9200 95.2500 90)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "R1"
			(at 121.9200 90.9340 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "10k"
			(at 121.9200 99.5660 90)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "Resistor_SMD:R_0402_1005Metric"
			(at 121.9200 95.2500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Reset pull-up +3V3 -> NRST (AVR042 >=10k)."
			(at 121.9200 95.2500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Role" "filter"
			(at 121.9200 95.2500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "mcu_reset"
			(at 121.9200 95.2500 0)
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
		(lib_id "MCU8_SYM:MCU8")
		(at 173.9900 113.0300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 184.6100 110.4900 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "MCU8"
			(at 184.6100 115.5700 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
			(at 173.9900 113.0300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "MCU with named pins (NRST/BOOT0/XTAL1/XTAL2/PA0/PA1/VDD/GND). Pin 1 NRST carries #385 pin-role 'reset' — the mcu_reset anchor."
			(at 173.9900 113.0300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "mcu_reset"
			(at 173.9900 113.0300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(pin "3" (uuid "<UUID>"))
		(pin "4" (uuid "<UUID>"))
		(pin "5" (uuid "<UUID>"))
		(pin "6" (uuid "<UUID>"))
		(pin "7" (uuid "<UUID>"))
		(pin "8" (uuid "<UUID>"))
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
		(lib_id "SUP3_SYM:RSTSUP")
		(at 139.7000 113.0300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U2"
			(at 147.7800 110.4900 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "RSTSUP"
			(at 147.7800 115.5700 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "Package_TO_SOT_SMD:SOT-23"
			(at 139.7000 113.0300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "Reset supervisor; pin 2 ~{RESET} open-drain onto NRST."
			(at 139.7000 113.0300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "mcu_reset"
			(at 139.7000 113.0300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(pin "3" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "U2")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "power:+3V3")
		(at 173.9900 97.7900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_0_+3V3"
			(at 173.9900 100.7900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "+3V3"
			(at 173.9900 94.2340 0)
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
		(pts (xy 115.5700 95.2500) (xy 118.1100 95.2500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 168.9100 97.7900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_flag_+3V3"
			(at 168.9100 100.7900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "+3V3"
			(at 168.9100 94.2340 0)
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
	(wire
		(pts (xy 125.7300 95.2500) (xy 128.2700 95.2500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(junction
		(at 171.4500 128.2700)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:+3V3")
		(at 139.7000 102.8700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_1_+3V3"
			(at 139.7000 105.8700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "+3V3"
			(at 139.7000 99.3140 0)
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
		(pts (xy 139.7000 102.8700) (xy 139.7000 105.4100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:+3V3")
		(at 115.5700 95.2500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_2_+3V3"
			(at 118.5700 95.2500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "+3V3"
			(at 115.5700 91.6940 0)
			(effects (font (size 1.27 1.27)))
		)
		(pin "1" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "#PWR_2_+3V3")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 139.7000 120.6500) (xy 139.7000 123.1900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 171.4500 128.2700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_3_GND"
			(at 171.4500 125.2700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 171.4500 131.8260 0)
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
		(pts (xy 146.0500 81.2800) (xy 146.0500 83.8200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 146.0500 91.4400) (xy 146.0500 93.9800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 166.3700 128.2700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_flag_GND"
			(at 166.3700 125.2700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 166.3700 124.7140 0)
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
		(pts (xy 166.3700 128.2700) (xy 171.4500 128.2700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(junction
		(at 173.9900 97.7900)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 139.7000 123.1900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_4_GND"
			(at 139.7000 120.1900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 139.7000 126.7460 0)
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
		(pts (xy 168.9100 97.7900) (xy 173.9900 97.7900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 146.0500 93.9800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_5_GND"
			(at 146.0500 90.9800 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 146.0500 97.5360 0)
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
		(pts (xy 171.4500 128.2700) (xy 173.9900 128.2700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 173.9900 97.7900) (xy 173.9900 100.3300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 173.9900 125.7300) (xy 173.9900 128.2700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(label "NRST"
		(at 128.2700 95.2500 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "NRST"
		(at 146.0500 81.2800 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "NRST"
		(at 147.3200 113.0300 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "NRST"
		(at 163.8300 107.9500 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(no_connect
		(at 163.8300 110.4900)
		(uuid "<UUID>")
	)
	(no_connect
		(at 163.8300 115.5700)
		(uuid "<UUID>")
	)
	(no_connect
		(at 163.8300 118.1100)
		(uuid "<UUID>")
	)
	(no_connect
		(at 184.1500 107.9500)
		(uuid "<UUID>")
	)
	(no_connect
		(at 184.1500 110.4900)
		(uuid "<UUID>")
	)
	(sheet_instances
		(path "/" (page "1"))
	)
)
