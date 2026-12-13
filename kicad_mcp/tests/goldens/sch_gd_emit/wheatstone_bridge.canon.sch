(kicad_sch
	(version 20250114)
	(generator "kicad_mcp_sch_gd")
	(generator_version "0.1")
	(uuid "<UUID>")
	(paper "A4")
	(lib_symbols
	(symbol "Connector_Generic:Conn_01x04"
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
		(property "Value" "Conn_01x04"
			(at 0 -7.62 0)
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
		(property "Description" "Generic connector, single row, 01x04, script generated (kicad-library-utils/schlib/autogen/connector/)"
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
		(symbol "Conn_01x04_1_1"
			(rectangle
				(start -1.27 3.81)
				(end 1.27 -6.35)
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
			(rectangle
				(start -1.27 -4.953)
				(end 0 -5.207)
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
			(pin passive line
				(at -5.08 -5.08 0)
				(length 3.81)
				(name "Pin_4"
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
	)
	(rectangle
		(start 116.332 83.646) (end 179.7685 126.88)
		(stroke (width 0.15) (type solid) (color 120 120 120 180))
		(fill (type none))
		(uuid "<UUID>")
	)
	(text_box "bridge"
		(at 117.602 86.146 0)
		(size 60.8965 5.0)
		(stroke (width 0) (type solid))
		(fill (type none))
		(effects (font (size 2 2) (bold yes)) (justify left))
		(uuid "<UUID>")
	)
	(symbol
		(lib_id "Connector_Generic:Conn_01x04")
		(at 128.2700 107.9500 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "J3"
			(at 132.5400 105.4100 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "BRIDGE_4"
			(at 132.5400 110.4900 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"
			(at 128.2700 107.9500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "bridge breakout header (EXC+/EXC-/BR+/BR-)."
			(at 128.2700 107.9500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "bridge"
			(at 128.2700 107.9500 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(pin "3" (uuid "<UUID>"))
		(pin "4" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "J3")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 151.1300 101.6000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Rw1"
			(at 155.1460 101.6000 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "1k"
			(at 147.1140 101.6000 0)
			(effects (font (size 1.27 1.27)) (justify right))
		)
		(property "Footprint" "Resistor_SMD:R_0402_1005Metric"
			(at 151.1300 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "upper arm, left leg (excitation+ -> BR+)."
			(at 151.1300 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "bridge"
			(at 151.1300 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "Rw1")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 151.1300 114.3000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Rw2"
			(at 155.1460 111.7600 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "1k"
			(at 155.1460 116.8400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "Resistor_SMD:R_0402_1005Metric"
			(at 151.1300 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "lower arm, left leg (BR+ -> excitation-)."
			(at 151.1300 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "bridge"
			(at 151.1300 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "Rw2")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 166.3700 101.6000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Rw3"
			(at 170.3860 99.0600 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "1k"
			(at 170.3860 104.1400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "Resistor_SMD:R_0402_1005Metric"
			(at 166.3700 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "upper arm, right leg (excitation+ -> BR-)."
			(at 166.3700 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "bridge"
			(at 166.3700 101.6000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "Rw3")
					(unit 1)
				)
			)
		)
	)
	(symbol
		(lib_id "Device:R")
		(at 166.3700 114.3000 0)
		(unit 1)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(uuid "<UUID>")
		(property "Reference" "Rw4"
			(at 170.3860 111.7600 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Value" "1k"
			(at 170.3860 116.8400 0)
			(effects (font (size 1.27 1.27)) (justify left))
		)
		(property "Footprint" "Resistor_SMD:R_0402_1005Metric"
			(at 166.3700 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Purpose" "lower arm, right leg (BR- -> excitation-)."
			(at 166.3700 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(property "Subsystem" "bridge"
			(at 166.3700 114.3000 0)
			(effects (font (size 1.27 1.27)) (hide yes))
		)
		(pin "1" (uuid "<UUID>"))
		(pin "2" (uuid "<UUID>"))
		(instances
			(project ""
				(path "/<UUID>"
					(reference "Rw4")
					(unit 1)
				)
			)
		)
	)
	(wire
		(pts (xy 143.5100 107.9500) (xy 151.1300 107.9500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 151.1300 97.7900) (xy 158.7500 97.7900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 151.1300 105.4100) (xy 151.1300 107.9500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 151.1300 107.9500) (xy 151.1300 110.4900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 151.1300 118.1100) (xy 158.7500 118.1100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 158.7500 92.7100) (xy 158.7500 97.7900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 158.7500 97.7900) (xy 166.3700 97.7900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 158.7500 118.1100) (xy 158.7500 123.1900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 158.7500 118.1100) (xy 166.3700 118.1100))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 166.3700 105.4100) (xy 166.3700 107.9500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 166.3700 107.9500) (xy 166.3700 110.4900))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(wire
		(pts (xy 166.3700 107.9500) (xy 173.9900 107.9500))
		(stroke (width 0) (type default))
		(uuid "<UUID>")
	)
	(label "EXC+"
		(at 123.1900 105.4100 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "EXC-"
		(at 123.1900 107.9500 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "BR+"
		(at 123.1900 110.4900 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "BR-"
		(at 123.1900 113.0300 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "BR+"
		(at 143.5100 107.9500 180)
		(effects (font (size 1.27 1.27)) (justify right))
		(uuid "<UUID>")
	)
	(label "EXC+"
		(at 158.7500 92.7100 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "EXC-"
		(at 158.7500 123.1900 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(label "BR-"
		(at 173.9900 107.9500 0)
		(effects (font (size 1.27 1.27)) (justify left))
		(uuid "<UUID>")
	)
	(junction
		(at 151.1300 107.9500)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(junction
		(at 158.7500 97.7900)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(junction
		(at 158.7500 118.1100)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(junction
		(at 166.3700 107.9500)
		(diameter 0)
		(color 0 0 0 0)
		(uuid "<UUID>")
	)
	(sheet_instances
		(path "/" (page "1"))
	)
)
