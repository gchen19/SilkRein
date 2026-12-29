"""SR-2249 — a net whose labels all sit where a hex flag does not fit used to get the
cheapest promotion anyway (16 of daq_node E_opus's 18 HARDs were such flags). Now, when
every promotion costs, the net is offered a NEW flag at its clear places too and takes one
when it is strictly cheaper; its plain labels stay."""
from __future__ import annotations

import json
import re
from pathlib import Path

from kicad_mcp.authoring.sch import one_global_label as ogl
from kicad_mcp.authoring.sch.emit import emit_label, emit_wire_segment

REF = Path(__file__).parent / "datasets" / "hand_authored_references"
_U = "00000000-0000-4000-8000-{:012d}"


def _wires(*segs, n=1):
    return [emit_wire_segment(a, b, _U.format(i)) for i, (a, b) in enumerate(segs, n)]


def _sheet(tmp_path, *blocks, name="s.kicad_sch"):
    sch = tmp_path / name
    sch.write_text("(kicad_sch\n" + "".join(b + "\n" for b in blocks) + ")\n")
    return sch


# BUS0 runs from U1.1 at (10.16, 20.32) to U2.1 at (50.8, 20.32); its one plain label sits
# at the left tip pointing left, clear — but the hex flag is 3.35 mm wider and would land on
# a wall of three foreign labels stacked just beyond it (measured: the promotion costs 4
# LETHALs, a flag on the run costs nothing). The run itself is clear above and below.
OWN = ((10.16, 20.32), (50.8, 20.32))


def _cramped(tmp_path):
    blocks = _wires(OWN)
    blocks.append(emit_label("BUS0", OWN[0], _U.format(100), justify="right", rotation_deg=180))
    for i, y in enumerate((19.05, 20.32, 21.59), 200):            # the wall, one net each
        blocks += _wires(((-5.08, y), (0.0, y)), n=i)
        blocks.append(emit_label(f"WW{i}", (0.0, y), _U.format(i + 50), justify="left",
                                 rotation_deg=0))
    return _sheet(tmp_path, *blocks)


class _Net:
    name = "BUS0"
    nodes = (("U1", "1"), ("U2", "1"))


class _Circuit:
    nets = (_Net(),)


class _Part:
    at_mm = None            # no solved position: the emit shift stays (0, 0)

    def __init__(self, ref):
        self.ref = ref


def _fake_pins(monkeypatch):
    from kicad_mcp.authoring.sch import geometry
    tips = {("U1", "1"): OWN[0], ("U2", "1"): OWN[1]}
    outs = {("U1", "1"): (-1.0, 0.0), ("U2", "1"): (1.0, 0.0)}
    monkeypatch.setattr(geometry, "pin_world_position",
                        lambda part, pad, cat: tips[(part.ref, pad)])
    monkeypatch.setattr(geometry, "pin_outward_unit", lambda part, pad, cat: outs[(part.ref, pad)])
    monkeypatch.setattr(ogl, "_netlist", lambda sch: None)          # no kicad-cli in the unit
    return {"U1": _Part("U1"), "U2": _Part("U2")}


def _labels(sch):
    text = sch.read_text()
    return (len(re.findall(r'\(label "BUS0"', text)),
            len(re.findall(r'\(global_label "BUS0"', text)))


def test_a_costly_promotion_gives_way_to_a_new_flag_and_the_label_stays(tmp_path, monkeypatch):
    parts = _fake_pins(monkeypatch)
    sch = _cramped(tmp_path)
    rep = ogl.promote_one_label_per_net(sch, {"BUS0": "bidirectional"}, circuit=_Circuit(),
                                        parts=parts, catalog=object())
    assert rep["promoted"] == ["BUS0"] and rep["added"] == ["BUS0"]
    assert rep["kept_labels"] == ["BUS0"] and rep["costly"] == []
    assert _labels(sch) == (1, 1), sch.read_text()
    assert rep["candidates"] and rep["candidates"][0]["net"] == "BUS0"


def test_off_the_cramped_promotion_ships_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(ogl, "NEW_FLAG_WHEN_COSTLY", False)
    parts = _fake_pins(monkeypatch)
    sch = _cramped(tmp_path)
    rep = ogl.promote_one_label_per_net(sch, {"BUS0": "bidirectional"}, circuit=_Circuit(),
                                        parts=parts, catalog=object())
    assert rep["promoted"] == ["BUS0"] and rep["added"] == [] and rep["kept_labels"] == []
    assert [c["net"] for c in rep["costly"]] == ["BUS0"]
    assert _labels(sch) == (0, 1)


def test_a_free_promotion_is_still_taken_over_a_new_flag(tmp_path, monkeypatch):
    """Byte-identical to before for a net whose label can carry the hex."""
    parts = _fake_pins(monkeypatch)
    blocks = [*_wires(OWN), emit_label("BUS0", OWN[0], _U.format(100), justify="right",
                                       rotation_deg=180)]
    sch = _sheet(tmp_path, *blocks)
    rep = ogl.promote_one_label_per_net(sch, {"BUS0": "bidirectional"}, circuit=_Circuit(),
                                        parts=parts, catalog=object())
    assert rep["promoted"] == ["BUS0"] and rep["added"] == [] and rep["kept_labels"] == []
    assert _labels(sch) == (0, 1) and rep["candidates"] == []


def test_the_lever_ships_on():
    assert ogl.NEW_FLAG_WHEN_COSTLY is True


def test_the_report_on_a_real_build_is_consistent(tmp_path):
    from kicad_mcp.tools.authoring import build_project
    spec = json.loads((REF / "flasher_astable" / "spec.json").read_text())
    res = build_project(spec, str(tmp_path), project_name="flasher_astable", place_board=False,
                        sheet_layout="search")                      # #366: the flag pass is its
    rep = res["one_global_label"]
    assert set(rep["kept_labels"]) <= set(rep["added"]) <= set(rep["promoted"])


def test_the_restub_reaches_a_plain_label_of_a_promoted_net():
    """lt3045: the PG promotion's whole cost was the GND glyph it widened onto; the free
    flag left that glyph on PGFB's PLAIN label, which the SR-2135 restub did not look at."""
    from kicad_mcp.authoring.sch.promoted_glyph_restub import _stuck

    text = ('\t(label "PGFB"\n\t\t(at 134.62 121.92 0)\n'
            "\t\t(effects (font (size 1.27 1.27)) (justify left))\n"
            '\t\t(uuid "L-plain")\n\t)\n'
            '\t(global_label "PG"\n\t\t(shape input)\n\t\t(at 1 2 0)\n'
            '\t\t(uuid "L-global")\n\t)\n')

    def score(_text):
        hit = {"kind": "power_glyph_on_label", "tier": "LETHAL", "items": ["S-gnd", "L-plain"]}
        return [{"violations": {"LETHAL": [hit]}}]

    assert _stuck(text, {"PGFB"}, score) == ["S-gnd"]
    assert _stuck(text, {"PG"}, score) == []
