"""SR-2828 — a library pass-through 0603 whose drawn courtyard hugs its pads.

The lands of the stock ``Capacitor_SMD:C_0603_1608Metric`` (±0.775, 0.9 x 0.95
mm) with a courtyard drawn only 0.10 mm outside them: 2.65 x 1.15 mm.

The placer's spacing envelope is pads + ``COURTYARD_CLEARANCE_MM`` or the drawn
courtyard, whichever reaches further. The stock 0603 draws its courtyard at
pads + 0.25 (rounded out to 2.96 x 1.46), so since SR-2828 its envelope IS its
courtyard and there is no margin left between "the envelopes overlap" and
"KiCad reports ``courtyards_overlap``". This footprint keeps one — the
envelope is 2.95 x 1.45 mm, 0.15 mm a side outside the drawn outline — which
is what the SR-1968 / SR-1995 ``spacing_only`` verdicts are about. (Before SR-2828
the stock 0603 had a 0.275 mm margin only because the clearance was counted
twice.)
"""
from __future__ import annotations

import contextlib
from pathlib import Path

from tests.conftest import seeded_footprints

TIGHT_0603_KEY = "t2828:C_0603_tight_courtyard"
# Drawn courtyard: ±1.325 x ±0.575. Envelope: ±1.475 x ±0.725. Pads: ±1.225 x ±0.475.
_TIGHT_0603_MOD = """(footprint "C_0603_tight_courtyard"
  (layer "F.Cu")
  (property "Reference" "REF**" (at 0 -1.43 0) (layer "F.SilkS")
    (effects (font (size 1 1) (thickness 0.15))))
  (property "Value" "C_0603_tight_courtyard" (at 0 1.43 0) (layer "F.Fab")
    (effects (font (size 1 1) (thickness 0.15))))
  (attr smd)
  (fp_rect (start -1.325 -0.575) (end 1.325 0.575)
    (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))
  (pad "1" smd roundrect (at -0.775 0) (size 0.9 0.95) (layers "F.Cu" "F.Paste" "F.Mask")
    (roundrect_rratio 0.25))
  (pad "2" smd roundrect (at 0.775 0) (size 0.9 0.95) (layers "F.Cu" "F.Paste" "F.Mask")
    (roundrect_rratio 0.25))
)
"""


@contextlib.contextmanager
def tight_courtyard_library_0603(tmp_dir):
    """Register :data:`TIGHT_0603_KEY` for the block and restore the catalog on
    exit (:func:`tests.conftest.seeded_footprints`). Yields the key."""
    from kicad_mcp.authoring import pcb_writer
    from kicad_mcp.authoring.library_footprint import build_catalog_entry

    mod = Path(tmp_dir) / "C_0603_tight_courtyard.kicad_mod"
    mod.write_text(_TIGHT_0603_MOD)
    with seeded_footprints(TIGHT_0603_KEY):
        pcb_writer.FOOTPRINT_CATALOG[TIGHT_0603_KEY] = build_catalog_entry(TIGHT_0603_KEY, mod)
        yield TIGHT_0603_KEY


@contextlib.contextmanager
def library_footprint(tmp_dir, name, *graphics, pads=None):
    """Register the library footprint ``t1179:<name>`` for the block: ``graphics`` on its front
    courtyard, e.g. ``"(fp_circle (center 0 0) (end 3 0)"``, and the lands of the 0603 above, or
    ``pads``. Yields the key."""
    from kicad_mcp.authoring import pcb_writer
    from kicad_mcp.authoring.library_footprint import build_catalog_entry

    drawn = "\n".join(f'  {g} (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))'
                      for g in graphics)
    head, rest = _TIGHT_0603_MOD.replace("C_0603_tight_courtyard", name).split("  (fp_rect", 1)
    lands = pads or rest[rest.index("  (pad"):]
    key, mod = f"t1179:{name}", Path(tmp_dir) / f"{name}.kicad_mod"
    mod.write_text(f"{head}{drawn}\n{lands}")
    with seeded_footprints(key):
        pcb_writer.FOOTPRINT_CATALOG[key] = build_catalog_entry(key, mod)
        yield key
