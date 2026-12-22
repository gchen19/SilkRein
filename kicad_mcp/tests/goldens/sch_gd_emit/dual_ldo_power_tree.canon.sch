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
		(start 144.78 82.6935) (end 186.769 117.74)
		(stroke (width 0.15) (type solid) (color 120 120 120 180))
		(fill (type none))
		(uuid "<UUID>")
	)
	(text_box "vdd_1v8"
		(at 146.05 85.1935 0)
		(size 39.449 5.0)
		(stroke (width 0) (type solid))
		(fill (type none))
		(effects (font (size 2 2) (bold yes)) (justify left))
		(uuid "<UUID>")
	)
	(rectangle
		(start 107.188 89.0435) (end 143.589 126.63)
		(stroke (width 0.15) (type solid) (color 120 120 120 180))
		(fill (type none))
		(uuid "<UUID>")
	)
	(text_box "vdd_3v3"
		(at 108.458 91.5435 0)
		(size 33.861 5.0)
		(stroke (width 0) (type solid))
		(fill (type none))
		(effects (font (size 2 2) (bold yes)) (justify left))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "Device:C")
		(at 111.7600 110.4900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C1"
			(at 111.7600 114.2520 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "10uF"
			(at 106.7280 110.4900 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0603"
			(at 111.7600 110.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "5V input bulk cap."
			(at 111.7600 110.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_3v3"
			(at 111.7600 110.4900 0)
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
		(at 116.8400 110.4900 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C2"
			(at 121.8720 110.4900 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "1uF"
			(at 116.8400 114.2520 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 116.8400 110.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "5V input bypass."
			(at 116.8400 110.4900 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_3v3"
			(at 116.8400 110.4900 0)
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
		(at 124.4600 107.9500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C3"
			(at 124.4600 111.7120 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "1uF"
			(at 129.4920 107.9500 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 124.4600 107.9500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "3.3V output bypass."
			(at 124.4600 107.9500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_3v3"
			(at 124.4600 107.9500 0)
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
		(at 149.8600 101.6000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C4"
			(at 147.8280 105.3620 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Value" "1uF"
			(at 149.8600 105.3620 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 149.8600 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "3.3V input bypass for U2 (parallel with C3 on the same rail)."
			(at 149.8600 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_1v8"
			(at 149.8600 101.6000 0)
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
		(at 167.6400 99.0600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C5"
			(at 167.6400 102.8220 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "1uF"
			(at 172.6720 99.0600 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 167.6400 99.0600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "1.8V output bypass."
			(at 167.6400 99.0600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_1v8"
			(at 167.6400 99.0600 0)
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
		(at 161.2900 99.0600 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "C6"
			(at 161.2900 102.8220 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "100nF"
			(at 156.2580 99.0600 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "kicad_mcp:C_0402"
			(at 161.2900 99.0600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "1.8V high-frequency bypass."
			(at 161.2900 99.0600 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_1v8"
			(at 161.2900 99.0600 0)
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
		(at 134.6200 104.1400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U1"
			(at 138.8900 104.1400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "MCP1700-3.3"
			(at 134.6200 110.9500 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "SOT-23-3"
			(at 134.6200 104.1400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "MCP_NetDriver:VDD_3V3" "U1/2"
			(at 134.6200 104.1400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "5V → 3.3V LDO. Pin 1=GND, 2=VOUT, 3=VIN."
			(at 134.6200 104.1400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_3v3"
			(at 134.6200 104.1400 0)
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
		(at 177.8000 95.2500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "U2"
			(at 182.0700 92.7100 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "MCP1700-1.8"
			(at 182.0700 97.7900 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "SOT-23-3"
			(at 177.8000 95.2500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "3.3V → 1.8V LDO. Same pinout as U1."
			(at 177.8000 95.2500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "vdd_1v8"
			(at 177.8000 95.2500 0)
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
		(at 127.0000 101.6000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_0_GND"
			(at 130.0000 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 127.0000 105.1560 0)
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
		(pts (xy 111.7600 106.6800) (xy 116.8400 106.6800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:PWR_FLAG")
		(at 127.0000 101.6000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_flag_GND"
			(at 130.0000 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 127.0000 98.0440 0)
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
		(at 111.7600 116.8400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_1_GND"
			(at 111.7600 113.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 111.7600 120.3960 0)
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
		(pts (xy 111.7600 114.3000) (xy 111.7600 116.8400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 116.8400 116.8400 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_2_GND"
			(at 116.8400 113.8400 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 116.8400 120.3960 0)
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
		(pts (xy 116.8400 106.6800) (xy 129.5400 106.6800))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 124.4600 114.3000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_3_GND"
			(at 124.4600 111.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 124.4600 117.8560 0)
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
		(pts (xy 116.8400 114.3000) (xy 116.8400 116.8400))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 170.1800 92.7100 270)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_4_GND"
			(at 173.1800 92.7100 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 166.6240 92.7100 0)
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
		(pts (xy 124.4600 111.7600) (xy 124.4600 114.3000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 149.8600 107.9500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_5_GND"
			(at 149.8600 104.9500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 149.8600 111.5060 0)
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
		(pts (xy 127.0000 101.6000) (xy 129.5400 101.6000))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 167.6400 105.4100 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_6_GND"
			(at 167.6400 102.4100 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 167.6400 108.9660 0)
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
		(pts (xy 149.8600 95.2500) (xy 149.8600 97.7900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "power:GND")
		(at 161.2900 105.4100 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "#PWR_7_GND"
			(at 161.2900 102.4100 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Value" "GND"
			(at 161.2900 108.9660 0)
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
		(pts (xy 149.8600 105.4100) (xy 149.8600 107.9500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 161.2900 95.2500) (xy 167.6400 95.2500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 161.2900 102.8700) (xy 161.2900 105.4100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 165.1000 97.7900) (xy 165.1000 113.0300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 165.1000 113.0300) (xy 172.7200 113.0300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 167.6400 95.2500) (xy 172.7200 95.2500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 167.6400 102.8700) (xy 167.6400 105.4100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 170.1800 92.7100) (xy 172.7200 92.7100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 172.7200 97.7900) (xy 172.7200 113.0300))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(label "VDD_3V3"
		(at 124.4600 104.1400 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VDD_3V3"
		(at 129.5400 104.1400 180)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VDD_3V3"
		(at 149.8600 95.2500 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "VDD_3V3"
		(at 165.1000 97.7900 90)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(sheet_instances
		(path "/" (page "1"))
	)
)
