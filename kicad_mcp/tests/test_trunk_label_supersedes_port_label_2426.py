"""SR-2426 — L3's per-pin label supersedes a same-net label already on the tip.

SR-2375's ship-grid vetting refused BP6's half-grid channel on tps546c23, and the
reroute left the net's far endpoint ON C6's pin tip, so ``port_labels`` anchored
the port label there with no stub. L3 then converted BP6 to per-pin labels and
appended a second BP6 label on the same point: a ``same_net_label_overlap``
(+1 HARD on the final frame) that the soft-frame lens read as port_labels'
cost, so the selector dropped the lever and shipped the sheet SR-2385's judge
rejected. With a stub the conversion removes the stub and the dangling-label
gate drops the port label later; the no-stub case now ends the same way, one
label per pin. (Keeping the port label instead was measured and dropped: its
outward text costs a HARD in the candidate's final frame and the SR-954 lens
still declines port_labels — see ``trunk_pick.drop_same_net_label_at``.)
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.glue_stages_labels import _stage_trunk_label_tools
from kicad_mcp.authoring.sch_gd.ir import LabelGlyph, WireSeg

TIP_C = (138.43, 120.65)
TIP_U = (151.13, 123.19)


def _tools(labels):
    circuit = SimpleNamespace(nets=[SimpleNamespace(name="BP6", nodes=[("C6", "1"), ("U1", "7")])])
    geometry = SimpleNamespace(
        wires=[WireSeg(a=TIP_C, b=(142.24, 120.65), net="BP6"),
               WireSeg(a=(142.24, 120.65), b=TIP_U, net="BP6"),
               WireSeg(a=(100.0, 100.0), b=(110.0, 100.0), net="VIN")],
        labels=list(labels))
    tips = {("C6", "1"): TIP_C, ("U1", "7"): TIP_U}
    _score, convert = _stage_trunk_label_tools(
        None, circuit=circuit, _ser_c_raw=None, geometry=geometry, parts={},
        catalog=None, driven_power_nets=frozenset(), _tf_c=None, _score_c=None,
        pin_xy=lambda r, pad: tips.get((r, pad)),
        pin_outward=lambda r, pad: (-1.0, 0.0) if r == "C6" else (1.0, 0.0),
        _lab_justify=lambda ow: "")
    return geometry, convert


def _bp6(geometry):
    return sorted((round(lb.at[0], 2), round(lb.at[1], 2), lb.is_port)
                  for lb in geometry.labels if lb.net == "BP6")


def test_a_port_label_on_the_converted_pin_tip_is_superseded():
    port = LabelGlyph(at=TIP_C, net="BP6", rotation=180.0, justify="right", is_port=True)
    geometry, convert = _tools([port])
    removed, added = convert("BP6")
    assert len(removed) == 2 and [(r, p) for _l, r, p in added] == [("C6", "1"), ("U1", "7")]
    assert _bp6(geometry) == [(138.43, 120.65, False), (151.13, 123.19, False)]
    assert port not in geometry.labels
    assert [w.net for w in geometry.wires] == ["VIN"]


def test_a_port_label_one_stub_off_the_tip_is_left_to_the_dangling_gate():
    # The stubbed shape (pre-SR-2375 tps546c23: boundary 121.285, anchor 121.92):
    # the conversion removes the stub with the net's wires and does not touch the
    # label, exactly as before, so every golden of that shape stays byte-identical.
    port = LabelGlyph(at=(138.43, 121.92), net="BP6", rotation=180.0, justify="right", is_port=True)
    geometry, convert = _tools([port])
    convert("BP6")
    assert _bp6(geometry) == [(138.43, 120.65, False), (138.43, 121.92, True),
                              (151.13, 123.19, False)]


def test_a_foreign_label_on_the_tip_is_not_touched():
    other = LabelGlyph(at=TIP_C, net="VIN")
    geometry, convert = _tools([other])
    convert("BP6")
    assert other in geometry.labels
    assert _bp6(geometry) == [(138.43, 120.65, False), (151.13, 123.19, False)]


def test_a_trial_conversion_restores_the_superseded_label_with_the_snapshot():
    # L3 trials a conversion and reverts by list restore; the superseded label
    # must come back with it.
    port = LabelGlyph(at=TIP_C, net="BP6", rotation=180.0, justify="right", is_port=True)
    geometry, convert = _tools([port])
    snap_w, snap_l = list(geometry.wires), list(geometry.labels)
    convert("BP6")
    geometry.wires[:] = snap_w
    geometry.labels[:] = snap_l
    assert geometry.labels == [port] and len(geometry.wires) == 3
