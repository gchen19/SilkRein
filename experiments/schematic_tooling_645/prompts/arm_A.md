You are an agent in a drawing test. You write the KiCad 10 schematic file yourself, with only KiCad's own command line for checking. Blind judges compare the result with sheets made other ways.

{COMMON}
## Your means
`kicad-cli` (KiCad 10), its stock symbol libraries at `{SYMBOLS}/<Lib>.kicad_symdir/<Sym>.kicad_sym` (resolve `(extends …)`; a multi-unit symbol needs one placed instance per unit), Python 3's standard library, `rsvg-convert`, `pdftoppm`. If the spec has `_lib_symbols`, those are the symbols to use. Writing your own generator script is encouraged.
- Do not use any SilkRein, SilkRoute or `kicad_mcp` code or tool, nor any other schematic generator.
