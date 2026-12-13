(kicad_sch
	(version 20250114)
	(generator "kicad_mcp")
	(generator_version "0.2")
	(uuid "<UUID>")
	(paper "A4")
	(lib_symbols)
	(text "5 parts: U2 W25Q16JVSS, SW1 BOOTSEL"
		(at 20.3200 48.2600 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "nets: +3V3, GND"
		(at 20.3200 50.8000 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "4 parts: SW2 RUN, D1 GREEN"
		(at 73.6600 48.2600 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "nets: RUN, +3V3, GND"
		(at 73.6600 50.8000 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "1 part: J2 SWD"
		(at 20.3200 86.3600 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "nets: GND"
		(at 20.3200 88.9000 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "2 parts: J3 GPIO_A, J4 GPIO_B"
		(at 73.6600 86.3600 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "nets: RUN, +3V3, GND"
		(at 73.6600 88.9000 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(sheet
		(at 20.3200 20.3200)
		(size 40.6400 25.4000)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(stroke (width 0.1524) (type solid))
		(fill (color 0 0 0 0.0000))
		(uuid "<UUID>")
		(property "Sheetname" "flash_debug_p1"
			(at 20.3200 19.6084 0)
			(effects (font (size 1.27 1.27)) (justify left bottom))
		)
		(property "Sheetfile" "flash_debug_p1.kicad_sch"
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
		(at 73.6600 20.3200)
		(size 40.6400 25.4000)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(stroke (width 0.1524) (type solid))
		(fill (color 0 0 0 0.0000))
		(uuid "<UUID>")
		(property "Sheetname" "flash_debug_p2"
			(at 73.6600 19.6084 0)
			(effects (font (size 1.27 1.27)) (justify left bottom))
		)
		(property "Sheetfile" "flash_debug_p2.kicad_sch"
			(at 73.6600 45.9366 0)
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
	(sheet
		(at 20.3200 58.4200)
		(size 38.1000 25.4000)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(stroke (width 0.1524) (type solid))
		(fill (color 0 0 0 0.0000))
		(uuid "<UUID>")
		(property "Sheetname" "flash_debug_p3"
			(at 20.3200 57.7084 0)
			(effects (font (size 1.27 1.27)) (justify left bottom))
		)
		(property "Sheetfile" "flash_debug_p3.kicad_sch"
			(at 20.3200 84.0366 0)
			(effects (font (size 1.27 1.27)) (justify left top))
		)
		(instances
			(project ""
				(path "/<UUID>"
					(page "4")
				)
			)
		)
	)
	(sheet
		(at 73.6600 58.4200)
		(size 39.3700 25.4000)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(stroke (width 0.1524) (type solid))
		(fill (color 0 0 0 0.0000))
		(uuid "<UUID>")
		(property "Sheetname" "gpio_headers"
			(at 73.6600 57.7084 0)
			(effects (font (size 1.27 1.27)) (justify left bottom))
		)
		(property "Sheetfile" "gpio_headers.kicad_sch"
			(at 73.6600 84.0366 0)
			(effects (font (size 1.27 1.27)) (justify left top))
		)
		(instances
			(project ""
				(path "/<UUID>"
					(page "5")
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
