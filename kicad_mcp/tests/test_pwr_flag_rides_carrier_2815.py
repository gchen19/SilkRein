"""SR-2815 — a PWR_FLAG handed to another glyph's anchor moves with that glyph.

The pierce passes can hand a pierced coincident PWR_FLAG to a same-net carrier
glyph: ``flag_at = <carrier anchor>``, no stub wire. ``power_glyph_avoid_pierce``'s
last-actor descent then relocated the CARRIER and left the flag where it was — on
nothing. tps61235 under ``{label_outward_justify, power_glyph_avoid_pierce}``
shipped with kicad-cli ``pin_not_connected`` (the flag) + ``power_pin_not_driven``
(U1 PGND), each lever alone being clean, and no internal gate priced it.
"""
from __future__ import annotations

import json
import shutil

import pytest

from kicad_mcp.authoring.sch.obstacle_pool import (
    ObstaclePool,
    make_pin_tip_obstacle,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch_gd.ir import PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import flag_riders as fr
from kicad_mcp.authoring.sch_gd.verification.flag_attach import (
    detached_power_flags,
    detached_power_flags_in_pool,
)
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

_PAIR = {"label_outward_justify": True, "power_glyph_avoid_pierce": True}
_BOX = dict.fromkeys((0, 90, 180, 270), (0.0, 0.0, 1.0, 1.0))


# --- the rider bookkeeping ---------------------------------------------------

def _sym(at, sym_at=None, net="GND", **kw):
    return PowerSym(at=at, net=net, rotation=0.0, sym_at=sym_at,
                    stub=[at, sym_at] if sym_at else [], **kw)


def test_a_stubless_flag_on_the_carriers_anchor_is_its_rider():
    carrier = _sym((10.0, 10.0), (10.0, 12.54))
    holder = _sym((30.0, 10.0), (30.0, 12.54), flag_at=(10.0, 12.54),
                  flag_stub=[(10.0, 12.54)])
    own_stub = _sym((50.0, 10.0), flag_at=(10.0, 12.54),
                    flag_stub=[(50.0, 10.0), (10.0, 12.54)])     # drawn on a wire
    elsewhere = _sym((70.0, 10.0), flag_at=(72.54, 10.0), flag_stub=[(72.54, 10.0)])
    foreign = _sym((90.0, 10.0), net="+5V", flag_at=(10.0, 12.54),
                   flag_stub=[(10.0, 12.54)])
    syms = [carrier, holder, own_stub, elsewhere, foreign]
    riders = fr.flag_riders(syms, carrier)
    assert [q for q, _fa, _fs in riders] == [holder]

    fr.carry(riders, (12.54, 15.08))
    assert holder.flag_at == (12.54, 15.08) and holder.flag_stub == [(12.54, 15.08)]
    fr.carry(riders, None)                       # a trial put back
    assert holder.flag_at == (10.0, 12.54) and holder.flag_stub == [(10.0, 12.54)]
    assert own_stub.flag_at == (10.0, 12.54) and len(own_stub.flag_stub) == 2


# --- the in-process connectivity check --------------------------------------

def _flag(at, n="f"):
    return [make_power_symbol_obstacle(uuid=n, net_name="GND", anchor=at, rotation_deg=0,
                                       bbox_at_rotation=_BOX, lib_id="power:PWR_FLAG"),
            make_pin_tip_obstacle(uuid=f"{n}/pwrpin", ref="#PWR_GND", pin_number="1",
                                  tip=at)]


def _pool(*obs, junctions=()):
    pool = ObstaclePool()
    for ob in obs:
        pool.add(ob)
    pool.junctions.update(junctions)
    return pool


def _wire(n, a, b):
    return make_wire_obstacle(uuid=f"w{n}", net_name="", start=a, end=b)


def test_a_flag_on_bare_paper_is_detached_even_with_its_junction_dot():
    pool = _pool(*_flag((10.0, 10.0)), _wire(1, (20.0, 10.0), (30.0, 10.0)),
                 junctions=[(10.0, 10.0)])
    assert detached_power_flags_in_pool(pool) == [("GND", (10.0, 10.0))]


@pytest.mark.parametrize("what", ["wire_end", "pin", "junction_on_wire"])
def test_a_flag_on_a_wire_end_a_pin_or_a_junctioned_wire_is_attached(what):
    """The wire goes somewhere: one that ends on bare paper attaches nothing (SR-3076)."""
    at = (10.0, 10.0)
    pin = make_pin_tip_obstacle(uuid="p", ref="U1", pin_number="2", tip=(20.0, 10.0))
    if what == "wire_end":
        extra, j = [_wire(1, at, (20.0, 10.0)), pin], ()
    elif what == "pin":
        extra, j = [make_pin_tip_obstacle(uuid="t", ref="U1", pin_number="1", tip=at)], ()
    else:
        extra, j = [_wire(1, (0.0, 10.0), (20.0, 10.0)), pin], [at]
    assert detached_power_flags_in_pool(_pool(*_flag(at), *extra, junctions=j)) == []


def test_a_flag_alone_on_a_wire_interior_is_detached():
    """kicad-cli does not bond a lone pin tip to a wire's interior (SR-1793, SR-2375)."""
    pool = _pool(*_flag((10.0, 10.0)), _wire(1, (0.0, 10.0), (20.0, 10.0)))
    assert detached_power_flags_in_pool(pool) == [("GND", (10.0, 10.0))]


# --- the sheet the issue was found on ---------------------------------------

@pytest.fixture(scope="module")
def pair_sheet():
    from kicad_mcp.authoring.sch_gd.verification.golden import emit_fixed
    return emit_fixed("tps61235", _PAIR)


def test_tps61235_forced_pair_keeps_its_gnd_flag_attached(pair_sheet):
    assert detached_power_flags(pair_sheet) == []


def test_tps61235_forced_pair_is_erc_clean_and_gnd_is_driven(pair_sheet, tmp_path):
    """The ground truth: no error-severity ERC violation. ``power_pin_not_driven``
    on U1's PGND is how KiCad says the GND flag is not on GND — the flag is that
    net's only ``power_out`` pin."""
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not available")
    from kicad_mcp.cli import KiCadCli
    sch = tmp_path / "tps61235.kicad_sch"
    sch.write_text(pair_sheet)
    KiCadCli().erc(sch, tmp_path / "erc.json")
    report = json.loads((tmp_path / "erc.json").read_text())
    errors = [(v["type"], [i["description"] for i in v["items"]])
              for sheet in report.get("sheets", []) for v in sheet.get("violations", [])
              if v.get("severity") == "error"]
    assert errors == []


def test_without_the_carry_the_same_build_detaches_the_flag(monkeypatch):
    """The check above bites: with the carry off (the pre-SR-2815 descent) this build
    leaves the GND flag on nothing, and the in-process check says so.

    SR-2820's stub sort key re-stubs this pair's glyphs differently, and the carrier
    is then no longer relocated with a flag on its anchor (measured: nothing is
    detached with the carry off). The control needs the build that reaches the
    carry, so the key is neutralised here too."""
    from kicad_mcp.authoring.sch_gd import serialize_glyphs as sg
    from kicad_mcp.authoring.sch_gd.verification import emit_cache
    from kicad_mcp.authoring.sch_gd.verification.golden import emit_fixed
    monkeypatch.setattr(fr, "carry", lambda riders, sym: None)
    monkeypatch.setattr(sg, "_stub_retraces", lambda path, live_ow: 0)
    emit_cache.clear()
    try:
        left = detached_power_flags(emit_fixed("tps61235", _PAIR))
    finally:
        emit_cache.clear()
    assert [net for net, _at in left] == ["GND"]
