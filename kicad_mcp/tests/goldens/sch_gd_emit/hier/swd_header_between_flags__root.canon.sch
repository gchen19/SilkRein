(kicad_sch
	(version 20250114)
	(generator "kicad_mcp")
	(generator_version "0.2")
	(uuid "<UUID>")
	(paper "A4")
	(lib_symbols)
	(text "1 part: J2 SWD"
		(at 20.3200 48.2600 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "nets: SWCLK, SWDIO, GND"
		(at 20.3200 50.8000 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "1 part: J1 MCU"
		(at 71.1200 48.2600 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "nets: SWCLK, SWDIO, GND"
		(at 71.1200 50.8000 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(sheet
		(at 20.3200 20.3200)
		(size 38.1000 25.4000)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(stroke (width 0.1524) (type solid))
		(fill (color 0 0 0 0.0000))
		(uuid "<UUID>")
		(property "Sheetname" "debug"
			(at 20.3200 19.6084 0)
			(effects (font (size 1.27 1.27)) (justify left bottom))
		)
		(property "Sheetfile" "debug.kicad_sch"
			(at 20.3200 45.9366 0)
			(effects (font (size 1.27 1.27)) (justify left top))
		)
		(instances
			(project ""
				(path "/<UUID>"
					(page "2")
				)
			)
		)
	)
	(sheet
		(at 71.1200 20.3200)
		(size 38.1000 25.4000)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(stroke (width 0.1524) (type solid))
		(fill (color 0 0 0 0.0000))
		(uuid "<UUID>")
		(property "Sheetname" "mcu"
			(at 71.1200 19.6084 0)
			(effects (font (size 1.27 1.27)) (justify left bottom))
		)
		(property "Sheetfile" "mcu.kicad_sch"
			(at 71.1200 45.9366 0)
			(effects (font (size 1.27 1.27)) (justify left top))
		)
		(instances
			(project ""
				(path "/<UUID>"
					(page "3")
				)
			)
		)
	)
	(sheet_instances
		(path "/"
			(page "1")
		)
	)
	(embedded_fonts no)
)
