"""SR-3292 — a wire net drawn through other nets' labels becomes per-pin labels on
the shipped build (``sch_gd.trunk_destrike``), kept only when the sheet as
written gets no worse."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch_gd import trunk_destrike as td
from silkroute.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg


def _geom(wires, labels) -> Geometry:
    g = Geometry()
    g.wires[:] = wires
    g.labels[:] = labels
    return g


# A label column on an IC's left pin tips at x=90.17, text running left; a
# trunk of net MDC drawn 1.27 mm off the tips, straight down the column.
_COLUMN = [LabelGlyph(at=(90.17, y), net=n, rotation=180.0)
           for y, n in ((90.17, "TXEN"), (92.71, "TXD0"), (95.25, "TXD1"))]
_TRUNK = WireSeg(a=(88.9, 86.36), b=(88.9, 115.57), net="MDC")


def test_a_trunk_down_a_label_column_strikes_every_label():
    assert td.strikes_by_net(_geom([_TRUNK], list(_COLUMN))) == {"MDC": 3}


def test_own_net_and_anchor_wires_are_not_strikes():
    own = WireSeg(a=(88.9, 86.36), b=(88.9, 115.57), net="TXD0")
    to_anchor = WireSeg(a=(80.0, 92.71), b=(90.17, 92.71), net="X")
    counts = td.strikes_by_net(_geom([own, to_anchor], list(_COLUMN)))
    assert counts.get("TXD0", 0) == 2        # it still strikes the two OTHER labels
    assert "X" not in counts                 # ends on TXD0's anchor: its own wire


def test_a_wire_beside_the_column_is_not_a_strike():
    beside = WireSeg(a=(70.0, 86.36), b=(70.0, 115.57), net="MDC")
    assert td.strikes_by_net(_geom([beside], list(_COLUMN))) == {}


def test_convert_drops_the_wires_and_labels_each_pin_reading_outward():
    net = SimpleNamespace(name="MDC", nodes=[("U1", "1"), ("R1", "2")])
    trunk_label = LabelGlyph(at=(88.9, 100.0), net="MDC")      # mid-run: would dangle
    pin_label = LabelGlyph(at=(88.9, 86.36), net="MDC")        # already on a tip
    g = _geom([_TRUNK, WireSeg(a=(0, 0), b=(1, 0), net="OTHER")],
              [*_COLUMN, trunk_label, pin_label])
    tips = [((88.9, 86.36), (1.0, 0.0)), ((88.9, 115.57), (-1.0, 0.0))]
    td._convert(g, net, tips)
    assert [w.net for w in g.wires] == ["OTHER"]
    mdc = [lab for lab in g.labels if lab.net == "MDC"]
    assert sorted(lab.at for lab in mdc) == [(88.9, 86.36), (88.9, 115.57)]
    new = next(lab for lab in mdc if lab.at == (88.9, 115.57))
    assert new.justify == "right"            # a left-side pin reads outward (SR-192)
    assert td.strikes_by_net(g) == {}


@pytest.mark.parametrize("new,ok", [
    (((0, 1, 5, 9), (0, 3, 9, 9), 2), True),     # strikes down, nothing worse
    (((0, 1, 5, 9), (0, 3, 9, 9), 5), False),    # strikes not down
    (((0, 2, 4, 9), (0, 3, 9, 9), 2), False),    # production gains a HARD
    (((0, 1, 5, 9), (1, 2, 9, 9), 2), False),    # a LETHAL does not pay for itself
    (((0, 1, 6, 9), (0, 3, 9, 9), 2), False),    # production lex worse
])
def test_keep_rule(new, ok):
    old = ((0, 1, 5, 9), (0, 3, 9, 9), 5)
    assert td._no_worse(new, old) is ok


def test_switch_off_leaves_the_geometry_alone(monkeypatch):
    monkeypatch.setattr(td, "DESTRIKE_TRUNKS", False)
    g = _geom([_TRUNK], list(_COLUMN))
    assert td.destrike_trunks(g, {}, None, SimpleNamespace(nets=[]), {}) == []
    assert g.wires == [_TRUNK]


def test_the_writer_that_ships_is_the_one_scored(monkeypatch, tmp_path):
    """gd_bridge hands its writer over (SHIP_WRITER); read() scores that file."""
    seen = []

    def writer(geometry, parts, catalog, path, net_intent, driven):
        seen.append(path)
        path.write_text("(kicad_sch (version 20250114) (generator x))\n")

    tok = td.SHIP_WRITER.set(writer)
    try:
        sheet = td._Sheet(_geom([_TRUNK], list(_COLUMN)), {}, None, None, {}, frozenset())
        _prod, _eye, strikes = sheet.read()
    finally:
        td.SHIP_WRITER.reset(tok)
    assert len(seen) == 1 and strikes == 3


@pytest.mark.parametrize("lanes", [False, True])
def test_a_kept_conversion_is_recorded_as_a_last_resort(lanes):
    """SR-3245's record (user's call on SR-3292, 2026-12-09): a wire that struck text
    was tried and failed, so its labels are the last resort, not a skipped wire."""
    from silkroute.schematic.authoring.sch_gd.layer1_geometry import crossing_wire_first as wf
    g = _geom([], [])
    g.lanes_tried = lanes
    td._record_last_resort(g, "N_CAPP", before=3, left=0, pins=2)
    rec = g.label_last_resort["N_CAPP"]
    assert rec["stage"] == "trunk_destrike" and rec["cause"] == "wire_through_text"
    assert rec["wire_repairs_tried"] == ([wf.LANE_OPEN] if lanes else [])
    assert (rec["crossings_before"], rec["crossings_left"], rec["pin_labels"]) == (3, 0, 2)


def test_the_ship_pass_record_does_not_steer_selection():
    """SR-3166's lane search and SR-3245's lever read what the BUILD converted; the
    ship pass's record is written after the solve and must not change the pick."""
    from silkroute.schematic.authoring.sch_gd import lever_wire_first as lw
    from silkroute.schematic.authoring.sch_gd import open_lanes as ol
    g = _geom([], [])
    td._record_last_resort(g, "N_CAPP", before=1, left=0, pins=2)
    build = ({}, SimpleNamespace(geometry=g))
    assert ol.converted_nets(build) == {} and lw.last_resort_labels(build) == 0
