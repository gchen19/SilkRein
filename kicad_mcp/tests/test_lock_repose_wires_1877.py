"""SR-1877 — a lock re-pose must not leave a wire on a body or a foreign pin.

``build_project`` into a directory that already holds a schematic keeps the
parts where they are (the lock contract): the pipeline lays the sheet out
freely, then each preserved part is moved back and its wire ENDPOINTS are
dragged with it. The run between the endpoints was routed for the old position.

On the 2-resistor divider rebuilt with R3 added, the dragged VOUT run came to
rest on R1.1's pin tip and ran down through R1's body: VIN and VOUT one net in
KiCad's netlist, ERC-clean, ``lethal_net_merge`` 0, ``ok: true``. The SR-1868
netlist-partition gate found it on its first run.
"""
from __future__ import annotations

import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project

pytestmark = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_DIVIDER = {
    # the seeds matter: they are what puts R3 one column right of R1 on the rebuild
    "parts": [{"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
              {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [100, 52]}],
    "nets": [{"name": "VIN", "nodes": [["R1", "1"]]},
             {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
             {"name": "GND", "nodes": [["R2", "2"]]}],
}
_EXTENDED = {
    "parts": [*_DIVIDER["parts"], {"ref": "R3", "value": "5k", "footprint": "0603"}],
    "nets": [{"name": "VIN", "nodes": [["R1", "1"]]},
             {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"], ["R3", "1"]]},
             {"name": "GND", "nodes": [["R2", "2"], ["R3", "2"]]}],
}


def _partition(sch: Path) -> set[frozenset]:
    xml = sch.with_suffix(".net.xml")
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml",
                    "-o", str(xml), str(sch)], check=True, capture_output=True, timeout=120)
    return {frozenset((n.get("ref"), n.get("pin")) for n in net.findall("node"))
            for net in ET.parse(xml).findall(".//net")}


def _wanted(spec: dict) -> set[frozenset]:
    return {frozenset((r, p) for r, p in n["nodes"]) for n in spec["nets"]}


def test_incremental_rebuild_ships_the_netlist_its_spec_declares(tmp_path: Path):
    build_project(_DIVIDER, tmp_path, project_name="divider", sheet_layout="search")
    sch = tmp_path / "divider.kicad_sch"
    assert _partition(sch) == _wanted(_DIVIDER)               # the first build is sound
    res = build_project(_EXTENDED, tmp_path, project_name="divider", strict_net_merge=False,
                        sheet_layout="search")
    assert res["preserved_refs"] == ["R1", "R2"]              # the lock path really ran
    assert _partition(sch) == _wanted(_EXTENDED)


def test_the_repair_only_runs_when_a_pin_moved_a_part(tmp_path: Path, monkeypatch):
    """No lock, or a lock nothing departed from, must not reach the reroute —
    that is what keeps every non-incremental emit byte-identical."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry import wire_cleanup
    calls = []
    real = wire_cleanup.reroute_dirty_hops
    monkeypatch.setattr(wire_cleanup, "reroute_dirty_hops",
                        lambda *a, **k: calls.append(1) or real(*a, **k))
    from kicad_mcp.authoring.sch import gd_bridge

    class _Res:
        parts, catalog, geometry = {}, None, None
    assert gd_bridge._gd_repair_reposed_wires(_Res(), None, []) == 0
    assert calls == []
