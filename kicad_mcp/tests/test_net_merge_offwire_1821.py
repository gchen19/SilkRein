"""SR-1821 — ``build_project``'s net-merge gate must see two different-net labels
stacked on a point no wire ends at.

kicad-cli bonds them (``multiple_net_names``), but ``_detect_lethal_net_merge``
colours wire components only, so a shipped GPIO2/GPIO25 short (two labels on
two coincident pin tips) reported ``lethal_net_merge: {"total": 0}`` with
``ok: true``. The off-wire pass is called by the emit-block scan only — the
emitter's internal score gates keep the wire-component detector unchanged.

Fixture: ``tps59124/good_placement`` (hand-authored) stacks EN2 on TRIP2 off
any wire; ``kicad-cli sch erc`` reports "Both EN2 and TRIP2 are attached to the
same items". Over all 310 checked-in sheets the off-wire pass flags 3 (all
hand-authored references), each one confirmed by ERC.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

_REF = (Path(__file__).parent / "datasets" / "hand_authored_references"
        / "tps59124" / "good_placement.kicad_sch")


def _offwire(items):
    return [i for i in items if "stacked on one point" in i["description"]]


def test_offwire_label_merge_is_detected():
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    from kicad_mcp.authoring.sch.offwire_merge import _detect_offwire_label_merge

    hits = [v.description for v in _detect_offwire_label_merge(build_pool_from_sch(_REF))]
    assert any("EN2" in d and "TRIP2" in d for d in hits), hits


def test_scan_net_merge_reports_and_refuses(tmp_path):
    from kicad_mcp.authoring.emit_scans import _scan_net_merge

    shutil.copy(_REF, tmp_path / "t.kicad_sch")
    rep = _scan_net_merge(tmp_path, strict_net_merge=False)
    off = _offwire(rep["items"])
    assert off and "EN2" in off[0]["description"], rep
    assert rep["total"] == len(rep["items"])
    with pytest.raises(ValueError, match="NET-MERGE"):
        _scan_net_merge(tmp_path, strict_net_merge=True)

