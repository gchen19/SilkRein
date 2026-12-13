(kicad_sch
	(version 20250114)
	(generator "kicad_mcp")
	(generator_version "0.2")
	(uuid "<UUID>")
	(paper "A4")
	(lib_symbols)
	(text "3 parts: U1 SRC_A, R1 10k"
		(at 20.3200 48.2600 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "nets: SIG_BUS, GND"
		(at 20.3200 50.8000 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "3 parts: U2 SNK_B, R3 10k"
		(at 72.3900 48.2600 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(text "nets: SIG_BUS, GND"
		(at 72.3900 50.8000 0)
		(effects (font (size 1.27 1.27)) (justify left top))
		(uuid "<UUID>")
	)
	(sheet
		(at 20.3200 20.3200)
		(size 39.3700 25.4000)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(stroke (width 0.1524) (type solid))
		(fill (color 0 0 0 0.0000))
		(uuid "<UUID>")
		(property "Sheetname" "sheet_a"
			(at 20.3200 19.6084 0)
			(effects (font (size 1.27 1.27)) (justify left bottom))
		)
		(property "Sheetfile" "sheet_a.kicad_sch"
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
		(at 72.3900 20.3200)
		(size 39.3700 25.4000)
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(dnp no)
		(fields_autoplaced yes)
		(stroke (width 0.1524) (type solid))
		(fill (color 0 0 0 0.0000))
		(uuid "<UUID>")
		(property "Sheetname" "sheet_b"
			(at 72.3900 19.6084 0)
			(effects (font (size 1.27 1.27)) (justify left bottom))
		)
		(property "Sheetfile" "sheet_b.kicad_sch"
			(at 72.3900 45.9366 0)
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
