"""SR-1231 — ``build_project(reuse_schematic=True)`` keeps the schematic on disk when the
lock's ``netlist_hash`` matches, rebuilds the PCB in full, and falls through (saying
why) when the netlist changed, the schematic is missing, or the lock predates the hash.

SR-3272 — the hash is kept current on a lock that a ``preserve_edits=False`` or a
multi-sheet build leaves in place, and a missing lock is reported as missing. The
tests read the schematic on disk back through kicad-cli and compare its nets with the
spec: a hash that agrees with itself says nothing about the sheet it sits beside."""
from __future__ import annotations

import hashlib
import json
import re
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring.lockfile import (
    NETLIST_HASH_KEY,
    extract_part_positions,
    netlist_hash_for,
)
from kicad_mcp.authoring.pcb.toys import RECIPE_BUCK, spec_buck
from kicad_mcp.authoring.project_builder import build_project


def _h(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _build(out, spec, **kw):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_project(spec, out_dir=out, project_name="t", place_board=True,
                             layout_recipes=[dict(RECIPE_BUCK)], **kw)


@pytest.fixture(params=["rule", "search"])
def build(request):
    """``_build`` with each engine that can draw the sheet (#366): what ``reuse_schematic``
    promises does not depend on who drew it."""
    def run(out, spec, **kw):
        r = _build(out, spec, sheet_layout="auto" if request.param == "rule" else "search", **kw)
        assert r["sheet_layout"]["drawn_by"] == request.param, r["sheet_layout"]
        return r
    return run


def test_flag_off_is_the_normal_build_and_stamps_the_hash(tmp_path, build):
    r = build(tmp_path, spec_buck())
    assert "schematic_reused" not in r                       # result shape unchanged
    lock = json.loads(Path(r["files"]["lock"]).read_text())
    assert lock[NETLIST_HASH_KEY] == netlist_hash_for(spec_buck())
    assert "parts" in lock                                   # the writer's schema is intact


def test_reuse_keeps_the_schematic_and_rebuilds_the_pcb_identically(tmp_path, build):
    r1 = build(tmp_path, spec_buck())
    sch, pcb, lock = _h(r1["files"]["sch"]), _h(r1["files"]["pcb"]), _h(r1["files"]["lock"])
    r2 = build(tmp_path, spec_buck(), reuse_schematic=True)
    assert r2["schematic_reused"] == {"schematic_reused": True,
                                      "reason": "netlist_hash matches the lock"}
    assert _h(r2["files"]["sch"]) == sch and _h(r2["files"]["lock"]) == lock
    assert _h(r2["files"]["pcb"]) == pcb
    assert r2["sheet_uuid"] == r1["sheet_uuid"]
    assert r2["preserved_refs"] == sorted(p["ref"] for p in spec_buck()["parts"])
    assert r2["placed_refs"] == []


def test_netlist_change_invalidates_the_reuse(tmp_path, build):
    build(tmp_path, spec_buck())
    spec = spec_buck()
    spec["parts"][1]["value"] = "47u"                        # a BOM change is a netlist change
    r = build(tmp_path, spec, reuse_schematic=True)
    assert r["schematic_reused"]["schematic_reused"] is False
    assert "netlist changed" in r["schematic_reused"]["reason"]
    lock = json.loads(Path(r["files"]["lock"]).read_text())
    assert lock[NETLIST_HASH_KEY] == netlist_hash_for(spec)


def test_missing_schematic_and_old_lock_fall_through(tmp_path, build):
    r = build(tmp_path, spec_buck(), reuse_schematic=True)
    assert r["schematic_reused"]["reason"] == "no schematic in out_dir yet"
    lock = Path(r["files"]["lock"])
    d = json.loads(lock.read_text())
    d.pop(NETLIST_HASH_KEY)
    lock.write_text(json.dumps(d))
    r = build(tmp_path, spec_buck(), reuse_schematic=True)
    assert "no netlist_hash" in r["schematic_reused"]["reason"]


def test_hash_ignores_placement_hints_but_not_nets():
    a = spec_buck()
    b = spec_buck()
    b["parts"][0]["pcb_at_mm"] = [1.0, 2.0]
    assert netlist_hash_for(a) == netlist_hash_for(b)
    c = spec_buck()
    c["nets"][0]["name"] = "VIN_X"
    assert netlist_hash_for(a) != netlist_hash_for(c)


# -- SR-3272: the hash must name the sheet ON DISK, whoever wrote it ------------------------

def _fb_tied_to_vout():
    """``spec_buck`` with one wire moved: U1.4 leaves FB and joins VOUT. Kept as the
    schematic of the unmodified spec, it shorts that spec's FB to VOUT."""
    spec = spec_buck()
    spec["nets"] = [n for n in spec["nets"] if n["name"] != "FB"]
    next(n for n in spec["nets"] if n["name"] == "VOUT")["nodes"].append(["U1", "4"])
    return spec


def _two_sheets(spec):
    for p in spec["parts"]:
        p.pop("decouples", None)                 # a decouples target may not cross sheets
        p["sheet"] = "pwr" if p["ref"] in ("U1", "C1", "C3") else "out"
    return spec


def _sheet_vs_spec(result, spec):
    """The schematic ON DISK against ``spec``'s nets, through kicad-cli — asked afresh,
    not read off the build result."""
    from kicad_mcp.authoring.netlist_partition import check_netlist_partition
    rep = check_netlist_partition(
        result["files"]["sch"], [(n["name"], n["nodes"]) for n in spec["nets"]])
    if not rep["checked"]:
        pytest.skip(f"kicad-cli netlist unavailable: {rep.get('reason')}")
    return rep


def _assert_sheet_is(result, spec):
    rep = _sheet_vs_spec(result, spec)
    assert rep["merged"] == [], f"the schematic on disk shorts spec nets: {rep['merged']}"
    assert rep["split"] == [], f"the schematic on disk opens a spec net: {rep['split']}"
    built = result["netlist_partition"]          # and the build says the same of itself
    assert built["checked"] and built["ok"], built
    assert built["merged"] == [] and built["split"] == []


def test_reuse_after_a_preserve_edits_false_build_of_another_netlist_keeps_no_wrong_sheet(
        tmp_path, build):
    """Spec A, then spec B with ``preserve_edits=False`` (which writes no lock and left
    A's in place, A's hash on it), then A with ``reuse_schematic=True``. The stale hash
    matched: B's schematic shipped with A's board, FB shorted to VOUT, ``ok: true``."""
    r_a = build(tmp_path, spec_buck())
    lock = Path(r_a["files"]["lock"])
    r_b = build(tmp_path, _fb_tied_to_vout(), preserve_edits=False)
    _assert_sheet_is(r_b, _fb_tied_to_vout())
    assert _sheet_vs_spec(r_b, spec_buck())["merged"]        # the oracle can tell A from B
    after_b = json.loads(lock.read_text())

    r = build(tmp_path, spec_buck(), reuse_schematic=True)   # the first netlist again
    _assert_sheet_is(r, spec_buck())                         # the defect, before its cause
    assert r["schematic_reused"]["schematic_reused"] is False
    assert "netlist changed" in r["schematic_reused"]["reason"]
    assert after_b[NETLIST_HASH_KEY] == netlist_hash_for(_fb_tied_to_vout())
    assert "parts" in after_b                                # only the hash was touched


def test_reuse_works_after_a_preserve_edits_false_rebuild_of_the_same_netlist(tmp_path, build):
    """The paid-panel sequence (SR-3260, respin_change_request): default build, a changed
    netlist with ``preserve_edits=False``, then ``reuse_schematic=True`` to iterate on
    the board. The stale hash read as "netlist changed" and the schematic stage ran
    again (228 s there)."""
    build(tmp_path, spec_buck())
    r_b = build(tmp_path, _fb_tied_to_vout(), preserve_edits=False)
    r = build(tmp_path, _fb_tied_to_vout(), reuse_schematic=True)
    assert r["schematic_reused"] == {"schematic_reused": True,
                                     "reason": "netlist_hash matches the lock"}
    assert _h(r["files"]["sch"]) == _h(r_b["files"]["sch"])
    _assert_sheet_is(r, _fb_tied_to_vout())


def test_reuse_after_a_multi_sheet_build_keeps_no_wrong_sheet(tmp_path):
    """The same stale lock by another road: a hierarchical build puts its ROOT sheet
    where the single sheet stood and writes per-sub-sheet locks, leaving the single
    sheet's lock beside the root."""
    def a():
        spec = spec_buck()
        for p in spec["parts"]:
            p.pop("decouples", None)
        return spec

    def plain(spec, **kw):                       # no recipe: it names parts across sheets
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return build_project(spec, out_dir=tmp_path, project_name="t",
                                 place_board=True, **kw)

    plain(a())
    r_c = plain(_two_sheets(_fb_tied_to_vout()))
    assert (tmp_path / "pwr.kicad_sch").is_file()            # it was a hierarchy
    assert _sheet_vs_spec(r_c, a())["merged"]                # and not A's schematic
    r = plain(a(), reuse_schematic=True)
    _assert_sheet_is(r, a())
    assert r["schematic_reused"]["schematic_reused"] is False


def test_no_lock_is_reported_as_no_lock(tmp_path, build):
    r0 = build(tmp_path, spec_buck(), preserve_edits=False)      # writes no lock at all
    sch = _h(r0["files"]["sch"])
    r = build(tmp_path, spec_buck(), reuse_schematic=True)
    assert r["schematic_reused"]["schematic_reused"] is False
    assert "no lock beside the schematic" in r["schematic_reused"]["reason"]
    assert "before SR-1231" not in r["schematic_reused"]["reason"]
    assert _h(r["files"]["sch"]) == sch                          # same netlist, same sheet
    _assert_sheet_is(r, spec_buck())


# -- SR-3311: at_mm / rotation_deg pose the symbol, so a changed one is a redraw -----------

from kicad_mcp.authoring.lockfile import SPEC_POSES_KEY  # noqa: E402


def _search(out, spec, **kw):
    """The sheet of the engine that follows the legacy poses (#366)."""
    return _build(out, spec, sheet_layout="search", **kw)


def _board_nets(result) -> set[str]:
    return set(re.findall(r'\(net \d+ "([^"]+)"', Path(result["files"]["pcb"]).read_text()))


def _posed(**change):
    """``spec_buck`` with ``change`` applied to U1."""
    spec = spec_buck()
    next(p for p in spec["parts"] if p["ref"] == "U1").update(change)
    return spec


@pytest.mark.parametrize("change", [{"rotation_deg": 90}, {"at_mm": [150.0, 120.0]}],
                         ids=["rotation_deg", "at_mm"])
def test_a_pose_only_change_is_a_redraw_and_the_result_names_the_part(tmp_path, change):
    """The hash matched and the old sheet was kept: ``reuse kept 7b1635d7db`` where a
    clean build of the changed spec wrote ``f49ce5420f`` (the issue's table)."""
    first = _h(_search(tmp_path, spec_buck())["files"]["sch"])
    spec = _posed(**change)
    assert netlist_hash_for(spec) == netlist_hash_for(spec_buck())   # the SR-1231 hash is blind
    r = _search(tmp_path, spec, reuse_schematic=True)
    reused = r["schematic_reused"]
    assert reused["schematic_reused"] is False
    assert reused["changed"] == ["U1"]
    assert "at_mm / rotation_deg changed" in reused["reason"] and "U1" in reused["reason"]
    assert r["lock_yielded_to_spec"]["changed"] == ["U1"]            # SR-3278 says the same
    clean = _search(tmp_path / "clean", spec)                        # the sheet the spec asks for
    assert _h(r["files"]["sch"]) != first
    assert _h(r["files"]["sch"]) == _h(clean["files"]["sch"])
    _assert_sheet_is(r, spec)
    # and the redraw is now the recorded sheet: the same spec again reuses it
    again = _search(tmp_path, spec, reuse_schematic=True)
    assert again["schematic_reused"] == {"schematic_reused": True,
                                         "reason": "netlist_hash matches the lock"}
    assert _h(again["files"]["sch"]) == _h(r["files"]["sch"])


def test_a_board_pose_change_still_reuses_the_schematic(tmp_path, build):
    sch = _h(build(tmp_path, spec_buck())["files"]["sch"])
    r = build(tmp_path, _posed(pcb_at_mm=[12.0, 9.0], pcb_rotation_deg=90),
              reuse_schematic=True)
    assert r["schematic_reused"] == {"schematic_reused": True,
                                     "reason": "netlist_hash matches the lock"}
    assert _h(r["files"]["sch"]) == sch


def test_parts_with_no_pose_in_the_spec_reuse(tmp_path, build):
    def bare():
        spec = spec_buck()
        for p in spec["parts"]:
            p.pop("at_mm", None)
            p.pop("rotation_deg", None)
        return spec
    sch = _h(build(tmp_path, bare())["files"]["sch"])
    r = build(tmp_path, bare(), reuse_schematic=True)
    assert r["schematic_reused"]["schematic_reused"] is True
    assert _h(r["files"]["sch"]) == sch


def test_a_lock_stamped_before_3311_is_redrawn_once_then_reused(tmp_path, build):
    """No ``spec_poses`` on the lock: nothing says which poses the sheet was drawn from.
    It is redrawn once — not reused on trust, not a crash — and that build stamps it."""
    r1 = build(tmp_path, spec_buck())
    lock = Path(r1["files"]["lock"])
    d = json.loads(lock.read_text())
    assert sorted(d.pop(SPEC_POSES_KEY)) == sorted(p["ref"] for p in spec_buck()["parts"])
    lock.write_text(json.dumps(d))
    r = build(tmp_path, spec_buck(), reuse_schematic=True)
    assert r["schematic_reused"]["schematic_reused"] is False
    assert "no spec_poses" in r["schematic_reused"]["reason"]
    assert "changed" not in r["schematic_reused"]
    assert SPEC_POSES_KEY in json.loads(lock.read_text())
    r = build(tmp_path, spec_buck(), reuse_schematic=True)
    assert r["schematic_reused"]["schematic_reused"] is True


def test_the_pose_stamp_names_the_sheet_on_disk_after_a_preserve_edits_false_build(tmp_path):
    """SR-3272's road, for the pose: pose A, then pose B with ``preserve_edits=False``
    (sheet replaced, lock entries left as A's), then A again with reuse. The entries'
    own ``spec_pose`` still says A; the stamp says B, so B's sheet is not kept as A's.
    (The third build is ``preserve_edits=False`` too: with the lock on, a plain rebuild
    of this sequence is refused on main for another reason — the stale entries read
    B's sheet as hand edits.)"""
    sch_a = _h(_search(tmp_path, spec_buck())["files"]["sch"])
    sch_b = _h(_search(tmp_path, _posed(rotation_deg=90), preserve_edits=False)["files"]["sch"])
    assert sch_b != sch_a
    r = _search(tmp_path, spec_buck(), reuse_schematic=True, preserve_edits=False)
    assert r["schematic_reused"]["schematic_reused"] is False
    assert r["schematic_reused"]["changed"] == ["U1"]
    assert _h(r["files"]["sch"]) == sch_a


@pytest.mark.parametrize("change", [{"rotation_deg": 90}, {"at_mm": [150.0, 120.0]}],
                         ids=["rotation_deg", "at_mm"])
def test_a_legacy_pose_does_not_cost_a_rule_drawn_sheet(tmp_path, change):
    """#366: the rule layout does not read ``at_mm`` / ``rotation_deg``, so on its sheet they
    move the board alone, also under an option that only the search engine reads."""
    r1 = _build(tmp_path, spec_buck())
    assert r1["sheet_layout"]["drawn_by"] == "rule", r1["sheet_layout"]
    sch, pcb = _h(r1["files"]["sch"]), _h(r1["files"]["pcb"])
    r = _build(tmp_path, _posed(**change), reuse_schematic=True)
    assert r["schematic_reused"]["schematic_reused"] is True
    assert (r["sheet_layout"]["drawn_by"], _h(r["files"]["sch"])) == ("rule", sch)
    assert "place the parts on the board alone" in r["sheet_layout"]["reason"]
    if "rotation_deg" in change:                                     # place_board sets at_mm
        assert _h(r["files"]["pcb"]) != pcb
    clean = _build(tmp_path / "clean", _posed(**change))             # what a redraw would give
    assert _h(clean["files"]["sch"]) == sch
    r = _build(tmp_path, spec_buck(), reuse_schematic=True, lever_budget_seconds=30)
    assert r["schematic_reused"] == {"schematic_reused": True,
                                     "reason": "netlist_hash matches the lock"}
    assert (r["sheet_layout"]["drawn_by"], _h(r["files"]["sch"])) == ("rule", sch)


@pytest.mark.parametrize("named", [{"sheet_layout": "search"}, {"engine": "sch_gd"}],
                         ids=["sheet_layout", "engine"])
@pytest.mark.parametrize("change", [{}, {"rotation_deg": 90}], ids=["same_spec", "rotation_deg"])
def test_naming_the_search_engine_costs_a_rule_drawn_sheet_once(tmp_path, named, change):
    """#366: whatever the poses in the spec and in the lock say. The next build keeps it."""
    _build(tmp_path, spec_buck())
    _build(tmp_path, _posed(**change), reuse_schematic=True)         # stamps the poses of this spec
    r = _build(tmp_path, _posed(**change), reuse_schematic=True, **named)
    assert r["sheet_layout"]["drawn_by"] == "search"
    assert r["schematic_reused"]["schematic_reused"] is False
    assert "asks for one of the search engine" in r["schematic_reused"]["reason"]
    assert "changed" not in r["schematic_reused"]                    # no part is to blame
    assert "/" not in "".join(_board_nets(r))                        # the names of the spec
    clean = _build(tmp_path / "clean", _posed(**change), **named)
    assert _h(r["files"]["sch"]) == _h(clean["files"]["sch"])
    again = _build(tmp_path, _posed(**change), reuse_schematic=True, **named)
    assert again["schematic_reused"]["schematic_reused"] is True
    assert again["sheet_layout"]["drawn_by"] == "search"
    assert _h(again["files"]["sch"]) == _h(r["files"]["sch"])


@pytest.mark.parametrize("pin", [{"sch_at_mm": [152.4, 101.6]},
                                 {"sch_at_mm": [101.6, 101.6], "sch_rotation_deg": 90},
                                 {"sch_rotation_deg": 90}],
                         ids=["elsewhere", "as_at_mm", "as_rotation_deg"])
def test_a_symbol_pinned_since_costs_a_rule_drawn_sheet(tmp_path, pin):
    """``sch_at_mm`` does pose the symbol: it is the search engine's sheet from there on. A pin
    that repeats the legacy value counts too: the drawing never followed that value."""
    legacy = {"at_mm": [101.6, 101.6], "rotation_deg": 90}
    first = _build(tmp_path, _posed(**legacy))
    assert first["sheet_layout"]["drawn_by"] == "rule", first["sheet_layout"]
    r = _build(tmp_path, _posed(**legacy, **pin), reuse_schematic=True)
    assert r["schematic_reused"]["schematic_reused"] is False
    assert r["schematic_reused"]["changed"] == ["U1"]
    assert "U1" in r["schematic_reused"]["reason"]
    assert r["sheet_layout"]["drawn_by"] == "search"
    assert "sch_at_mm" in r["sheet_layout"]["reason"]
    at, rot = extract_part_positions(r["files"]["sch"])["U1"]
    if "sch_at_mm" in pin:
        assert list(at) == pytest.approx(pin["sch_at_mm"])
    if "sch_rotation_deg" in pin:
        assert rot == 90
    again = _build(tmp_path, _posed(**legacy, **pin), reuse_schematic=True)
    assert again["schematic_reused"]["schematic_reused"] is True     # one redraw, not one a build
