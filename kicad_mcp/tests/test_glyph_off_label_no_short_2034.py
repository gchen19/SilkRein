"""SR-2034 — the glyph-off-label gate may never join two nets.

Its pool has no wire connectivity, so ``net_merge`` cannot show in the counts
it gates on. Measured on tps546c23 + ``label_outward_justify``: the trade tier
re-stubbed the GND glyph on U1's pin at (151.13, 118.11) to (148.59, 120.65)
along an L whose corner sat on a ``BP3`` label's anchor, and kicad-cli's netlist
bonded BP3 (C7.1, U1.27) into GND. ``emitted_netlist_inprocess`` read the same
sheet as exact, so the oracle here is kicad-cli.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.glyph_contacts import contacts

_PIN = (151.13, 118.11)


def _geom(*, labels=(), wires=()):
    g = Geometry()
    g.labels = list(labels)
    g.wires = list(wires)
    return g


def _gnd(sym_at, *via):
    return PowerSym(at=_PIN, net="GND", outward=(-1.0, 0.0), sym_at=sym_at,
                    stub=[_PIN, *via, sym_at])


def test_a_stub_corner_on_a_foreign_label_anchor_is_a_contact():
    """The tps546c23 move, reduced: the L's corner is the BP3 label's anchor."""
    g = _geom(labels=[LabelGlyph(at=(148.59, 118.11), net="BP3")])
    ps = _gnd((148.59, 120.65), (148.59, 118.11))
    assert contacts(ps, g, []) == {("label", "BP3", (148.59, 118.11))}
    g.labels.append(LabelGlyph(at=(148.59, 118.11), net="GND"))
    assert len(contacts(ps, g, [])) == 1            # a same-net label is no contact


def test_a_stub_through_a_foreign_wire_end_or_pin_is_a_contact():
    g = _geom(wires=[WireSeg(a=(146.05, 120.65), b=(148.59, 120.65), net="BP3")])
    ps = _gnd((148.59, 120.65), (148.59, 118.11))   # glyph anchor on the wire's end
    assert ("wire", (146.05, 120.65), (148.59, 120.65)) in contacts(ps, g, [])
    pin = ((148.59, 119.38), "BP3")                  # a pin tip on the stub's leg
    assert ("pin", (148.59, 119.38)) in contacts(ps, _geom(), [pin])
    assert contacts(ps, _geom(), [((148.59, 119.38), "GND")]) == frozenset()


def test_a_clean_crossing_is_not_a_contact():
    """A perpendicular crossing with no shared point does not connect in KiCad."""
    g = _geom(wires=[WireSeg(a=(147.32, 116.84), b=(147.32, 121.92), net="BP3")])
    ps = _gnd((146.05, 118.11))
    assert contacts(ps, g, []) == frozenset()


@pytest.mark.slow
def test_tps546c23_under_the_justify_lever_ships_its_exact_netlist():
    """Red before the guard (BP3 bonded into GND), green after; the gate still
    moves glyphs on this sheet."""
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    from kicad_mcp.authoring.sch_gd.verification import netlist as N

    spec = gh.load_spec("tps546c23")
    diag = Diagnostics()
    res = _run_once(spec, label_outward_justify=True, diag=diag)
    nl, _meta = N.emitted_netlist_kicadcli(res, Path(tempfile.mkdtemp()), "t", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, diff
    assert [r for r in diag.records if r.component == "glyph_off_label"]
