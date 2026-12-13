"""SR-1794 — a spec with no positions must never ship as one stack, silently.

``at_mm`` defaults to ``(100, 50)`` and the board emitter falls back to it, so
``build_project(spec, out_dir)`` — default arguments, no ``at_mm`` hints — put
every footprint on the same point: 59 ``shorting_items`` on the 10-part
LMR33630 buck, ``ok: true``, no warning. The guard runs the board placer for
parts that would coincide and says so; every caller whose parts already have
distinct positions, or who passes ``place_board=True``, is byte-identical.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

import kicad_mcp.tools.authoring as tools_authoring
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.authoring.pcb.stacked_guard import find_stacks

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
_AT = re.compile(
    r'\(footprint "[^"]+"\s*\(layer "[^"]+"\)\s*(?:\(uuid [^)]+\)\s*)?\(at ([^)]+)\)')


def _fn(tool):
    return tool.fn if hasattr(tool, "fn") else tool


def _spec() -> dict:
    """10 parts, stock footprints, and not one ``at_mm``."""
    spec = json.loads((_FX / "lmr33630" / "spec.json").read_text())
    assert not any("at_mm" in p or "pcb_at_mm" in p for p in spec["parts"])
    return spec


def _origins(pcb: Path) -> list[str]:
    return _AT.findall(pcb.read_text())


def _max_stack(pcb: Path) -> int:
    xy = [" ".join(a.split()[:2]) for a in _origins(pcb)]
    return max(Counter(xy).values())


def test_no_positions_default_args_is_not_a_stack(tmp_path):
    res = build_pcb(_spec(), tmp_path / "b.kicad_pcb")
    assert res["ok"]
    assert len(_origins(tmp_path / "b.kicad_pcb")) == 10
    assert _max_stack(tmp_path / "b.kicad_pcb") == 1, "footprints share an origin"


def test_the_result_says_what_happened(tmp_path):
    res = build_pcb(_spec(), tmp_path / "b.kicad_pcb")
    hits = [w for w in res.get("warnings", []) if "STACKED" in w]
    assert len(hits) == 1, res.get("warnings")
    for ref in ("U1", "C1", "L1", "R2"):
        assert ref in hits[0]
    assert "place_board" in hits[0]
    auto = res["placement"]["auto_placed"]
    assert auto["mode"] == "full"
    assert sorted(auto["stacked_refs"]) == sorted(p["ref"] for p in _spec()["parts"])
    assert auto["held_refs"] == [] and auto["residual_stacked_refs"] == []


def test_all_stacked_board_equals_explicit_place_board(tmp_path):
    build_pcb(_spec(), tmp_path / "auto" / "b.kicad_pcb")
    build_pcb(_spec(), tmp_path / "explicit" / "b.kicad_pcb", place_board=True)
    assert ((tmp_path / "auto" / "b.kicad_pcb").read_bytes()
            == (tmp_path / "explicit" / "b.kicad_pcb").read_bytes())


def test_explicit_place_board_result_is_untouched(tmp_path):
    res = build_pcb(_spec(), tmp_path / "b.kicad_pcb", place_board=True)
    assert "auto_placed" not in res["placement"]
    assert not any("STACKED" in w for w in res.get("warnings", []))


def test_explicit_false_keeps_the_raw_coordinates_but_is_not_silent(tmp_path):
    """``place_board=False`` typed by the caller is a deliberate "emit exactly
    these coordinates" (fixtures that WANT a stack rely on it). The stack is
    honoured, the result shape is the un-placed one — and it still warns."""
    res = build_pcb(_spec(), tmp_path / "b.kicad_pcb", place_board=False)
    assert _max_stack(tmp_path / "b.kicad_pcb") == 10
    assert "placement" not in res
    (warn,) = [w for w in res["warnings"] if "STACKED" in w]
    assert "place_board=False was passed explicitly" in warn and "U1" in warn


def _positioned() -> dict:
    spec = _spec()
    for i, p in enumerate(spec["parts"]):
        p["at_mm"] = [100.0 + 12.0 * (i % 4), 50.0 + 12.0 * (i // 4)]
    return spec


def test_distinct_positions_are_left_exactly_where_the_spec_put_them(tmp_path):
    """The byte-identity contract for callers that DO pass ``at_mm``: the guard
    does not run, the placer does not run, the result gains no key."""
    spec = _positioned()
    assert find_stacks(parse_spec(spec).parts) == []
    res = build_pcb(spec, tmp_path / "b.kicad_pcb")
    assert "placement" not in res
    assert not any("STACKED" in w for w in res.get("warnings", []))
    build_pcb(spec, tmp_path / "f.kicad_pcb", place_board=False)
    assert (tmp_path / "f.kicad_pcb").read_bytes() == (tmp_path / "b.kicad_pcb").read_bytes()
    want = [f"{p['at_mm'][0]:.4f} {p['at_mm'][1]:.4f}" for p in spec["parts"]]
    assert _origins(tmp_path / "b.kicad_pcb") == want


def test_mixed_spec_holds_the_positioned_parts_and_places_the_rest(tmp_path):
    spec = _spec()
    by_ref = {p["ref"]: p for p in spec["parts"]}
    by_ref["U1"]["at_mm"] = [120.0, 80.0]
    by_ref["L1"]["at_mm"] = [130.0, 80.0]
    by_ref["L1"]["rotation_deg"] = 90
    res = build_pcb(spec, tmp_path / "b.kicad_pcb")
    auto = res["placement"]["auto_placed"]
    assert auto["mode"] == "anchored"
    assert auto["held_refs"] == ["U1", "L1"]
    assert len(auto["stacked_refs"]) == 8 and auto["residual_stacked_refs"] == []
    origins = _origins(tmp_path / "b.kicad_pcb")
    assert "120.0000 80.0000" in origins and "130.0000 80.0000 90" in origins
    assert _max_stack(tmp_path / "b.kicad_pcb") == 1
    (warn,) = [w for w in res["warnings"] if "STACKED" in w]
    assert "held where the spec put them" in warn


def test_a_placer_failure_falls_back_to_the_old_board_but_says_so(tmp_path, monkeypatch):
    """The un-placed build never ran the placer, so it could never fail there.
    A placer error must not turn a build that used to complete into a raise —
    and must not be reported as a fix."""
    import kicad_mcp.authoring.pcb.board_placer as bp

    def boom(*a, **k):
        raise RuntimeError

    monkeypatch.setattr(bp, "place_board", boom)
    res = build_pcb(_spec(), tmp_path / "b.kicad_pcb")
    assert res["ok"]
    assert _max_stack(tmp_path / "b.kicad_pcb") == 10
    auto = res["placement"]["auto_placed"]
    assert "RuntimeError" in auto["placer_error"]
    assert len(auto["residual_stacked_refs"]) == 10
    assert any("FAILED" in w and "not usable" in w for w in res["warnings"])


def test_mcp_tools_leave_place_board_unchosen_by_default():
    """A ``False`` default at the MCP seam would forward an explicit False on
    every agent call and switch the guard off for exactly the callers in the
    issue (same trap as SR-707)."""
    import inspect
    for tool in (tools_authoring.build_pcb, tools_authoring.build_project):
        assert inspect.signature(_fn(tool)).parameters["place_board"].default is None


def test_mcp_build_pcb_seam(tmp_path):
    res = _fn(tools_authoring.build_pcb)(_spec(), str(tmp_path / "b.kicad_pcb"))
    assert res["placement"]["auto_placed"]["mode"] == "full"
    assert any("STACKED" in w for w in res["warnings"])
    assert _max_stack(tmp_path / "b.kicad_pcb") == 1


def test_mcp_build_project_seam_default_args(tmp_path):
    """The call in the issue: the MCP tool, default arguments. ``schematic=False``
    only skips the (minutes-long) schematic emit — the board tail is the same."""
    res = _fn(tools_authoring.build_project)(
        _spec(), str(tmp_path), project_name="buck", schematic=False)
    assert res["ok"], res
    pcb = Path(res["files"]["pcb"])
    assert _max_stack(pcb) == 1
    assert res["placement"]["auto_placed"]["mode"] == "full"
    assert any("STACKED" in w and "U1" in w for w in res["warnings"]), res["warnings"]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_drc_has_no_shorts_or_courtyard_overlaps(tmp_path):
    """The verification signal. Was: 59 shorting_items, 59 solder_mask_bridge,
    10 clearance on this spec."""
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(_spec(), pcb)
    rep = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--refill-zones", "--format", "json",
                    "--severity-all", "-o", str(rep), str(pcb)],
                   check=True, capture_output=True)
    kinds = Counter(v["type"] for v in json.loads(rep.read_text())["violations"])
    for bad in ("shorting_items", "courtyards_overlap", "clearance",
                "solder_mask_bridge", "hole_to_hole", "pth_inside_courtyard"):
        assert kinds[bad] == 0, dict(kinds)
