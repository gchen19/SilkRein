"""``build_project(place_captions=...)``: the caption pass as the last step on each sheet.

* on by default; it moves captions only, and off gives the sheet as it was laid out;
* the sheet cache (``sheet_reuse``) still knows the shipped file: a repeat build is ``kept``
  with its captions in, equal to a full search, and turning the option over never serves
  the other kind of sheet;
* a caption moved by hand is redrawn on the next build, as it was before this pass, and our
  own moves are never reported as the user's (``drawn_edits``);
* a schematic reused as the user's file is not touched, a renumbered sheet and a hierarchy
  work, and a spent budget skips the pass.
"""
from __future__ import annotations

import copy
import inspect
import json
import shutil
import warnings
from pathlib import Path

import pytest
from silkrein.authoring.authoring import build_budget
from silkrein.schematic.authoring.sch import caption_place, sheet_reuse
from silkrein.schematic.authoring.sch import caption_sheet as cs

from kicad_mcp.authoring.project_builder import build_project

_TESTS = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _spec(name: str = "rc_filter_masked") -> dict:
    return json.loads((_TESTS / "data" / "build_latency_3260" / f"{name}.json").read_text())["spec"]


def _build(spec: dict, out: Path, **kw) -> dict:
    """The sheet of the search engine: what is kept, pinned or searched anew is its cache's
    word. The same promises for the rule layout are in ``test_sheet_layout_366``."""
    kw.setdefault("sheet_layout", "search")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_project(copy.deepcopy(spec), out, project_name="t", **kw)


def _sheet(out: Path, name: str = "t") -> bytes:
    return (out / f"{name}.kicad_sch").read_bytes()


def _assert_captions_only(before: bytes, after: bytes) -> None:
    moved, other = cs.caption_changes(cs.parse(before.decode()), cs.parse(after.decode()))
    assert other == [] and moved > 0


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The same spec built with the pass and without."""
    root = tmp_path_factory.mktemp("captions")
    on = _build(_spec("oos_reroute"), root / "on")
    off = _build(_spec("oos_reroute"), root / "off", place_captions=False)
    return root, on, off


def test_on_by_default_and_it_moves_captions_only(built):
    root, on, off = built
    assert on["captions"]["applied"] is True and on["captions"]["moved"] > 0
    assert on["captions"]["overlaps_after"] <= on["captions"]["overlaps_before"]
    assert "captions" not in off
    _assert_captions_only(_sheet(root / "off"), _sheet(root / "on"))
    for key in ("netlist_partition", "lethal_wire_on_pin", "lethal_net_merge",
                "lethal_visual_short",
                "lethal_wire_on_body", "lethal_other", "lever_selection", "placed_refs"):
        assert on[key] == off[key], key
    lock = [json.loads((root / d / "t.kicad_mcp.lock.json").read_text()) for d in ("on", "off")]
    assert lock[0]["parts"] == lock[1]["parts"]


def test_a_kept_sheet_carries_its_captions_and_equals_a_full_search(tmp_path):
    spec, auto, ref = _spec("oos_reroute"), tmp_path / "auto", tmp_path / "ref"
    first = _build(spec, auto, preserve_edits=False)
    _build(spec, ref, preserve_edits=False, reuse_schematic="search")
    assert _sheet(auto) == _sheet(ref)
    again = _build(spec, auto, preserve_edits=False)
    assert again["schematic_reuse"]["how"] == "kept"
    assert again["captions"]["kept"] is True and again["captions"]["seconds"] == 0.0
    assert again["captions"]["moved"] == first["captions"]["moved"] > 0
    assert "drawn_edits" not in again
    assert _sheet(auto) == _sheet(ref)


def test_turning_the_option_over_never_serves_the_other_sheet(built):
    root, _on, _off = built
    out = shutil.copytree(root / "on", root / "flip")
    placed, plain = _sheet(root / "on"), _sheet(root / "off")
    res = _build(_spec("oos_reroute"), out, place_captions=False)
    assert res["schematic_reuse"]["how"] != "kept" and _sheet(out) == plain
    res = _build(_spec("oos_reroute"), out, place_captions=False)
    assert res["schematic_reuse"]["how"] == "kept" and _sheet(out) == plain
    res = _build(_spec("oos_reroute"), out)                     # kept as laid out, then placed
    assert res["schematic_reuse"]["how"] == "kept" and "kept" not in res["captions"]
    assert _sheet(out) == placed


def test_another_kicad_cli_places_again(built, monkeypatch):
    root, _on, _off = built
    out = shutil.copytree(root / "on", root / "cli")
    _build(_spec("oos_reroute"), out)                     # pinned: the lock is new
    assert _build(_spec("oos_reroute"), out)["schematic_reuse"]["how"] == "kept"
    monkeypatch.setattr(sheet_reuse, "cli_identity", lambda: ["another", 1, 2])
    res = _build(_spec("oos_reroute"), out)
    assert res["schematic_reuse"]["how"] == "pinned" and "kept" not in res["captions"]
    assert "another kicad-cli" in res["schematic_reuse"]["reason"]
    assert _sheet(out) == _sheet(root / "on")


def _shift_caption(sch: Path) -> tuple[bytes, bytes]:
    """Move the first caption of the first part by hand; the file before and after."""
    text = sch.read_bytes().decode()
    part = cs.read_parts(cs.parse(text))[0][0]
    a, b = part.caps[0].prop.one("at").span
    sch.write_bytes((text[:a] + "(at 11 13 0)" + text[b:]).encode())
    return text.encode(), sch.read_bytes()


def test_a_caption_moved_by_hand_is_redrawn_as_it_always_was(built):
    """The lock keeps part positions, never captions: with or without this pass a caption
    the user moved is redrawn by the next build that emits the sheet, and not listed in
    ``drawn_edits`` (labels, glyphs, wires). ``reuse_schematic=True`` keeps it."""
    root, _on, _off = built
    for name, kw in (("on", {}), ("off", {"place_captions": False})):
        out = shutil.copytree(root / name, root / f"{name}_hand")
        _before, edited = _shift_caption(out / "t.kicad_sch")
        kept = _build(_spec("oos_reroute"), out, reuse_schematic=True, **kw)
        assert kept["schematic_reused"]["schematic_reused"] is True
        assert _sheet(out) == edited
        if name == "on":
            assert kept["captions"]["applied"] is False and "reused" in kept["captions"]["reason"]
        res = _build(_spec("oos_reroute"), out, **kw)
        assert res["schematic_reuse"]["how"] == "pinned"
        assert _sheet(out) == _sheet(root / name) and "drawn_edits" not in res


def test_a_failed_pass_ships_the_sheet_as_laid_out_and_is_tried_again(built, monkeypatch):
    root, _on, _off = built

    def broken(*_a, **_k):
        raise RuntimeError("boom")
    with monkeypatch.context() as m:
        m.setattr(caption_place, "retext", broken)
        res = _build(_spec("oos_reroute"), root / "failed")
    assert res["ok"] and res["captions"]["applied"] is False
    assert "boom" in res["captions"]["reason"]
    assert _sheet(root / "failed") == _sheet(root / "off")
    assert _build(_spec("oos_reroute"), root / "failed")["captions"]["applied"] is True
    assert _sheet(root / "failed") == _sheet(root / "on")


def test_a_linked_sheet_stays_a_link(built, tmp_path):
    root, _on, _off = built
    real = tmp_path / "store" / "real.kicad_sch"
    real.parent.mkdir()
    real.write_text("")
    out = tmp_path / "out"
    out.mkdir()
    (out / "t.kicad_sch").symlink_to(real)
    res = _build(_spec("oos_reroute"), out, preserve_edits=False)
    assert res["captions"]["applied"] is True
    assert (out / "t.kicad_sch").is_symlink()
    assert real.read_bytes() == _sheet(out) == _sheet(root / "on")
    assert [p.name for p in real.parent.iterdir()] == [real.name]


def test_a_hierarchy_is_placed_and_kept_per_sheet(tmp_path):
    spec = _spec("oos_reroute")
    for i, part in enumerate(spec["parts"]):
        part["sheet"] = "front" if i < len(spec["parts"]) // 2 else "back"
        part.pop("decouples", None)
    kw = {"preserve_edits": False, "auto_split": False}
    on = _build(spec, tmp_path / "on", **kw)
    _build(spec, tmp_path / "off", place_captions=False, **kw)
    rep = on["captions"]
    assert rep["applied"] is True
    assert set(rep["sheets"]) == {"t.kicad_sch", "front.kicad_sch", "back.kicad_sch"}
    assert rep["sheets"]["t.kicad_sch"]["applied"] is False       # the root holds no parts
    assert rep["moved"] == sum(r["moved"] for r in rep["sheets"].values()) > 0
    assert _sheet(tmp_path / "on") == _sheet(tmp_path / "off")
    for name in ("front", "back"):
        _assert_captions_only(_sheet(tmp_path / "off", name), _sheet(tmp_path / "on", name))
    assert on["netlist_partition"]["ok"] is True
    files = {p.name: p.read_bytes() for p in (tmp_path / "on").glob("*.kicad_sch")}
    again = _build(spec, tmp_path / "on", **kw)
    assert again["schematic_reuse"]["how"] == "kept"
    assert all(again["captions"]["sheets"][f"{n}.kicad_sch"]["kept"] for n in ("front", "back"))
    assert {p.name: p.read_bytes() for p in (tmp_path / "on").glob("*.kicad_sch")} == files


def test_a_renumbered_sheet_is_rebuilt_to_the_same_bytes(tmp_path):
    """``package_pin_numbers`` rewrites this sheet after it was recorded, so it was never
    ``kept`` before and is not now; the renumber's own report must stay in the result."""
    spec = json.loads((_TESTS / "datasets" / "hand_authored_references" / "level_shifter"
                       / "spec.json").read_text())
    first = _build(spec, tmp_path, preserve_edits=False)
    assert first["captions"]["applied"] and first["package_pin_numbers"]
    sheet = _sheet(tmp_path)
    again = _build(spec, tmp_path, preserve_edits=False)
    assert again["schematic_reuse"]["how"] == "pinned"
    assert again["package_pin_numbers"] == first["package_pin_numbers"]
    assert again["netlist_partition"]["ok"] is True
    assert _sheet(tmp_path) == sheet


def test_a_spent_budget_skips_the_pass(tmp_path):
    res = _build(_spec(), tmp_path, build_budget_seconds=1e-6)
    assert res["captions"] == {
        "applied": False, "moved": 0, "reason": "no time left", "seconds": 0.0}


def test_the_search_leaves_the_pass_its_time(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(build_budget, "_clock", lambda: now[0])
    scope = build_budget.BudgetScope(100)
    plain = scope.search_end()
    scope.captions = build_budget.caption_seconds(100, 15)
    assert 2 < scope.captions <= build_budget.CAPTION_SHARE * 100
    assert scope.search_end() == pytest.approx(plain - scope.captions)
    now[0] = scope.search_end()                       # the search ran to its deadline
    assert scope.search_seconds() == 0.0
    assert scope.caption_seconds_left() == pytest.approx(scope.captions)
    assert build_budget.caption_seconds(100, 10_000) == build_budget.CAPTION_SHARE * 100
    assert build_budget.caption_seconds(None, 15) == 0.0
    # a share the pass would not start with is not taken from the search
    assert build_budget.caption_seconds(12, 15) == 0.0 < build_budget.caption_seconds(30, 15)
    assert build_budget.BudgetScope(None).caption_seconds_left() is None


def test_the_mcp_tool_has_the_same_switch():
    from kicad_mcp.tools import authoring
    tool = inspect.signature(authoring.build_project).parameters["place_captions"]
    library = inspect.signature(build_project).parameters["place_captions"]
    assert tool.default is library.default is True
    assert "place_captions=place_captions" in inspect.getsource(authoring.build_project)
