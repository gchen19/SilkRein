"""SR-2840 — a wire that ends on a pin's own tip is not a wire over that pin's name.

A ``PIN_TEXT`` box runs from the pin tip into the body and is padded half a font
height (0.635 mm) on every side, so it overhangs its own tip into empty paper. A
wire that ENDS on the tip overlaps the overhang by 0.635 x 0.1 mm2. ``score_pool``
and ``IncrementalScorer`` had an exemption for exactly that, but it compared the
wire's end with the name obstacle's ``anchor`` (the box CENTRE), so it could only
fire for a wire ending in the middle of the word, and every connecting wire of a
named pin was charged one ``wire_over_pin_text``.

Both scorers now ask the pin's own tip (``…/pin/<i>`` <-> ``…/pintip/<i>``), which
every pool builder registers through ``_register_symbol``; the file frame
(``build_pool_from_sch``) and the in-memory frame (``build_pool_from_geometry``)
are held to the same answer below. A wire that crosses the word, or that reaches
the tip from inside the body, is still charged.

The every-frame switch (``OWN_PIN_TIP_ENDS_CLEAR_OF_NAME``) ships OFF: turned on in
every frame it moves 34 fixed-combo emits (the in-pipeline gates read the same
rule). The rollout decided on 2026-11-24 is the READER LENS instead — the same
rule as a ``score_schematic`` kwarg that only the floors pass; where it is applied
is held by ``tests/test_own_pin_tip_reader_lens_2840.py``. These tests hold what
the rule decides, with the switch forced ON so every scorer is exercised.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch import boundary_score_wires as wires
from kicad_mcp.authoring.sch.boundary_score import score_pool
from kicad_mcp.authoring.sch.boundary_score_model import ViolationKind
from kicad_mcp.authoring.sch.incremental_score import IncrementalScorer
from kicad_mcp.authoring.sch.obstacle_pool import Kind, make_wire_obstacle
from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import build_pool_from_geometry
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

_USB_C = {"symbol": "Connector:USB_C_Receptacle_USB2.0_16P",
          "value": "USB_C_Receptacle_USB2.0_16P",
          "footprint": "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"}
_SPEC = {"parts": [{"ref": "J2", **_USB_C}], "nets": [
    {"name": "GND", "nodes": [["J2", p] for p in ("A1", "A12", "B1", "B12")]},
    {"name": "VBUS", "nodes": [["J2", p] for p in ("A4", "A9", "B4", "B9")]},
    {"name": "SHIELD", "nodes": [["J2", "S1"]]},
]}
_PROBE = "probe-2840"
#: A side pin (horizontal name), the bottom stacked GND (vertical name) — both axes.
_NAMES = ("CC1", "GND")


@pytest.fixture(autouse=True)
def _new_ruler(monkeypatch):
    monkeypatch.setattr(wires, "OWN_PIN_TIP_ENDS_CLEAR_OF_NAME", True)


@pytest.fixture(scope="module")
def built():
    res = run_on_spec(_SPEC)
    out = Path(tempfile.mkdtemp()) / "usbc.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets,
                      center_on_page=False, snap_wires=False,
                      relocate_crossing_stubs=False)
    return res, out


def _file_pool(built):
    return build_pool_from_sch(built[1])


def _memory_pool(built):
    res = built[0]
    return build_pool_from_geometry(res.geometry, res.parts, res.catalog,
                                    driven_power_nets=res.driven_power_nets)


_FRAMES = {"file": _file_pool, "memory": _memory_pool}


def _pin(pool, name: str):
    """``(name obstacle, tip, unit vector pointing OUT of the body)``."""
    text = next(ob for ob in pool.iter_kind(Kind.PIN_TEXT) if ob.name == name)
    head, _sep, idx = text.uuid.rpartition("/pin/")
    tip = pool.get(f"{head}/pintip/{idx}").anchor
    dx, dy = tip[0] - text.anchor[0], tip[1] - text.anchor[1]
    n = (dx * dx + dy * dy) ** 0.5
    return text, tip, (dx / n, dy / n)


def _charged(pool, text) -> tuple[int, int]:
    """``wire_over_pin_text`` between the probe and ``text``: (full score, incremental)."""
    def hits(violations) -> int:
        return sum(1 for v in violations if v.kind is ViolationKind.WIRE_OVER_PIN_TEXT
                   and set(v.items) == {_PROBE, text.uuid})
    full = hits(score_pool(pool).soft)
    inc = hits(IncrementalScorer(pool)._assemble(None, None).soft)
    return full, inc


def _probe(pool, a, b):
    pool.add(make_wire_obstacle(_PROBE, "PROBE", a, b))


@pytest.mark.parametrize("frame", sorted(_FRAMES))
@pytest.mark.parametrize("name", _NAMES)
def test_a_wire_ending_on_the_tip_is_not_over_the_name(built, frame, name):
    pool = _FRAMES[frame](built)
    text, tip, out = _pin(pool, name)
    _probe(pool, tip, (tip[0] + 5.08 * out[0], tip[1] + 5.08 * out[1]))
    assert _charged(pool, text) == (0, 0)


@pytest.mark.parametrize("frame", sorted(_FRAMES))
@pytest.mark.parametrize("name", _NAMES)
def test_a_wire_leaving_the_tip_sideways_is_not_over_the_name(built, frame, name):
    """Along the body edge the wire is still on the overhang only — empty paper."""
    pool = _FRAMES[frame](built)
    text, tip, out = _pin(pool, name)
    _probe(pool, tip, (tip[0] - 1.27 * out[1], tip[1] + 1.27 * out[0]))
    assert _charged(pool, text) == (0, 0)


@pytest.mark.parametrize("frame", sorted(_FRAMES))
@pytest.mark.parametrize("name", _NAMES)
def test_a_wire_across_the_word_is_still_charged(built, frame, name):
    pool = _FRAMES[frame](built)
    text, _tip, out = _pin(pool, name)
    cx, cy = text.anchor
    # Through the middle of the word, perpendicular to the pin, ending clear of every tip.
    _probe(pool, (cx - 5.0 * out[1], cy + 5.0 * out[0]), (cx + 5.0 * out[1], cy - 5.0 * out[0]))
    assert _charged(pool, text) == (1, 1)


@pytest.mark.parametrize("frame", sorted(_FRAMES))
@pytest.mark.parametrize("name", _NAMES)
def test_a_wire_reaching_the_tip_from_inside_the_body_is_still_charged(built, frame, name):
    """It ends on the tip, but the rest of it lies along the word."""
    pool = _FRAMES[frame](built)
    text, tip, out = _pin(pool, name)
    _probe(pool, tip, (tip[0] - 5.08 * out[0], tip[1] - 5.08 * out[1]))
    assert _charged(pool, text) == (1, 1)


@pytest.mark.parametrize("frame", sorted(_FRAMES))
def test_a_wire_ending_just_short_of_the_tip_is_still_charged(built, frame):
    """0.3 mm shy of the tip is not a connection: it is ink in the name's margin."""
    pool = _FRAMES[frame](built)
    text, tip, out = _pin(pool, "CC1")
    _probe(pool, (tip[0] + 0.3 * out[0], tip[1] + 0.3 * out[1]),
           (tip[0] + 5.08 * out[0], tip[1] + 5.08 * out[1]))
    assert _charged(pool, text) == (1, 1)


@pytest.mark.parametrize("frame", sorted(_FRAMES))
def test_the_switch_restores_the_old_ruler(built, frame, monkeypatch):
    """The A/B handle: OFF charges the connecting wire, as before SR-2840."""
    monkeypatch.setattr(wires, "OWN_PIN_TIP_ENDS_CLEAR_OF_NAME", False)
    pool = _FRAMES[frame](built)
    text, tip, out = _pin(pool, "CC1")
    _probe(pool, tip, (tip[0] + 5.08 * out[0], tip[1] + 5.08 * out[1]))
    assert _charged(pool, text) == (1, 1)


def _wire_over_pin_text(pool) -> tuple[int, int]:
    def count(violations) -> int:
        return sum(1 for v in violations if v.kind is ViolationKind.WIRE_OVER_PIN_TEXT)
    return (count(score_pool(pool).soft),
            count(IncrementalScorer(pool)._assemble(None, None).soft))


def test_the_frames_agree_on_the_sheet_as_built(built, monkeypatch):
    """Whole sheet: file frame == in-memory frame == incremental scorer, under either
    ruler. The old ruler used to split the frames here: the in-memory one held the
    zero-length wires that bonded the stacked VBUS pins, which the serializer drops.
    Since #455 one label names the whole stack, so there are no such wires to hold."""
    for ruler in (True, False):
        monkeypatch.setattr(wires, "OWN_PIN_TIP_ENDS_CLEAR_OF_NAME", ruler)
        counts = {f: _wire_over_pin_text(_FRAMES[f](built)) for f in _FRAMES}
        assert counts["file"] == counts["memory"] == (0, 0), (ruler, counts)


@pytest.mark.parametrize("frame", sorted(_FRAMES))
def test_a_zero_length_wire_on_the_tip_is_not_over_the_name(built, frame, monkeypatch):
    """The bond wire the case above no longer has, put back by hand: it sits on the
    tip, and only the old ruler charges it."""
    pool = _FRAMES[frame](built)
    text, tip, _out = _pin(pool, "CC1")
    _probe(pool, tip, tip)
    assert _charged(pool, text) == (0, 0)
    monkeypatch.setattr(wires, "OWN_PIN_TIP_ENDS_CLEAR_OF_NAME", False)
    assert _charged(pool, text) == (1, 1)

