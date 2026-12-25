"""#717: a pad's mask coat, taken away whole by the pad's own opening, was drawn all
the same. openEMS gives such a solid no cell and lists it as unused, and the antenna
gate refused the board as a bad rig. No solver: the exported model is looked at."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest
from silkrein.core.analysis.tline import SolderMask
from silkrein.em.openems.antenna_gate import _dropped_copper
from silkrein.em.openems.export import export_to_csxcad
from silkrein.em.openems.gate_run import refused_on
from silkrein.em.openems.health import parse_engine_log
from silkrein.em.openems.ifa_geometry import emit_ifa_board
from silkrein.em.openems.primitive_cover import Pile, drawn

from tests._csx_recorder import install
from tests.test_fdtd_solder_mask_3305 import _ifa_result

MASK = SolderMask(0.01524, 3.8, 0.03048)
#: The land pattern PR 654 put behind the port of its three boards, one signal pad and
#: a ground pad, over the counterpoise and away from other top copper.
PAD = ('\t(footprint "t:launch" (layer "F.Cu") (uuid "0717-{ref}") (at {x} {y})\n'
       '\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.Fab"))\n'
       '\t\t(pad "1" smd {shape} (at 0 0) (size {w} {h}) (layers "F.Cu" "F.Mask")'
       '{extra} (net {net}))\n\t)\n')


@pytest.fixture
def export(tmp_path, monkeypatch):
    install(monkeypatch)

    def run(*pads, lossy=True):
        path = Path(emit_ifa_board(_ifa_result(MASK), tmp_path / "ifa.kicad_pcb")["path"])
        text = path.read_text().rstrip()
        assert text.endswith(")")
        path.write_text(text[:-1] + "".join(pads) + ")\n")
        return export_to_csxcad(
            path, draw_pads=True, honor_copper_keepouts=True, loss_tangent="stackup",
            copper_conductivity_s_per_m=5.8e7 if lossy else None)
    return run


def _pad(ref, x, y, w=1.0, h=1.0, *, shape="rect", extra="", net='2 "GND"'):
    return PAD.format(ref=ref, x=x, y=y, w=w, h=h, shape=shape, extra=extra, net=net)


def _empty(model) -> list[str]:
    """The solids that lie wholly under higher ones, mask by mask."""
    raw = [p for p in model.csx.prims if p["shape"] != "box"]
    solids = drawn(model.csx)
    pile = Pile(solids)
    return [r["name"] for r, s in zip(raw, solids, strict=True)
            if r["name"].startswith("mask_") and pile.over(s)]


def _count(model) -> Counter:
    return Counter(p["name"] for p in model.csx.prims)


@pytest.mark.parametrize("lossy, coat", [(True, "mask_F_Cu_copper_a"),
                                         (False, "mask_F_Cu_copper_b")])
@pytest.mark.parametrize("shape", ["rect", "roundrect"])
def test_an_opened_pad_leaves_no_empty_coat(export, lossy, coat, shape):
    extra = " (roundrect_rratio 0.25)" if shape == "roundrect" else ""
    bare = export(lossy=lossy)
    model = export(_pad("J1", 10, 8, shape=shape, extra=extra), _pad("J2", 14, 8), lossy=lossy)
    assert model.summary["pads_drawn"] == bare.summary["pads_drawn"] + 2
    assert _empty(model) == []
    assert _count(model)[coat] == _count(bare)[coat]           # neither pad has a coat
    before, after = (m.summary["solder_mask"]["coats_not_drawn"]["F.Cu"] for m in (bare, model))
    assert after == before + 2
    assert model.summary["solder_mask"]["openings_carved"]["F.Mask"] >= 2
    assert _count(model)["mask_F_Cu_opening"] >= 2             # the openings are still there
    # the pads' copper and its mesh lines do not change with it
    assert {9.5, 10.5, 13.5, 14.5} <= {round(x, 6) for x in model.metal_edges_x}


def test_a_pad_the_mask_overlaps_keeps_its_coat(export):
    """Mask-defined: the opening is smaller than the copper, so a rim stays coated."""
    model = export(_pad("J1", 10, 8, extra=" (solder_mask_margin -0.2)"))
    assert _empty(model) == []
    assert _count(model)["mask_F_Cu_copper_a"] == _count(export())["mask_F_Cu_copper_a"] + 1


def test_an_opening_inside_another_is_not_drawn_twice(export):
    one = export(_pad("J1", 10, 8, 2.0, 2.0))
    two = export(_pad("J1", 10, 8, 2.0, 2.0), _pad("J2", 10, 8, 0.6, 0.6))
    assert _count(two)["mask_F_Cu_opening"] == _count(one)["mask_F_Cu_opening"]


# --- what the engine could still find no cell for ----------------------------------

def _log(*props) -> str:
    return "".join(f"Unused primitive (type: LinPoly) detected in property: {p}!\n"
                   for p in props)


def test_mask_detail_is_no_lost_copper(tmp_path):
    health = parse_engine_log(_log("mask_F_Cu_copper_a", "mask_B_Cu_opening"))
    assert health["dropped_primitives"] == []
    assert health["dropped_mask"] == ["mask_B_Cu_opening (LinPoly)",
                                      "mask_F_Cu_copper_a (LinPoly)"]
    reasons, notes = _dropped_copper(health, tmp_path / "none", "AE1", matched=False)
    assert reasons == [] and len(notes) == 1
    assert "mask_F_Cu_copper_a" in notes[0] and "copper under it is" in notes[0]


@pytest.mark.parametrize("prop", [
    "metal_RF_ANT", "metal_mask_F_Cu_copper_a", "mask_F_Cu_laminate_a", "mask_F_Cu_laminate_b"])
def test_lost_copper_and_a_lost_laminate_coat_still_refuse(tmp_path, prop):
    health = parse_engine_log(_log(prop, "mask_F_Cu_opening"))
    assert health["dropped_primitives"] == [f"{prop} (LinPoly)"]
    reasons, _notes = _dropped_copper(health, tmp_path / "none", "AE1", matched=False)
    assert refused_on(reasons) == "rig"


def test_the_names_are_the_ones_the_export_gives(export):
    from silkrein.em.openems.health import MASK_DETAIL_RE
    names = {n for n in _count(export(_pad("J1", 10, 8))) if n.startswith("mask_")}
    detail = {n for n in names if MASK_DETAIL_RE.fullmatch(n)}
    assert detail == {n for n in names if not re.search("laminate", n)} and detail < names
