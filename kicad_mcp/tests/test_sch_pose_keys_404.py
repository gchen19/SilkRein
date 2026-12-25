"""#404 — the schematic-only pose keys ``sch_at_mm`` / ``sch_rotation_deg``.

``at_mm`` / ``rotation_deg`` pose the symbol AND place the footprint wherever
``pcb_at_mm`` / ``pcb_rotation_deg`` are absent. The ``sch_*`` keys pose only the
symbol (``silkrein.core.authoring.sch.pose``):

* parsed and checked — a value that cannot be used is ``pose_invalid``;
* on the sheet they are read exactly as the legacy keys would be (same sheet);
* the board never reads them (same board as the spec without them);
* they are in the schematic reuse key and the lock's recorded poses; a
  ``pcb_at_mm`` change still is not;
* ``schematic_to_spec(pose_keys="sch")`` writes them (opt-in).
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core.authoring.sch.pose import parse_sch_pose, schematic_pose, schematic_view
from silkrein.core.sch_build_error import SchematicBuildError
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring import lockfile

from kicad_mcp.authoring.project_builder import build_project

_DATA = Path(__file__).parent / "data" / "build_latency_3260"
_KICAD = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")

#: inside the rc_filter's 30 x 20 mm board, one per part
_PCB = [[5.0, 6.0], [12.0, 6.0], [19.0, 6.0], [25.0, 14.0]]
#: schematic poses, spread over the sheet
_SCH = [[50.8, 76.2], [88.9, 63.5], [114.3, 76.2], [152.4, 76.2]]
_ROT = [0, 90, 270, 180]


def _spec() -> dict:
    return json.loads((_DATA / "rc_filter_masked.json").read_text())["spec"]


def _build(spec, out, **kw) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_project(copy.deepcopy(spec), out_dir=out, project_name="t",
                             preserve_edits=False, **kw)


def _bytes(out: Path, suffix: str) -> bytes:
    return (out / f"t{suffix}").read_bytes()


# -- parsing ----------------------------------------------------------------------------

def _part(**kw) -> dict:
    return {"ref": "R1", "value": "1k", "footprint": "0805", **kw}


def _one(**kw):
    return parse_spec({"parts": [_part(**kw)], "nets": []}, strict=False).parts[0]


def test_the_keys_are_parsed_and_the_legacy_fields_are_left_alone():
    p = _one(at_mm=[1, 2], rotation_deg=180, sch_at_mm=[10, 20], sch_rotation_deg=90)
    assert (p.at_mm, p.rotation_deg) == ((1.0, 2.0), 180.0)        # the board's
    assert (p.sch_at_mm, p.sch_rotation_deg, p.sch_rotation_keyed) == ((10.0, 20.0), 90.0, True)
    assert schematic_pose(p) == ((10.0, 20.0), 90.0)


def test_without_the_keys_nothing_changes():
    p = _one(at_mm=[1, 2], rotation_deg=180)
    assert (p.sch_at_mm, p.sch_rotation_deg, p.sch_rotation_keyed) == (None, 180.0, False)
    assert schematic_pose(p) == ((1.0, 2.0), 180.0)
    q = _one()
    assert (q.sch_at_mm, q.sch_rotation_deg, q.sch_rotation_keyed) == (None, None, False)
    assert schematic_pose(q) == ((100.0, 50.0), 0.0)


@pytest.mark.parametrize("bad", [
    {"sch_at_mm": [1.0]}, {"sch_at_mm": "10,20"}, {"sch_at_mm": ["a", 2]},
    {"sch_at_mm": [float("nan"), 2]}, {"sch_at_mm": [True, 2]},
    {"sch_rotation_deg": 45}, {"sch_rotation_deg": "90"}, {"sch_rotation_deg": float("inf")},
])
def test_a_value_that_cannot_be_used_is_pose_invalid(bad):
    with pytest.raises(SchematicBuildError) as e:
        _one(**bad)
    assert e.value.code == "pose_invalid"
    assert e.value.parts == ("R1",)
    assert e.value.detail["key"] == next(iter(bad))
    assert isinstance(e.value, ValueError)                 # old ``except ValueError`` holds


def test_null_means_absent():
    assert parse_sch_pose({"sch_at_mm": None, "sch_rotation_deg": None}, "R1") == (None, None)


# -- the schematic view -----------------------------------------------------------------

def test_the_view_is_the_same_object_without_the_keys():
    spec = _spec()
    assert schematic_view(spec) is spec
    assert schematic_view(None) is None


def test_the_view_swaps_the_keys_in_and_is_idempotent():
    spec = _spec()
    spec["parts"][1].update(at_mm=[1, 2], sch_at_mm=[10, 20], sch_rotation_deg=90)
    view = schematic_view(spec)
    assert view is not spec and spec["parts"][1]["at_mm"] == [1, 2]    # input untouched
    assert view["parts"][1]["at_mm"] == [10, 20]
    assert view["parts"][1]["rotation_deg"] == 90
    assert view["parts"][1]["sch_at_mm"] == [10, 20]                   # still there
    assert view["parts"][0] is spec["parts"][0]
    assert schematic_view(view) is view


def test_the_lock_records_the_schematic_pose():
    legacy = SimpleNamespace(ref="R1", at_mm=(1.0, 2.0), rotation_deg=0.0,
                             sch_rotation_deg=None)
    keyed = SimpleNamespace(ref="R1", at_mm=(1.0, 2.0), rotation_deg=0.0,
                            sch_rotation_deg=90.0, sch_at_mm=(10.0, 20.0),
                            sch_rotation_keyed=True)
    assert lockfile.spec_pose_keys([legacy]) == {"R1": "1.0000/2.0000/0.0"}
    assert lockfile.spec_pose_keys([keyed]) == {"R1": "10.0000/20.0000/90.0!"}


def test_the_board_does_not_follow_a_schematic_key_change():
    from silkrein.authoring.authoring.spec_pose_note import board_follows
    parts = parse_spec({"parts": [
        _part(ref="R1", sch_at_mm=[1, 2], sch_rotation_deg=90),     # board untouched
        _part(ref="R2", sch_at_mm=[1, 2]),                           # rotation is shared
        _part(ref="R3", at_mm=[1, 2])], "nets": []}, strict=False).parts
    assert board_follows(["R1", "R2", "R3"], parts) == ["R2", "R3"]


# -- builds -----------------------------------------------------------------------------

def _posed(keys: str) -> dict:
    """rc_filter with every symbol posed through ``keys`` ("legacy" or "sch"), every
    footprint held by ``pcb_*``."""
    spec = _spec()
    for p, sch, rot, pcb in zip(spec["parts"], _SCH, _ROT, _PCB, strict=True):
        p.update(pcb_at_mm=pcb, pcb_rotation_deg=0)
        if keys == "legacy":
            p.update(at_mm=sch, rotation_deg=rot)
        else:
            p.update(sch_at_mm=sch, sch_rotation_deg=rot)
    return spec


@_KICAD
def test_sch_keys_draw_the_sheet_the_legacy_keys_draw(tmp_path):
    _build(_posed("legacy"), tmp_path / "legacy", sheet_layout="search")   # #366: one engine
    _build(_posed("sch"), tmp_path / "sch", sheet_layout="search")
    # #405: the sch_* keys are pins, so the sheets may differ (the legacy keys only
    # seed); the board is the same, and the pinned sheet has every symbol on its pin.
    assert _bytes(tmp_path / "legacy", ".kicad_pcb") == _bytes(tmp_path / "sch", ".kicad_pcb")
    have = lockfile.extract_part_positions(tmp_path / "sch" / "t.kicad_sch")
    for p, sch, rot in zip(_spec()["parts"], _SCH, _ROT, strict=True):
        assert have[p["ref"]] == (tuple(sch), float(rot))


@_KICAD
def test_sch_keys_on_every_part_leave_the_board_byte_identical(tmp_path):
    """Within one engine. Under ``sheet_layout="auto"`` a pinned symbol takes a small sheet from
    the rule layout to the search engine, whose board has the spec's net names (#366)."""
    plain = _spec()
    keyed = _spec()
    for p, sch, rot in zip(keyed["parts"], _SCH, _ROT, strict=True):
        p.update(sch_at_mm=sch, sch_rotation_deg=rot)
    _build(plain, tmp_path / "plain", sheet_layout="search")
    _build(keyed, tmp_path / "keyed", sheet_layout="search")
    assert _bytes(tmp_path / "plain", ".kicad_pcb") == _bytes(tmp_path / "keyed", ".kicad_pcb")
    # and they did reach the sheet
    assert _bytes(tmp_path / "plain", ".kicad_sch") != _bytes(tmp_path / "keyed", ".kicad_sch")


@_KICAD
def test_pinning_a_symbol_changes_the_engine_and_only_the_boards_net_names(tmp_path):
    """#366, LIMITATIONS.md: a rule-drawn sheet gives the board KiCad's names for the nets that
    stay on it; one pinned symbol makes it the search engine's, with the names of the spec."""
    keyed = _spec()
    keyed["parts"][0].update(sch_at_mm=_SCH[0])
    plain = _build(_spec(), tmp_path / "plain")
    pinned = _build(keyed, tmp_path / "keyed")
    assert [r["sheet_layout"]["drawn_by"] for r in (plain, pinned)] == ["rule", "search"]
    boards = [_bytes(tmp_path / d, ".kicad_pcb").decode() for d in ("plain", "keyed")]
    names = [set(re.findall(r'\(net \d+ "([^"]+)"', b)) for b in boards]
    assert names[1] == {n["name"] for n in keyed["nets"]} != names[0]
    bare = [re.sub(r'\((?:net|net_name) [^()]*\)', "", b) for b in boards]
    assert bare[0] == bare[1]


def _how(res: dict) -> str:
    return res["schematic_reuse"]["how"]


@_KICAD
def test_a_sch_key_change_redraws_and_a_pcb_key_change_does_not(tmp_path):
    spec = _posed("sch")
    out = tmp_path / "auto"
    for _ in range(3):
        res = _build(spec, out)
    assert _how(res) == "kept"
    board_moved = copy.deepcopy(spec)
    board_moved["parts"][1]["pcb_at_mm"] = [12.0, 12.0]
    assert _how(_build(board_moved, out)) == "kept"
    symbol_moved = copy.deepcopy(board_moved)
    symbol_moved["parts"][1]["sch_at_mm"] = [88.9, 88.9]
    assert _how(_build(symbol_moved, out)) == "searched"
    symbol_turned = copy.deepcopy(symbol_moved)
    symbol_turned["parts"][1]["sch_rotation_deg"] = 0
    assert _how(_build(symbol_turned, out)) == "searched"


@_KICAD
def test_build_project_refuses_an_unusable_pose(tmp_path):
    spec = _spec()
    spec["parts"][2]["sch_at_mm"] = [1.0, "y"]
    with pytest.raises(SchematicBuildError) as e:
        _build(spec, tmp_path / "bad")
    assert (e.value.code, e.value.parts) == ("pose_invalid", ("C1",))


@_KICAD
def test_schematic_to_spec_writes_the_sch_keys_on_request(tmp_path):
    from silkrein.schematic.authoring.sch_to_spec import sch_to_spec
    _build(_posed("sch"), tmp_path / "b")
    sch = tmp_path / "b" / "t.kicad_sch"
    legacy = sch_to_spec(sch, nets_from="drawing", check=False)["spec"]
    keyed = sch_to_spec(sch, nets_from="drawing", check=False, pose_keys="sch")["spec"]
    for a, b in zip(legacy["parts"], keyed["parts"], strict=True):
        assert "at_mm" not in b and "rotation_deg" not in b
        assert (b["sch_at_mm"], b["sch_rotation_deg"]) == (a["at_mm"], a["rotation_deg"])
    assert not sch_to_spec(sch, pose_keys="pcb")["ok"]


def test_schematic_overrides_read_the_sch_keys(tmp_path):
    """#403's reporter reads the schematic view: a ``sch_*`` key wins over the legacy
    one and the row names the key the author wrote."""
    from silkrein.authoring.authoring import schematic_overrides as so
    spec = {"parts": [{"ref": "R1", "at_mm": [0, 0], "sch_at_mm": [10, 10]},
                      {"ref": "R2", "sch_at_mm": [20, 10]},
                      {"ref": "R3", "at_mm": [30, 10], "sch_at_mm": [99, 99],
                       "sch_rotation_deg": 90}]}
    lock = tmp_path / "l.json"
    lock.write_text(json.dumps({"version": 1, "parts": {
        "R1": {"at_mm": [110, 60], "rotation_deg": 0}, "R2": {"at_mm": [120, 60],
                                                             "rotation_deg": 0},
        "R3": {"at_mm": [130, 60], "rotation_deg": 0}}}))
    rows = so.schematic_overrides(spec, {"files": {"lock": str(lock)}})
    assert [(r["part"], r["key"]) for r in rows] == [("R3", "sch_at_mm"),
                                                    ("R3", "sch_rotation_deg")]
    assert rows[0]["asked"] == [99.0, 99.0]
