"""#832 with #798 — the component-hole rules a JLCPCB build writes are the build's own.

They are written after the routing rules, into the same ``.kicad_dru``. A rebuild in the
same directory must know them: take them out when the profile no longer asks, never
report them as the user's, and leave a user's rule beside them alone.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
from silkrein.core.authoring.dru_build_rules import rule_names

from kicad_mcp.authoring import project_builder as pb

_MINE = '(rule "mine"\n\t(constraint clearance (min 0.3mm)))\n'
_RIGID = {"pad_annular_ring", "pad_hole_to_track"}
#: profile -> the component-hole rules its build writes; the HDI one has all three
_WRITES = {"jlcpcb_2layer": _RIGID, "jlcpcb_hdi_6layer": {*_RIGID, "pad_hole_to_hole"}}
_HOLE_RULES = _WRITES["jlcpcb_hdi_6layer"]


def _spec(fab: str) -> dict:
    parts = [{"ref": r, "value": "V", "footprint": "PinHeader_1x08",
              "symbol": "Connector_Generic:Conn_01x08", "at_mm": [x, 50], "pcb_at_mm": [x, 50]}
             for r, x in (("J1", 100), ("J2", 130))]
    return {"parts": parts,
            "nets": [{"name": n, "nodes": [["J1", str(i)], ["J2", str(i)]]}
                     for i, n in enumerate("AB", 1)],
            "board": copy.deepcopy({"layers": 4 if "hdi" in fab else 2, "fab_profile": fab,
                                    "size_mm": [60, 60],
                                    "origin_mm": [80, 20]})}


def _build(spec: dict, out: Path) -> tuple[dict, Path]:
    result = pb.build_project(copy.deepcopy(spec), out, project_name="t", schematic=False)
    assert result["ok"], result
    return result, out / "t.kicad_dru"


def _about_rules(result: dict) -> list[str]:
    return [w for w in result.get("warnings") or [] if "kicad_dru" in w]


@pytest.mark.parametrize("fab", _WRITES)
def test_a_rebuild_on_another_profile_takes_them_out(tmp_path, fab):
    _first, dru = _build(_spec(fab), tmp_path)
    assert set(rule_names(dru.read_text())) >= _WRITES[fab]

    again, dru = _build(_spec(fab), tmp_path)
    assert set(rule_names(dru.read_text())) >= _WRITES[fab]
    assert _about_rules(again) == []

    other, dru = _build(_spec("generic_2layer"), tmp_path)
    _fresh, fresh_dru = _build(_spec("generic_2layer"), tmp_path / "fresh")
    assert dru.exists() == fresh_dru.exists()       # as in a new directory
    left = set(rule_names(dru.read_text())) if dru.exists() else set()
    assert not _HOLE_RULES & left
    assert _about_rules(other) == []


@pytest.mark.parametrize("fab", _WRITES)
def test_a_users_rule_beside_them_is_kept(tmp_path, fab):
    _first, dru = _build(_spec(fab), tmp_path)
    dru.write_text(dru.read_text() + _MINE)

    _again, dru = _build(_spec(fab), tmp_path)
    assert {"mine", *_WRITES[fab]} <= set(rule_names(dru.read_text()))
    assert _MINE in dru.read_text()

    _other, dru = _build(_spec("generic_2layer"), tmp_path)
    assert "mine" in rule_names(dru.read_text())
    assert not _HOLE_RULES & set(rule_names(dru.read_text()))


@pytest.mark.parametrize("first, then, ring", [("jlcpcb_2layer", "jlcpcb_hdi_6layer", "0.15"),
                                               ("jlcpcb_hdi_6layer", "jlcpcb_2layer", "0.18")])
def test_a_rebuild_between_hdi_and_rigid_is_as_in_a_new_directory(tmp_path, first, then, ring):
    _build(_spec(first), tmp_path)
    again, dru = _build(_spec(then), tmp_path)
    _new, fresh = _build(_spec(then), tmp_path / "fresh")
    assert dru.read_text() == fresh.read_text()
    assert f"annular_width (min {ring}mm)" in dru.read_text()
    assert _about_rules(again) == []
