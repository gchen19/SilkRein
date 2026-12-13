"""SR-2085 — a library pass-through 0603 that draws NO ``*.CrtYd``.

The pads of the catalog ``"0603"`` family (±0.825, 0.9 x 1.0 mm roundrect
0.25) and nothing else. Every catalog-emitted footprint carries a courtyard
since SR-2085, so this is the one kind of footprint left on which KiCad's
``courtyards_overlap`` has nothing to compare — what the SR-2009 / SR-1914 / SR-2031 /
SR-2032 / SR-2448 "pad-only" verdicts are still for.
"""
from __future__ import annotations

import contextlib
from pathlib import Path

from tests.conftest import seeded_footprints

PADS_ONLY_0603_KEY = "t2085:R_0603_no_courtyard"
_PADS_ONLY_0603_MOD = """(footprint "R_0603_no_courtyard"
  (layer "F.Cu")
  (attr smd)
  (pad "1" smd roundrect (at -0.825 0) (size 0.9 1) (layers "F.Cu" "F.Paste" "F.Mask")
    (roundrect_rratio 0.25))
  (pad "2" smd roundrect (at 0.825 0) (size 0.9 1) (layers "F.Cu" "F.Paste" "F.Mask")
    (roundrect_rratio 0.25))
)
"""


@contextlib.contextmanager
def pads_only_library_0603(tmp_dir):
    """Register :data:`PADS_ONLY_0603_KEY` — a library pass-through footprint
    with the ``"0603"`` lands and no courtyard — for the block, and restore the
    catalog on exit (:func:`tests.conftest.seeded_footprints`). Yields the key."""
    from kicad_mcp.authoring import pcb_writer
    from kicad_mcp.authoring.library_footprint import build_catalog_entry

    mod = Path(tmp_dir) / "R_0603_no_courtyard.kicad_mod"
    mod.write_text(_PADS_ONLY_0603_MOD)
    with seeded_footprints(PADS_ONLY_0603_KEY):
        pcb_writer.FOOTPRINT_CATALOG[PADS_ONLY_0603_KEY] = build_catalog_entry(
            PADS_ONLY_0603_KEY, mod)
        yield PADS_ONLY_0603_KEY
