# From a part number to a footprint and symbol you can trust (#570)

How SilkRoute gets CAD for a part, how it decides whether the result is right, and
which open-source projects were considered. The defects this design fixes are
#573 (copper), #574 (symbols), #575 (verification) and #576 (sources and datasheet
input).

## The method

1. **Use an existing part when the part number really matches.** Order: a bundle the
   user passed, KiCad's own libraries, a downloaded Ultra Librarian folder, an earlier
   extraction, CERN's KiCad libraries (#827), LCSC/EasyEDA, the datasheet, and DigiKey if asked for. A match must
   name the same package: `mpn_match.py` separates the parts of an order code that
   change the package from the ones that change reel, grade or temperature. An earlier
   extraction made for another order code can be used but is never `confirmed`.
2. **Otherwise read the datasheet.** The page finder looks for the drawing of the
   ordered package, not just any drawing. The model fills a small schema (`wire.py`),
   which is converted to `FootprintExtraction`. `source_page` is a page of the
   original PDF.
3. **Prefer printed copper to calculated copper.** If the vendor prints a land
   pattern, every pad is placed where it is printed (`explicit_land.py`). Lands are
   calculated from the package drawing by IPC-7351 only when none is printed.
   `BuildResult.copper_source` says which happened. Contradictory input is refused
   with the reason. Before that, the reading is checked against itself: every lead on its
   row and pitch, no empty place, counted the right way round, rows and ball grids that suit
   the body, printed dimensions that agree with the lands made from them. A doubt is not
   dropped: it keeps the part `unconfirmed` unless step 5 settles it.
4. **Draw everything else the part needs.** Silk, fab, courtyard, pin 1, windowed
   paste on an exposed pad, thermal vias when the datasheet asks for them, and
   keep-outs as rule areas.
5. **Confirm it.** `verify_part` runs on every part, adopted or built, before it is
   registered. It compares the lands with an independent footprint: KiCad's part of
   that number, or the package KiCad describes with the same family, pin count, pitch,
   body and exposed pad. The comparison is made in four rotations, with body and marks
   turned along. Only the best-fitting references may confirm; a poorer one leads to
   `unconfirmed` at most.

   | status | meaning | effect |
   |---|---|---|
   | `confirmed` | lands agree with an independent footprint | usable |
   | `unconfirmed` | no suitable reference, or a difference that needs a person, such as another exposed-pad size or tab number; the reasons say which | usable, check it by hand |
   | `contradicted` | lands disagree with a reference that applies | `ok: false`, not registered |

   No verdict covers pin names. Those come from the datasheet or the library.

   The rule for every check: a wrong part is never silent, and a right part is never
   refused. What cannot be decided becomes a reason that says what to compare.
6. **Draw the symbol for the circuit around it.** A converter has its input and
   control pins on the left, switch node, output and feedback on the right, and ground
   at the bottom, so the feedback divider and output filter can be drawn next to the
   pins they use. Op-amps and comparators are KiCad's triangles. Pin types come from
   the stated direction first, then from the name in the context of the whole part.

## Ground truth

`kicad_mcp/tests/datasets/live_parts/` holds 24 parts whose datasheets were read by
hand twice. `test_live_parts_570.py` turns 23 of them into what a perfect reading
would give and grades the footprint and the symbol. `test_verify_stock_575.py` grades the
verdict on them, and on deliberately damaged stock parts. Neither grades the model's
reading. The reading test does (#680): `kicad_mcp/scripts/live_parts_corpus.py` downloads
the datasheets, checks that each is the recorded document and revision, and says for free
whether the model would be sent every page the hand reading used. The `bench` command then
runs the model over them and counts package, pads, pin names and pin types apart. That
last step is paid; `--dry-run` prints its estimate. It covers 22 parts: the datasheets of
LM358P and AO3400A print no land pattern. TPS61088RHLR is graded by the older drawing its
own datasheet prints, not by the RHL0020A its truth was read from. The key is turned to
the pose the prompt asks for, pin 1 at the top of the left row. The bench runs the footprint pass alone, without the second pass
over the pin table that `generate_part` adds when pins are missing.

## What was considered instead

No open-source project goes from a part number or datasheet to a verified footprint
and symbol. Useful pieces exist for single steps.

| project | licence | use |
|---|---|---|
| KiCad stock libraries | CC-BY-SA 4.0 with a design exception | first source, and the reference for step 5 |
| KiCad footprint generator | GPL-3.0-or-later | rebuilt 1,491 of 1,491 stock footprints tried. Can be run as a separate program; must not be imported |
| KiCad KLC checker | GPL-3.0 | separate style check. It gave the same report for four deliberately wrong SOIC-8 footprints, so it says nothing about copper |
| CERN KiCad libraries | CERN-OHL-P-2.0 | a source since #827: 20,000 order codes. Pin numbers agree with KiCad's for 408 of 482 shared parts, so step 5 runs on it as well |
| STM32 open pin data | BSD-3-Clause | candidate pin source for STM32 |
| easyeda2kicad | AGPL-3.0 | converts LCSC parts. Runs as a separate program (#600) |
| KiPart | MIT | writes symbols from a table, but somebody must choose sides and types |
| tscircuit footprinter | MIT | not used: 11 of 31 packages were within 0.05 mm of KiCad's |

What stays ours: reading the datasheet, the verification, the pin roles, and the
footprints of irregular packages.

## Not done

- The STM32 source.
- A second, blind reading of the datasheet compared pad by pad. `land_pattern_check`
  reviews the first reading instead.
- A paid run on real datasheets with the new input schema.
