"""SR-1293 — the label geometry model was KIND-BLIND.

``_util.plain_label_bbox`` — the helper whose docstring calls itself "the SAME
geometry the obstacle-pool parser feeds the production scorer" — passed
``arrow_length_mm=0.0`` unconditionally, as did ``wire_label._label_bbox`` and
``port_label._port_label_bbox``. A KiCad ``global_label`` is genuinely wider
than a plain one: it carries a hex chevron drawn around the text. So the placer
positioned a promoted label as if it were plain, ``serialize`` emitted it as a
``global_label``, and the extra width landed on whatever was next to it.

The parser had it right all along (``_register_label`` passes the hex constants
for GLOBAL_LABEL/HIER_LABEL) — which is exactly why the two disagreed.

## The chevron is measured, not assumed

``kicad-cli sch export svg`` renders one ``global_label`` per file; the extent
of the drawn hex outline minus the invisible ``<text textLength=>`` gives the
chevron. Over ten real net names at font 1.27:

    A 3.334 | VIN 3.354 | +3V0 3.354 | GND 3.353 | SCL 3.354
    VBUS_SENSE 3.353 | MCU_RESET_N 3.353 | LX2 3.353 | VOUT2 3.354
    SWDIO_TMS 3.354                              => 3.353 mm, FLAT

⚠ That is NOT the 5.0 in ``GLOBAL_LABEL_ARROW_LENGTH_MM``, and the constant is
deliberately left alone anyway — see ``test_the_shipped_constant_stays_conservative``.
"""
from __future__ import annotations

import warnings

import pytest

from kicad_mcp.authoring.sch.label_geometry import (
    GLOBAL_LABEL_ARROW_LENGTH_MM,
    GLOBAL_LABEL_LATERAL_MM,
    LABEL_CONNECTION_PAD_MM,
    annotation_text_bbox,
    label_glyph_metrics,
)
from kicad_mcp.authoring.sch_gd._util import plain_label_bbox
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.ir import Geometry

#: KiCad's own rendered glyph width per net, from `kicad-cli sch export svg`
#: (hex outline extent). Recorded so the claim is checkable without re-running
#: the renderer; `test_the_shipped_constant_stays_conservative` uses it.
_KICAD_GLYPH_MM = {
    "A": 4.645, "VIN": 6.581, "+3V0": 8.637, "GND": 7.427, "SCL": 7.064,
    "VBUS_SENSE": 15.470, "MCU_RESET_N": 16.619, "LX2": 7.004,
    "VOUT2": 9.483, "SWDIO_TMS": 14.019,
}


def _spec():
    return {
        "parts": [
            {"ref": "U1", "value": "TOY", "footprint": "SOIC-8",
             "lib_id": "Device:R"},
            {"ref": "R1", "value": "10k", "footprint": "0603",
             "lib_id": "Device:R"},
            {"ref": "C1", "value": "100n", "footprint": "0603",
             "lib_id": "Device:C"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "1"], ["R1", "1"]]},
            {"name": "OUT", "nodes": [["U1", "2"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "3"], ["R1", "2"], ["C1", "2"]]},
        ],
    }


# --- the rule ---------------------------------------------------------------

def test_a_promoted_net_is_sized_with_its_chevron():
    """The defect in one assertion: same net, same anchor, and the promoted
    box must be WIDER by the chevron."""
    assert label_glyph_metrics("VIN") == (0.0, None)
    assert label_glyph_metrics("VIN", frozenset({"VIN"})) == (
        GLOBAL_LABEL_ARROW_LENGTH_MM, GLOBAL_LABEL_LATERAL_MM)

    plain = plain_label_bbox("VIN", (100.0, 100.0), 0, "left")
    hexed = plain_label_bbox("VIN", (100.0, 100.0), 0, "left",
                             frozenset({"VIN"}))
    # +arrow, MINUS the connection pad: for a hex glyph the anchor IS the
    # chevron tip, so `bboxes_for_label_rotations` drops the wire-side pad that
    # a plain label gets (it would otherwise cover blank canvas — measured on
    # +3V0, where it swallowed a neighbouring capacitor body). Asserting the
    # bare arrow here would be asserting a bbox the model does not, and should
    # not, produce.
    delta = (hexed[2] - hexed[0]) - (plain[2] - plain[0])
    assert delta == pytest.approx(
        GLOBAL_LABEL_ARROW_LENGTH_MM - LABEL_CONNECTION_PAD_MM, abs=1e-6)
    assert delta > 0, "a promoted label must never be boxed NARROWER"
    # and the perpendicular axis switches to the hex's own flat height
    assert (hexed[3] - hexed[1]) == pytest.approx(GLOBAL_LABEL_LATERAL_MM,
                                                 abs=1e-6)


def test_a_net_not_promoted_is_untouched():
    """The control. Without it every test here would pass for a change that
    simply widened every label — which would be a different bug, not a fix."""
    assert plain_label_bbox("VIN", (100.0, 100.0), 0, "left") == \
        plain_label_bbox("VIN", (100.0, 100.0), 0, "left", frozenset({"OUT"}))


def test_the_shipped_constant_stays_conservative():
    """Why ``GLOBAL_LABEL_ARROW_LENGTH_MM`` is NOT retuned to the measured
    3.353 mm.

    The constant is paired with a text-width model (``0.85 * n * font``) that
    UNDER-measures KiCad's ink, and 5.0 over-measures the chevron; together the
    pair brackets the real glyph from ABOVE on every sampled net. This bbox is
    a KEEPOUT, so wide is the safe side — "correcting" the arrow alone would
    make the box narrower than the ink it exists to defend, which is the very
    failure SR-1293 is about.

    If someone does retune it, this test says what must stay true.
    """
    for net, kicad_mm in _KICAD_GLYPH_MM.items():
        b = annotation_text_bbox(net, (0.0, 0.0), font_size_mm=1.27)
        model = (b[2] - b[0]) + GLOBAL_LABEL_ARROW_LENGTH_MM
        assert model >= kicad_mm, (
            f"{net}: model {model:.3f} mm is NARROWER than KiCad's rendered "
            f"glyph {kicad_mm:.3f} mm — the keepout no longer covers the ink")


# --- the plumbing -----------------------------------------------------------

def test_the_solver_carries_the_kind_and_selection_still_runs():
    """``hex_label_nets`` is CONTEXT, not a lever.

    ``run_on_spec`` treats any non-context kwarg as an override that BYPASSES
    lever selection. Since SR-545 promotes sheet-LOCAL nets, the set is non-empty
    on EVERY multi-sheet build — so getting this wrong would silently drop all
    of them onto a single unselected pass. That is the whole reason for the
    ``_CONTEXT_KWARGS`` entry, and this is what pins it.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        plain = run_on_spec(_spec())
        hexed = run_on_spec(_spec(), hex_label_nets=frozenset({"VIN", "OUT"}))

    assert plain.geometry.hex_label_nets == frozenset()
    assert hexed.geometry.hex_label_nets == frozenset({"VIN", "OUT"})
    assert (hexed.lever_selection or {}).get("ran") is True, (
        "hex_label_nets was treated as an override and bypassed lever "
        "selection — every multi-sheet build would lose its combo sweep")
    assert (plain.lever_selection or {}).get("ran") is True


def test_the_default_is_empty_so_existing_builds_are_byte_identical():
    """Nothing moves until a caller declares promoted nets. This is what keeps
    the single-sheet corpus and every golden untouched."""
    assert Geometry().hex_label_nets == frozenset()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        a = run_on_spec(_spec())
        b = run_on_spec(_spec(), hex_label_nets=frozenset())
    assert {lb.net: tuple(lb.at) for lb in a.geometry.labels} == \
        {lb.net: tuple(lb.at) for lb in b.geometry.labels}
