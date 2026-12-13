"""Netlist-safety: KiCad ``unconnected-(...)`` pseudo-nets emit no_connects, not
labels (issue SR-196).

A single-pin net named by KiCad's ``unconnected-(<ref>-...-Pad<n>)`` convention
is a genuinely-unconnected pad the extractor carried over from a real board. If
it is rendered as a LABEL, the label-slide pass tucks it off the pin with a
connectivity stub — and that stub's far end can land on a FOREIGN net's
connecting wire, silently bonding the pin into the wrong net. On the held-out
``sonde_u`` board this shorted J1 pad 10 into the ``Net-(J1-Pad11)`` collapse
bus (pads 8/10/11/12 fused), an ERC-clean but electrically WRONG netlist.

The emitter must render such pins as an explicit ``(no_connect)`` at the pin —
netlist-exact (an isolated singleton, matching the spec) and stub-free — while
leaving genuinely-named single-pin interface nets (test points, edge pins) as
labels.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd._util import _is_unconnected_pseudo_net
from kicad_mcp.authoring.sch_gd.glue import _run_once


class _Net:
    def __init__(self, name, nodes):
        self.name = name
        self.nodes = nodes


def test_pseudo_net_predicate():
    assert _is_unconnected_pseudo_net(_Net("unconnected-(J1-Pad10)", [("J1", "10")]))
    assert _is_unconnected_pseudo_net(_Net("/unconnected-(J1-Pad10)", [("J1", "10")]))
    # multi-pin unconnected-ish name is NOT a pseudo no-connect
    assert not _is_unconnected_pseudo_net(
        _Net("Net-(J1-Pad11)", [("J1", "8"), ("J1", "11"), ("J1", "12")]))
    # named single-pin interface net stays a signal (label)
    assert not _is_unconnected_pseudo_net(_Net("VIN", [("J3", "1")]))
    assert not _is_unconnected_pseudo_net(_Net("TP_PROBE", [("U1", "5")]))


_SPEC = {
    "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
    "parts": [
        {"ref": "U1", "value": "GENERIC", "footprint": "SOIC-8"},
        {"ref": "C1", "value": "10uF", "footprint": "0805"},
        {"ref": "C2", "value": "22uF", "footprint": "0805"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "3"], ["C1", "1"]]},
        {"name": "VOUT", "nodes": [["U1", "2"], ["C2", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"], ["C2", "2"]]},
        # KiCad-style unconnected pad -> must become a no_connect, never a label.
        {"name": "unconnected-(U1-Pad4)", "nodes": [["U1", "4"]]},
        # A genuinely-named single-pin interface -> must stay a label.
        {"name": "TP_PROBE", "nodes": [["U1", "5"]]},
    ],
}


def test_unconnected_pseudo_net_emits_no_connect_not_label():
    run = _run_once(_SPEC)
    g = run.geometry
    unc_labels = [l for l in g.labels
                  if str(l.net).lstrip("/").startswith("unconnected-")]
    assert not unc_labels, (
        f"unconnected-(...) pad should emit no_connect, not a label: {unc_labels}")
    # The named single-pin interface net keeps its label (not suppressed).
    assert any(str(l.net) == "TP_PROBE" for l in g.labels), \
        "named single-pin interface net should stay a label"
    # A no_connect glyph is emitted for the unconnected pad (and any other
    # genuinely-floating part pin) — the pin is not left dangling.
    assert g.no_connects, "expected explicit no_connect glyphs for floating pins"
