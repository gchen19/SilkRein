"""#100 — the antenna keep-out lets its own feed in, and the DRU rule keeps the rest out.

KiCad 10.0.4 on holds a keep-out zone's ``(tracks not_allowed)`` against every
net: on the asset tag the RF_ANT feed (17, 9.9) -> (17, 8.2) reaches 0.25 mm into
the area and DRC reports it, where 10.0.0 did not. So when a track of an excused
net enters, the zone allows tracks and the ``.kicad_dru`` rule, which excuses only
the antenna's signal nets, still disallows every other net's. Pure file checks:
the DRC verdict itself is ``test_antenna_keepout_stale_fill_3224``.
"""
from __future__ import annotations

import re
import shutil

import pytest

from kicad_mcp.authoring.antenna_keepout import generate_antenna_keepout

from .test_antenna_rules import ASSET_TAG

pytestmark = pytest.mark.skipif(not ASSET_TAG.exists(), reason="asset tag board absent")


def _run(tmp_path, **kw) -> tuple[dict, str, str]:
    work = tmp_path / "tag.kicad_pcb"
    shutil.copy(ASSET_TAG, work)
    for ext in (".kicad_dru", ".kicad_pro"):
        if ASSET_TAG.with_suffix(ext).exists():
            shutil.copy(ASSET_TAG.with_suffix(ext), work.with_suffix(ext))
    out = generate_antenna_keepout(work, antenna_ref="E1", out_pcb=tmp_path / "o.kicad_pcb",
                                   verify=False, drc=False, refill=False, **kw)
    assert out["ok"], out
    pcb = (tmp_path / "o.kicad_pcb").read_text()
    i = pcb.index('(name "ANTENNA_KEEPOUT")')
    zone = pcb[i:pcb.index("(polygon", i)]
    return out, zone, (tmp_path / "o.kicad_dru").read_text()


def test_an_entering_feed_opens_the_zone_and_the_rule_still_bars_the_rest(tmp_path):
    out, zone, dru = _run(tmp_path)
    assert out["allow_nets"] == ["RF_ANT"]
    assert "(tracks allowed)" in zone and "(vias not_allowed)" in zone
    assert "(copperpour not_allowed)" in zone
    assert out["flags"]["tracks"] == "allowed"
    assert any("['RF_ANT'] enter the area" in w for w in out["warnings"])
    rule = dru[dru.index('(rule "ko_ANTENNA_KEEPOUT"'):]
    rule = rule[:rule.find("(rule ", 1)] if "(rule " in rule[1:] else rule
    assert "A.NetName != 'RF_ANT'" in rule
    assert re.search(r"\(constraint disallow [^)]*\btrack\b", rule), rule


def test_an_explicit_not_allowed_is_kept(tmp_path):
    out, zone, _dru = _run(tmp_path, tracks="not_allowed")
    assert "(tracks not_allowed)" in zone
    assert not any("enter the area" in w for w in out["warnings"])


def test_without_the_dru_the_zone_keeps_tracks_out(tmp_path):
    work = tmp_path / "tag.kicad_pcb"
    shutil.copy(ASSET_TAG, work)
    out = generate_antenna_keepout(work, antenna_ref="E1", out_pcb=tmp_path / "o.kicad_pcb",
                                   write_dru=False, verify=False, drc=False, refill=False)
    assert out["ok"], out
    assert out["flags"]["tracks"] == "not_allowed"
