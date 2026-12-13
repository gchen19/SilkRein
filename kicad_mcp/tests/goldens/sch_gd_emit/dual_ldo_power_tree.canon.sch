(kicad_sch
	(version 20250114)
	(generator "kicad_mcp_sch_gd")
	(generator_version "0.1")
	(uuid "<UUID>")
	(paper "A4")
	(lib_symbols
	(symbol "Connector_Generic:Conn_01x03"
		(pin_numbers
			(hide yes)
		)
		(pin_names
			(offset 1.016)
			(hide yes)
		)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(in_pos_files yes)
		(duplicate_pin_numbers_are_jumpers no)
		(property "Reference" "J"
			(at 0 5.08 0)
			(show_name no)
			(do_not_autoplace no)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)
		(property "Value" "Conn_01x03"
			(at 0 -5.08 0)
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
		(property "Description" "Generic connector, single row, 01x03, script generated (kicad-library-utils/schlib/autogen/connector/)"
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
		(property "ki_keywords" "connector"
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
		(property "ki_fp_filters" "Connector*:*_1x??_*"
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
		(symbol "Conn_01x03_1_1"
			(rectangle
				(start -1.27 3.81)
				(end 1.27 -3.81)
				(stroke
					(width 0.254)
					(type default)
				)
				(fill
					(type background)
				)
			)
			(rectangle
				(start -1.27 2.667)
				(end 0 2.413)
				(stroke
					(width 0.1524)
					(type default)
				)
				(fill
					(type none)
				)
			)
			(rectangle
				(start -1.27 0.127)
				(end 0 -0.127)
				(stroke
					(width 0.1524)
					(type default)
				)
				(fill
					(type none)
				)
			)
			(rectangle
				(start -1.27 -2.413)
				(end 0 -2.667)
				(stroke
					(width 0.1524)
					(type default)
				)
				(fill
					(type none)
				)
			)
			(pin passive line
				(at -5.08 2.54 0)
				(length 3.81)
				(name "Pin_1"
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
				(at -5.08 0 0)
				(length 3.81)
				(name "Pin_2"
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
			(pin passive line
				(at -5.08 -2.54 0)
				(length 3.81)
				(name "Pin_3"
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
		(start 160.86 81.988) (end 193.119 135.52)
		(stroke (width 0.15) (type solid) (color 120 120 120 180))
		(fill (type none))
		(uuid "<UUID>")
	)
	(text_box "vdd_1v8"
		(at 162.13 84.488 0)
		(size 29.719 5.0)
		(stroke (width 0) (type solid))
		(fill (type none))
		(effects (font (size 2 2) (bold yes)) (justify left))
		(uuid "<UUID>")
	)
	(rectangle
		(start 100.838 75.638) (end 132.159 126.63)
		(stroke (width 0.15) (type solid) (color 120 120 120 180))
		(fill (type none))
		(uuid "<UUID>")
	)
	(text_box "vdd_3v3"
		(at 102.108 78.138 0)
		(size 28.781 5.0)
		(stroke (width 0) (type solid))
		(fill (type none))
		(effects (font (size 2 2) (bold yes)) (justify left))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "Device:C")
		(at 105.4100 105.4100 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C1"
			(at 103.3780 109.1720 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "10uF"
			(at 100.3780 105.4100 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0603"
			(at 105.4100 105.4100 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "5V input bulk cap."
			(at 105.4100 105.4100 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_3v3"
			(at 105.4100 105.4100 0)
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
		(at 110.4900 110.4900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C2"
			(at 115.5220 110.4900 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "1uF"
			(at 115.5220 115.5700 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 110.4900 110.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "5V input bypass."
			(at 110.4900 110.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_3v3"
			(at 110.4900 110.4900 0)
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
		(at 114.3000 91.4400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C3"
			(at 119.3320 91.4400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "1uF"
			(at 109.2680 91.4400 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 114.3000 91.4400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "3.3V output bypass."
			(at 114.3000 91.4400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_3v3"
			(at 114.3000 91.4400 0)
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
		(at 171.4500 119.3800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C4"
			(at 176.4820 119.3800 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "1uF"
			(at 176.4820 124.4600 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 171.4500 119.3800 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "3.3V input bypass for U2 (parallel with C3 on the same rail)."
			(at 171.4500 119.3800 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_1v8"
			(at 171.4500 119.3800 0)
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
		(at 167.6400 100.3300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C5"
			(at 165.6080 96.5680 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "1uF"
			(at 162.6080 100.3300 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 167.6400 100.3300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "1.8V output bypass."
			(at 167.6400 100.3300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_1v8"
			(at 167.6400 100.3300 0)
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
		(at 175.2600 97.7900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C6"
			(at 180.2920 97.7900 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "100nF"
			(at 175.2600 101.5520 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 175.2600 97.7900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "1.8V high-frequency bypass."
			(at 175.2600 97.7900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_1v8"
			(at 175.2600 97.7900 0)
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
		(lib_id "Connector_Generic:Conn_01x03")
		(at 123.1900 99.0600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 127.4600 96.5200 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "MCP1700-3.3"
			(at 127.4600 101.6000 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "SOT-23-3"
			(at 123.1900 99.0600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "MCP_NetDriver:VDD_3V3" "U1/1"
			(at 123.1900 99.0600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "5V → 3.3V LDO. Pin 1=VOUT, 2=GND, 3=VIN."
			(at 123.1900 99.0600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_3v3"
			(at 123.1900 99.0600 0)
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
		(lib_id "Connector_Generic:Conn_01x03")
		(at 184.1500 102.8700 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U2"
			(at 188.4200 100.3300 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "MCP1700-1.8"
			(at 188.4200 105.4100 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "SOT-23-3"
			(at 184.1500 102.8700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "3.3V → 1.8V LDO. Same pinout as U1."
			(at 184.1500 102.8700 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_1v8"
			(at 184.1500 102.8700 0)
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
		(lib_id "power:GND")
		(at 118.1100 99.0600 270)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_0_GND"
			(at 121.1100 99.0600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 114.5540 99.0600 0)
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
		(at 109.2200 97.7900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_flag_GND"
			(at 112.2200 97.7900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 109.2200 94.2340 0)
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
	(junction
		(at 109.2200 97.7900)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 105.4100 111.7600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_1_GND"
			(at 105.4100 108.7600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 105.4100 115.3160 0)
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
	(wire
		(pts (xy 105.4100 101.6000) (xy 110.4900 101.6000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 110.4900 116.8400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_2_GND"
			(at 110.4900 113.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 110.4900 120.3960 0)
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
		(pts (xy 105.4100 109.2200) (xy 105.4100 111.7600))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 109.2200 97.7900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_3_GND"
			(at 109.2200 94.7900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 109.2200 101.3460 0)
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
		(pts (xy 109.2200 97.7900) (xy 114.3000 97.7900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 110.4900 101.6000) (xy 110.4900 106.6800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 176.5300 105.4100 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_4_GND"
			(at 179.5300 105.4100 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 176.5300 108.9660 0)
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
		(pts (xy 110.4900 101.6000) (xy 118.1100 101.6000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 110.4900 114.3000) (xy 110.4900 116.8400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 171.4500 125.7300 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_5_GND"
			(at 171.4500 122.7300 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 171.4500 129.2860 0)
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
		(pts (xy 114.3000 95.2500) (xy 114.3000 97.7900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 165.1000 106.6800 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_6_GND"
			(at 165.1000 103.6800 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 165.1000 110.2360 0)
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
		(pts (xy 165.1000 106.6800) (xy 167.6400 106.6800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 167.6400 96.5200) (xy 171.4500 96.5200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 170.1800 104.1400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_7_GND"
			(at 170.1800 101.1400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 170.1800 107.6960 0)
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
		(pts (xy 167.6400 104.1400) (xy 167.6400 106.6800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 104.1400) (xy 175.2600 104.1400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 171.4500 93.9800) (xy 171.4500 96.5200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 171.4500 93.9800) (xy 175.2600 93.9800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 171.4500 96.5200) (xy 179.0700 96.5200))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 171.4500 123.1900) (xy 171.4500 125.7300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 175.2600 101.6000) (xy 175.2600 104.1400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 176.5300 102.8700) (xy 176.5300 105.4100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 176.5300 102.8700) (xy 179.0700 102.8700))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 179.0700 96.5200) (xy 179.0700 100.3300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(label "VDD_3V3"
		(at 114.3000 87.6300 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VDD_3V3"
		(at 118.1100 96.5200 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VDD_3V3"
		(at 171.4500 115.5700 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VDD_3V3"
		(at 179.0700 105.4100 180)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(junction
		(at 110.4900 101.6000)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(junction
		(at 171.4500 96.5200)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(sheet_instances
		(path "/" (page "1"))
	)
)
