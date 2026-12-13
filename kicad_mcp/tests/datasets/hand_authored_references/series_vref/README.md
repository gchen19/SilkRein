# series_vref — intentionally UNCLAIMED (no motif)

Series voltage reference (`Reference_Voltage:LM4040*` / ADR4x) with its input
series resistor and output bypass cap: reference vertical, VIN rail above, output
right, bypass cap below-right, GND down.

**There is deliberately no `series_vref` Primitive, and that is the point.**

This fixture's job is to pin the GENERIC FALLBACK emit for a shape no recognizer
claims — exactly the L1-L6 "guaranteed-legible fallback" contract (SR-102). It is
live coverage, not an orphan: `spec.json` enrolls it via
`verification/golden.py`'s `CORPUS.glob("*/spec.json")`, and it has committed
`tests/goldens/sch_gd_emit/series_vref.{canon.sch,combo.json}`, so it runs in the
byte-identity harness, the corpus lethal floor, and the registry combo lock.

Do not delete it for having no recognizer (SR-403 proposed this; see
`design/motif_library_closeout_403_2026-07-19.md` for the full disposition). If a
motif is ever added for this shape, the acceptance bar is that the committed
golden changes deliberately.
