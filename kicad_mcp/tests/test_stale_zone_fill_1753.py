"""SR-1753: a stripped board kept its stale zone fills, and kicad-cli's refill-and-save
then re-netted the router's vias into the pour's net. On solar_charger routed by KRT
that was 43 vias, 164 shorts and 57 unconnected; with the fills dropped it was
6 and 8. The measured record is ``design/router_bench/2026-09-28-1753-stale-fill.md``.

Pinned here:
* ``strip_tracks_and_vias`` drops zone fills by default and keeps the zones;
* ``drc.via_nets`` / ``renetted_vias`` see a re-net, whichever net form a file uses;
* ``run_refill_zones`` reports one (the kicad-cli run is faked)."""
from __future__ import annotations

import warnings
from contextlib import contextmanager
from pathlib import Path

import pytest

from kicad_mcp import drc
from kicad_mcp.autorouter.tools import strip_tracks_and_vias
from kicad_mcp.cli import CliResult

BOARD = """(kicad_pcb
\t(version 20241229)
\t(net 0 "")
\t(net 1 "GND")
\t(net 2 "+3V0")
\t(segment
\t\t(start 1 1)
\t\t(end 2 2)
\t\t(width 0.2)
\t\t(layer "F.Cu")
\t\t(net 2)
\t)
\t(via
\t\t(at 2 2)
\t\t(size 0.45)
\t\t(drill 0.3)
\t\t(layers "F.Cu" "B.Cu")
\t\t(net 2)
\t\t(uuid "v-1")
\t)
\t(zone
\t\t(net 1)
\t\t(net_name "GND")
\t\t(layer "In1.Cu")
\t\t(polygon
\t\t\t(pts
\t\t\t\t(xy 0 0) (xy 5 0) (xy 5 5)
\t\t\t)
\t\t)
\t\t(filled_polygon
\t\t\t(layer "In1.Cu")
\t\t\t(pts
\t\t\t\t(xy 0 0) (xy 5 0) (xy 5 5)
\t\t\t)
\t\t)
\t)
)
"""


def test_strip_drops_stale_fills_and_keeps_the_zone(tmp_path):
    src = tmp_path / "in.kicad_pcb"
    src.write_text(BOARD)
    res = strip_tracks_and_vias(src, tmp_path / "out.kicad_pcb")
    out = (tmp_path / "out.kicad_pcb").read_text()
    assert res["removed"] == {"segment": 1, "via": 1, "arc": 0, "filled_polygon": 1}
    assert "(filled_polygon" not in out and "(segment" not in out and "\t(via" not in out
    assert "(zone" in out and '(net_name "GND")' in out and "(polygon" in out
    assert out.count("(") == out.count(")")


def test_strip_can_keep_fills_on_request(tmp_path):
    src = tmp_path / "in.kicad_pcb"
    src.write_text(BOARD)
    res = strip_tracks_and_vias(src, tmp_path / "out.kicad_pcb", drop_zone_fills=False)
    assert res["removed"]["filled_polygon"] == 0
    assert "(filled_polygon" in (tmp_path / "out.kicad_pcb").read_text()


def test_via_nets_reads_both_net_forms(tmp_path):
    coded = tmp_path / "coded.kicad_pcb"
    coded.write_text(BOARD)                                   # KRT's (net 2)
    named = tmp_path / "named.kicad_pcb"
    named.write_text(BOARD.replace('(net 2)\n\t\t(uuid "v-1")',
                                   '(net "GND")\n\t\t(uuid "v-1")'))   # KiCad's (net "GND")
    assert drc.via_nets(coded) == {"v-1": "+3V0"}
    assert drc.via_nets(named) == {"v-1": "GND"}
    assert drc.renetted_vias(drc.via_nets(coded), drc.via_nets(named)) == \
        [{"via": "v-1", "before": "+3V0", "after": "GND"}]
    assert drc.renetted_vias(drc.via_nets(coded), drc.via_nets(coded)) == []
    assert drc.via_nets(tmp_path / "missing.kicad_pcb") == {}


def test_run_refill_zones_reports_a_renet(tmp_path, monkeypatch):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)

    class _Cli:
        def _refill_zones_raw(self, p):
            # what kicad-cli did to solar: the via now carries the pour's net
            Path(p).write_text(BOARD.replace('(net 2)\n\t\t(uuid "v-1")',
                                             '(net "GND")\n\t\t(uuid "v-1")'))
            return CliResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(drc, "board_design_rules", _no_rules)
    with pytest.warns(UserWarning, match="CHANGED the net of 1 via"):
        res = drc.run_refill_zones(pcb, cli=_Cli(), allow_builtin_rules=True)
    assert res.renetted_vias == [{"via": "v-1", "before": "+3V0", "after": "GND"}]
    assert res.to_dict()["renetted_vias"] == res.renetted_vias


def test_run_refill_zones_clean_refill_reports_an_empty_list(tmp_path, monkeypatch):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)

    class _Cli:
        def _refill_zones_raw(self, p):
            return CliResult(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(drc, "board_design_rules", _no_rules)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        res = drc.run_refill_zones(pcb, cli=_Cli(), allow_builtin_rules=True)
    assert res.renetted_vias == []


class _Rules:
    def to_dict(self):
        return {}



@contextmanager
def _no_rules(*a, **k):
    yield _Rules()
