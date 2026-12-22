"""Integration smoke tests against the solar_charger project.

These tests require:
  - kicad-cli on PATH or at /Applications/KiCad/...
  - solar_charger/ present as a sibling of kicad_mcp/

The IPC test is skipped gracefully if KiCad isn't running with the API enabled.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from silkroute.core import footprint_flip, footprint_items

from kicad_mcp import ipc, queries
from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
from kicad_mcp.autorouter import dsn as dsn_mod
from kicad_mcp.cli import KiCadCli
from kicad_mcp.schematic import describe_project

REPO = Path(__file__).resolve().parents[2]
PROJECT = REPO / "solar_charger" / "solar_charger.kicad_pro"
SCH = REPO / "solar_charger" / "solar_charger.kicad_sch"
PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


# --- slice (a): verify + export ---

def test_version(cli: KiCadCli):
    v = cli.version()
    assert v
    print(f"kicad-cli version: {v}")


def test_erc_runs(cli: KiCadCli, tmp_path: Path):
    res = cli.erc(SCH, report_path=tmp_path / "erc.json")
    assert res.report is not None, res.stderr
    assert "violations" in res.report or "sheets" in res.report
    summary = res.report.get("violations") or res.report.get("sheets")
    print(f"ERC rc={res.returncode} keys={list(res.report.keys())} summary_len={len(summary or [])}")


def test_drc_runs(cli: KiCadCli, tmp_path: Path):
    res = cli.drc(PCB, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.report is not None, res.stderr
    print(f"DRC rc={res.returncode} keys={list(res.report.keys())}")


def test_export_bom(cli: KiCadCli, tmp_path: Path):
    out = tmp_path / "bom.csv"
    res = cli.export_bom(SCH, out)
    assert res.ok, res.stderr
    assert out.exists() and out.stat().st_size > 0


def test_export_netlist(cli: KiCadCli, tmp_path: Path):
    out = tmp_path / "netlist.xml"
    res = cli.export_netlist(SCH, out, fmt="kicadxml")
    assert res.ok, res.stderr
    assert out.exists() and out.stat().st_size > 0


def test_export_step(cli: KiCadCli, tmp_path: Path):
    out = tmp_path / "board.step"
    res = cli.export_step(PCB, out)
    assert res.ok, res.stderr
    assert out.exists() and out.stat().st_size > 0


# --- slice (b): schematic → JSON ---

def test_describe_project():
    desc = describe_project(PROJECT)
    assert desc["summary"]["components"] > 0
    assert desc["summary"]["nets"] > 0
    assert desc["summary"]["sheets"] >= 1
    print(
        f"describe: {desc['summary']['components']} components, "
        f"{desc['summary']['nets']} nets, "
        f"{desc['summary']['sheets']} sheets"
    )
    refs = {c["ref"] for c in desc["components"]}
    assert all(r for r in refs), "every component should have a ref"


# --- slice (c): IPC (skipped if KiCad not running) ---

def test_ipc_check_shape():
    """ipc.check() should always return a dict with ok + reason/version."""
    result = ipc.check()
    assert isinstance(result, dict)
    assert "ok" in result
    if not result["ok"]:
        pytest.skip(f"IPC unavailable: {result.get('reason')}")
    assert "version" in result
    print(f"IPC connected: KiCad {result['version']}")


def test_ipc_list_footprints():
    _require_ipc()
    result = ipc.list_footprints()
    assert result["ok"], result.get("reason")
    assert result["count"] > 0
    print(f"board has {result['count']} footprints")


def test_ipc_move_footprint_roundtrip():
    """Move R29 by +0.5mm X, check DRC delta shape, then move it back."""
    _require_ipc()

    ls = ipc.list_footprints()
    r29 = next((f for f in ls["footprints"] if f["reference"] == "R29"), None)
    assert r29 is not None, "R29 should exist on solar_charger"
    orig_x, orig_y = r29["x_mm"], r29["y_mm"]

    res = ipc.move_footprint("R29", orig_x + 0.5, orig_y, run_drc=True)
    try:
        assert res["ok"], res.get("reason")
        assert abs(res["after"]["x_mm"] - (orig_x + 0.5)) < 1e-3
        assert abs(res["after"]["y_mm"] - orig_y) < 1e-3

        delta = res["drc_delta"]
        assert "totals" in delta and "by_kind" in delta
        for kind in ("violations", "unconnected_items"):
            assert kind in delta["by_kind"]
            d = delta["by_kind"][kind]
            for key in ("before_count", "after_count", "added_count",
                        "removed_count", "moved_count", "unchanged_count",
                        "added", "removed", "moved"):
                assert key in d
        print(
            f"R29 moved: drc totals before={delta['totals']['before']} "
            f"after={delta['totals']['after']} "
            f"net={delta['totals']['net']:+d}"
        )
    finally:
        # Always restore original position.
        restore = ipc.move_footprint("R29", orig_x, orig_y, run_drc=False)
        assert restore["ok"], restore.get("reason")


# --- phase 1: PCB mutation primitives ---

def _require_ipc():
    check = ipc.check()
    if not check["ok"]:
        pytest.skip(f"IPC unavailable: {check.get('reason')}")
    board = check.get("board", {})
    if not board.get("connected", False):
        pytest.skip(
            f"KiCad IPC reachable but no PCB board is open "
            f"(reason: {board.get('reason', 'unknown')}). "
            "Open solar_charger/solar_charger.kicad_pcb in KiCad's PCB Editor."
        )


def test_ipc_rotate_footprint_roundtrip():
    """Rotate R29 by +90°, verify, then rotate back. DRC delta shape check."""
    _require_ipc()
    ls = ipc.list_footprints()
    r29 = next((f for f in ls["footprints"] if f["reference"] == "R29"), None)
    assert r29 is not None
    orig_rot = r29["rotation_deg"]

    res = ipc.rotate_footprint("R29", 90.0, run_drc=True)
    try:
        assert res["ok"], res.get("reason")
        assert abs(res["after"]["rotation_deg"] - (orig_rot + 90.0)) < 1e-3

        delta = res["drc_delta"]
        assert "totals" in delta and "by_kind" in delta
        print(
            f"R29 rotated: drc totals before={delta['totals']['before']} "
            f"after={delta['totals']['after']} net={delta['totals']['net']:+d}"
        )
    finally:
        restore = ipc.rotate_footprint("R29", -90.0, run_drc=False)
        assert restore["ok"], restore.get("reason")
        assert abs(restore["after"]["rotation_deg"] - orig_rot) < 1e-3


def _flip_supported() -> bool:
    """Does the open KiCad have ``FlipItems`` (10.0.6+)? ``flip_footprint``
    refuses on an older one (#424), and these tests then assert that refusal:
    it is what the tool does there, and it must leave the board untouched."""
    version = ipc.check().get("version") or ""
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    assert m, f"unreadable KiCad version {version!r}"
    return tuple(int(g) for g in m.groups()) >= footprint_flip.FLIP_MIN_KICAD


def _live_footprint(ref: str):
    board, err = ipc._connect_board()
    assert err is None, err
    fp = ipc._find_footprint(board, ref)
    assert fp is not None, f"{ref} should exist on solar_charger"
    return fp


def _wholly_on(ref: str, side: str) -> dict:
    """``footprint_items.side_check`` on the live part: the footprint, its SMD
    pads' copper / mask / paste and its silk / courtyard / fab art on ``side``."""
    return footprint_items.side_check(_live_footprint(ref), side)


def _assert_flip_refused(res: dict, ref: str, orig: dict) -> None:
    assert res["ok"] is False
    assert res["refused"] == "flip_unsupported", res.get("reason")
    assert res["committed"] is False
    assert footprint_flip.NEEDS in res["reason"]
    assert _pose(ref) == orig, "a refused flip must not change the part"
    print(f"{ref}: flip refused as expected on this KiCad: {res['reason']}")


def test_ipc_flip_footprint_roundtrip():
    """Flip R29 to B.Cu and check it got there (footprint, pads and art), then
    flip back. On a KiCad older than 10.0.6 the flip is refused and R29 is
    untouched (#424: it used to set only the layer field and report ok)."""
    _require_ipc()
    orig = _pose("R29")
    assert _wholly_on("R29", "F")["ok"], "R29 should start wholly on the front"
    res = ipc.flip_footprint("R29", run_drc=False)
    if not _flip_supported():
        _assert_flip_refused(res, "R29", orig)
        return
    try:
        assert res["ok"], res.get("reason")
        assert "F_Cu" in res["before"]["layer"]
        assert "B_Cu" in res["after"]["layer"]
        assert res["side_check"]["ok"], res["side_check"]
        assert res["side_check"]["side"] == "B"
        assert _wholly_on("R29", "B")["ok"]
        print(f"R29 flipped: {res['before']['layer']} -> {res['after']['layer']}")
    finally:
        if _pose("R29")["layer"] != orig["layer"]:
            restore = ipc.flip_footprint("R29", run_drc=False)
            assert restore["ok"], restore.get("reason")
            assert "F_Cu" in restore["after"]["layer"]
        assert _wholly_on("R29", "F")["ok"]


def _child_layers(fp) -> tuple[set[str], set[str]]:
    """(the SMD pads' layers, the graphics' layers) of a live footprint."""
    from kipy.board_types import BoardLayer, BoardShape, BoardText, PadType
    pads = {BoardLayer.Name(int(x)) for p in fp.definition.pads
            if p.pad_type == PadType.PT_SMD for x in p.padstack.layers}
    art = {BoardLayer.Name(int(i.layer)) for i in fp.definition.items
           if isinstance(i, (BoardShape, BoardText))}
    art |= {BoardLayer.Name(int(f.layer)) for f in (fp.reference_field, fp.value_field)}
    return pads, art


def test_ipc_flip_puts_pads_and_graphics_on_the_back():
    """#424, live: flip C19 (0603) once; its pads are on B.Cu/B.Mask/B.Paste
    and its silk, courtyard and fab art on B.SilkS/B.CrtYd/B.Fab, read straight
    from KiCad, then flip it back to where it was. On a KiCad older than 10.0.6
    the flip is refused before any commit and C19 is untouched."""
    _require_ipc()
    ref = "C19"
    orig = _pose(ref)
    pads0, art0 = _child_layers(_live_footprint(ref))
    assert pads0 == {"BL_F_Cu", "BL_F_Mask", "BL_F_Paste"}, (
        f"{ref} should start with its pads on the front: {pads0}")
    assert {"BL_F_SilkS", "BL_F_CrtYd", "BL_F_Fab"} <= art0, art0
    res = ipc.flip_footprint(ref, run_drc=False)
    if not _flip_supported():
        _assert_flip_refused(res, ref, orig)
        assert _child_layers(_live_footprint(ref)) == (pads0, art0)
        return
    try:
        assert res["ok"], res.get("reason")
        pads, art = _child_layers(_live_footprint(ref))
        assert pads == {"BL_B_Cu", "BL_B_Mask", "BL_B_Paste"}, pads
        assert {"BL_B_SilkS", "BL_B_CrtYd", "BL_B_Fab"} <= art, art
        assert not {a for a in art if a.startswith("BL_F_")}, art
        assert _pose(ref)["layer"] == "BL_B_Cu"
        assert res["side_check"]["ok"] and res["footprint_items"]["ok"]
    finally:
        if _pose(ref)["layer"] != orig["layer"]:
            back = ipc.flip_footprint(ref, run_drc=False)
            assert back["ok"], back.get("reason")
        end = _pose(ref)
        assert end["layer"] == orig["layer"]
        assert abs(end["x_nm"] - orig["x_nm"]) <= 2
        assert abs(end["y_nm"] - orig["y_nm"]) <= 2
        assert _same_rotation(end["rotation_deg"], orig["rotation_deg"])
        assert _child_layers(_live_footprint(ref)) == (pads0, art0)


def _pose(ref: str) -> dict:
    ls = ipc.list_footprints()
    assert ls["ok"], ls.get("reason")
    fp = next((f for f in ls["footprints"] if f["reference"] == ref), None)
    assert fp is not None, f"{ref} should exist on solar_charger"
    return {k: fp[k] for k in ("x_nm", "y_nm", "rotation_deg", "layer")}


def _same_rotation(a: float, b: float) -> bool:
    return abs((a - b + 180.0) % 360.0 - 180.0) < 1e-3


def test_ipc_rotate_and_flip_keep_the_3d_model():
    """#421: rotate C19 +90° and back, then flip it twice; its 3D model and
    every other footprint item survive each step, and the part ends where it
    started. kipy 0.9.3's own orientation setter dropped the model. The flip
    must really reach the back (#424: ``side_check``); on a KiCad older than
    10.0.6 both flips are refused and change nothing."""
    _require_ipc()
    ref = "C19"
    orig = _pose(ref)
    flips = _flip_supported()
    steps = []
    try:
        steps.append(ipc.rotate_footprint(ref, 90.0, run_drc=False))
        steps.append(ipc.rotate_footprint(ref, -90.0, run_drc=False))
        if flips:
            steps.append(ipc.flip_footprint(ref, run_drc=False))
            steps.append(ipc.flip_footprint(ref, run_drc=False))
        else:
            rotated_back = _pose(ref)
            for _ in range(2):
                _assert_flip_refused(ipc.flip_footprint(ref, run_drc=False), ref,
                                     rotated_back)
        for res in steps:
            assert res["ok"], res.get("reason")
            items = res["footprint_items"]
            assert items["ok"], items
            assert items["after"] == items["before"]
            assert items["models_after"] == items["models_before"]
        models = steps[0]["footprint_items"]["models_before"]
        assert models, f"{ref} has no 3D model on the open board; pick another part"
        print(f"{ref} kept {models} and {steps[-1]['footprint_items']['after']}")
        if flips:
            assert "B_Cu" in steps[2]["after"]["layer"]
            assert steps[2]["side_check"]["ok"], steps[2]["side_check"]
            assert steps[2]["side_check"]["side"] == "B"
            assert steps[3]["side_check"]["ok"], steps[3]["side_check"]
            assert steps[3]["side_check"]["side"] == "F"
        end = _pose(ref)
        assert end["layer"] == orig["layer"]
        assert _same_rotation(end["rotation_deg"], orig["rotation_deg"])
        assert abs(end["x_nm"] - orig["x_nm"]) <= 2
        assert abs(end["y_nm"] - orig["y_nm"]) <= 2
        assert _wholly_on(ref, "F")["ok"]
    finally:
        now = _pose(ref)
        if now["layer"] != orig["layer"]:
            assert ipc.flip_footprint(ref, run_drc=False)["ok"]
            now = _pose(ref)
        if not _same_rotation(now["rotation_deg"], orig["rotation_deg"]):
            turn = orig["rotation_deg"] - now["rotation_deg"]
            assert ipc.rotate_footprint(ref, turn, run_drc=False)["ok"]
        now = _pose(ref)
        if (now["x_nm"], now["y_nm"]) != (orig["x_nm"], orig["y_nm"]):
            assert ipc.move_footprint(ref, orig["x_nm"] / 1e6, orig["y_nm"] / 1e6,
                                      run_drc=False)["ok"]


def test_ipc_set_footprint_layer_bad_name():
    """Unknown layer name surfaces a clean error, no commit."""
    _require_ipc()
    res = ipc.set_footprint_layer("R29", "Z.Cu", run_drc=False)
    assert res["ok"] is False
    assert "unknown board layer" in res["reason"]


def test_ipc_add_and_delete_track():
    """Create a GND track in unused off-board space, verify, delete it."""
    _require_ipc()
    res = ipc.add_track(
        net="GND", layer="F.Cu",
        points_mm=[[200.0, 200.0], [202.0, 200.0], [202.0, 201.0]],
        run_drc=False,
    )
    assert res["ok"], res.get("reason")
    assert res["created_count"] == 2
    created = res["created"]
    for c in created:
        assert c["net"] == "GND"
        assert "F_Cu" in c["layer"]
        assert c["width_nm"] > 0
    assert res["width_source"] in ("netclass", "default")
    assert res["width_nm"] == res["requested_width_nm"] == created[0]["width_nm"]
    ids = [c["id"] for c in created]
    print(f"add_track: {len(ids)} segments, first id={ids[0][:8]}")

    for track_id in ids:
        d = ipc.delete_track(track_id, run_drc=False)
        assert d["ok"], d.get("reason")
        assert d["deleted"]["id"] == track_id


def test_ipc_add_track_through_the_gnd_pour_is_graded_after_a_refill():
    """#248: against the stored fill this track is a clearance error; on the board
    KiCad would make, the GND pour is carved round it. It is 1.5 mm from every pad,
    via and F.Cu track. It ends in the pour, so it does dangle and is an open: those
    are real and the only things it may add."""
    _require_ipc()
    res = ipc.add_track(net="VBUS", layer="F.Cu", points_mm=[[149.5, 89.0], [150.5, 89.0]])
    try:
        assert res["ok"], res.get("reason")
        delta = res["drc_delta"]
        assert delta["refilled"] is True
        added = [v for k in delta["by_kind"].values() for v in k["added"]]
        assert {v["type"] for v in added} <= {"track_dangling", "unconnected_items"}, added
    finally:
        for t in res.get("created", []):
            ipc.delete_track(t["id"], run_drc=False)


def test_ipc_nudging_a_part_moves_its_violations():
    """#248: R29 carries a ``lib_footprint_mismatch``; 0.1 mm must not re-add it."""
    _require_ipc()
    r29 = next(f for f in ipc.list_footprints()["footprints"] if f["reference"] == "R29")
    res = ipc.move_footprint("R29", r29["x_mm"] + 0.1, r29["y_mm"])
    try:
        assert res["ok"], res.get("reason")
        kind = res["drc_delta"]["by_kind"]["violations"]
        assert kind["added_count"] == 0, kind["added"]
        assert kind["moved_count"] >= 1
    finally:
        restore = ipc.move_footprint("R29", r29["x_mm"], r29["y_mm"], run_drc=False)
        assert restore["ok"], restore.get("reason")


def test_ipc_add_track_bad_net():
    _require_ipc()
    res = ipc.add_track(net="__nonexistent__", layer="F.Cu",
                        points_mm=[[0, 0], [1, 0]], run_drc=False)
    assert res["ok"] is False
    assert "not found" in res["reason"]


def test_ipc_add_track_too_few_points():
    _require_ipc()
    res = ipc.add_track(net="GND", layer="F.Cu",
                        points_mm=[[0, 0]], run_drc=False)
    assert res["ok"] is False
    assert "at least 2" in res["reason"]


def test_ipc_add_and_delete_via():
    """Create a GND through-via off-board, verify, delete."""
    _require_ipc()
    res = ipc.add_via("GND", "F.Cu", "B.Cu", 200.0, 210.0, run_drc=False)
    assert res["ok"], res.get("reason")
    assert res["created_count"] == 1
    v = res["created"][0]
    assert v["net"] == "GND"
    assert abs(v["position_mm"][0] - 200.0) < 1e-3
    assert abs(v["position_mm"][1] - 210.0) < 1e-3
    assert "F_Cu" in v["layer_from"] and "B_Cu" in v["layer_to"]
    print(f"add_via: id={v['id'][:8]} dia={v['diameter_nm']} drill={v['drill_diameter_nm']}")

    d = ipc.delete_via(v["id"], run_drc=False)
    assert d["ok"], d.get("reason")
    assert d["deleted"]["id"] == v["id"]


def test_ipc_add_via_on_a_board_with_no_vias():
    """#279: the padstack kipy's bare ``Via()`` becomes must survive a real KiCad.

    Open any board WITHOUT vias that has a net (a scratch copy) to run this one.
    """
    _require_ipc()
    board, err = ipc._connect_board()
    assert err is None, err
    if list(board.get_vias()):
        pytest.skip("the open board has vias; open one without any")
    net = next((n.name for n in board.get_nets() if n.name), None)
    if net is None:
        pytest.skip("the open board has no named net")
    res = ipc.add_via(net, "F.Cu", "B.Cu", 200.0, 210.0, run_drc=False,
                      diameter_mm=0.6, drill_mm=0.3, filled=False, capped=False)
    try:
        assert res["ok"], res.get("reason")
        assert res["size_read_from"] == "board" and res["size_matches_request"]
        assert (res["diameter_nm"], res["drill_nm"]) == (600_000, 300_000)
        assert "warnings" not in res, res["warnings"]
        v = res["created"][0]
        assert v["type"] == "VT_THROUGH" and v["net"] == net
        assert v["filled"] is False and v["capped"] is False
    finally:
        for v in res.get("created", []):
            assert ipc.delete_via(v["id"], run_drc=False)["ok"]


def test_ipc_add_via_bad_layer():
    _require_ipc()
    res = ipc.add_via("GND", "F.Cu", "ZZ.Cu", 200.0, 211.0, run_drc=False)
    assert res["ok"] is False
    assert "unknown board layer" in res["reason"]


def test_ipc_reroute_net_errors():
    """reroute_net surfaces clear errors for unknown net + bad strategy."""
    _require_ipc()
    bad = ipc.reroute_net("__nonexistent__", run_drc=False)
    assert bad["ok"] is False and "not found" in bad["reason"]

    bad_strat = ipc.reroute_net("GND", strategy="spiral", run_drc=False)
    assert bad_strat["ok"] is False and "strategy" in bad_strat["reason"]


# --- phase 2: batch transactions ---


def _ensure_no_active_batch():
    """Ensure the module-level batch state is clean before a test runs."""
    if ipc._active_batch is not None:
        ipc.rollback_batch()


def test_ipc_batch_begin_end_empty():
    """Begin → end with no operations still produces a clean DRC delta."""
    _require_ipc()
    _ensure_no_active_batch()
    b = ipc.begin_batch("empty", run_drc=False)
    assert b["ok"]
    assert ipc.batch_status()["active"] is True
    end = ipc.end_batch(run_drc=False)
    assert end["ok"]
    assert end["operation_count"] == 0
    assert ipc.batch_status()["active"] is False


def test_ipc_batch_move_multiple_caps():
    """Move 5 caps in one batch, verify aggregate DRC delta + restore."""
    _require_ipc()
    _ensure_no_active_batch()

    ls = ipc.list_footprints()
    caps = [f for f in ls["footprints"] if f["reference"].startswith("C")][:5]
    originals = [(c["reference"], c["x_mm"], c["y_mm"]) for c in caps]
    assert len(originals) == 5

    b = ipc.begin_batch("move-5-caps", run_drc=True)
    assert b["ok"]
    assert b["drc_before_count"] is not None

    try:
        for ref, x, y in originals:
            r = ipc.move_footprint(ref, x + 0.25, y, batched=True)
            assert r["ok"] and r.get("batched") is True
            # batched mutations must NOT include a DRC delta
            assert "drc_delta" not in r

        end = ipc.end_batch(run_drc=True)
        assert end["ok"]
        assert end["operation_count"] == 5
        assert "drc_delta" in end
        delta = end["drc_delta"]
        # The aggregate delta should show *something* changed (5 caps moved by 0.25mm)
        assert delta["totals"]["after"] != delta["totals"]["before"] or delta["totals"]["added"] > 0 or delta["totals"]["removed"] > 0
        print(
            f"batched move-5: drc before={delta['totals']['before']} "
            f"after={delta['totals']['after']} net={delta['totals']['net']:+d}"
        )
    finally:
        # Always restore — use another batch so cleanup is also exercised.
        _ensure_no_active_batch()
        ipc.begin_batch("restore", run_drc=False)
        for ref, x, y in originals:
            ipc.move_footprint(ref, x, y, batched=True)
        ipc.end_batch(run_drc=False)


def test_ipc_batch_rollback_leaves_state_unchanged():
    """Stage → rollback → verify no footprint moved."""
    _require_ipc()
    _ensure_no_active_batch()

    ls_before = ipc.list_footprints()
    c3 = next(c for c in ls_before["footprints"] if c["reference"] == "C3")
    orig = (c3["x_mm"], c3["y_mm"])

    ipc.begin_batch("rollback-test", run_drc=False)
    r = ipc.move_footprint("C3", orig[0] + 10.0, orig[1] + 10.0, batched=True)
    assert r["ok"]
    rb = ipc.rollback_batch()
    assert rb["ok"] and rb["rolled_back"]
    assert rb["operations_dropped"] == 1

    ls_after = ipc.list_footprints()
    c3_after = next(c for c in ls_after["footprints"] if c["reference"] == "C3")
    assert abs(c3_after["x_mm"] - orig[0]) < 1e-3
    assert abs(c3_after["y_mm"] - orig[1]) < 1e-3


def test_ipc_batch_error_paths():
    """end_batch / rollback_batch with no active batch, and double-begin."""
    _require_ipc()
    _ensure_no_active_batch()

    assert ipc.end_batch()["ok"] is False
    assert ipc.rollback_batch()["ok"] is False

    # mutation with batched=True but no active batch → error
    r = ipc.move_footprint("C3", 0, 0, batched=True)
    assert r["ok"] is False
    assert "no active batch" in r["reason"]

    # double begin
    ipc.begin_batch("first")
    try:
        r2 = ipc.begin_batch("second")
        assert r2["ok"] is False
        assert "already active" in r2["reason"]
    finally:
        ipc.rollback_batch()


def test_ipc_batch_mixed_mutations():
    """Combine rotate + add_track + add_via in a single batch, then rollback."""
    _require_ipc()
    _ensure_no_active_batch()

    ipc.begin_batch("mixed", run_drc=False)
    try:
        r1 = ipc.rotate_footprint("C3", 45.0, batched=True)
        assert r1["ok"]
        r2 = ipc.add_track(
            net="GND", layer="F.Cu",
            points_mm=[[205.0, 205.0], [207.0, 205.0]],
            batched=True,
        )
        assert r2["ok"] and r2["created_count"] == 1
        r3 = ipc.add_via("GND", "F.Cu", "B.Cu", 205.0, 210.0, batched=True)
        assert r3["ok"] and r3["created_count"] == 1

        status = ipc.batch_status()
        assert status["active"] and status["operation_count"] == 3
    finally:
        rb = ipc.rollback_batch()
        assert rb["ok"]
        assert rb["operations_dropped"] == 3


# --- phase 3: agent-friendly query API ---


def test_find_footprints_ref_prefix():
    _require_ipc()
    r = queries.find_footprints(ref_prefix="C")
    assert r["ok"]
    assert r["count"] > 10  # solar_charger has many caps
    assert all(fp["reference"].startswith("C") for fp in r["footprints"])
    # bbox_mm should be attached by the query layer
    assert "bbox_mm" in r["footprints"][0]
    print(f"caps: {r['count']}")


def test_find_footprints_layer_filter():
    _require_ipc()
    r = queries.find_footprints(layer="F.Cu")
    assert r["ok"] and r["count"] > 0
    assert all("F_Cu" in fp["layer"] for fp in r["footprints"])


def test_find_footprints_in_rect():
    """Rect covering the whole board catches all footprints; shrunk rect catches fewer."""
    _require_ipc()
    whole = queries.find_footprints(in_rect_mm=[0, 0, 500, 500])
    tight = queries.find_footprints(in_rect_mm=[115, 90, 20, 15])
    assert whole["count"] > tight["count"] > 0
    print(f"whole-rect: {whole['count']}, tight-rect: {tight['count']}")


def test_find_footprints_on_net():
    _require_ipc()
    gnd = queries.find_footprints(on_net="GND", ref_prefix="C")
    assert gnd["ok"]
    # Every solar_charger cap should have at least one GND pad — expect ≥ 10.
    assert gnd["count"] >= 10
    bogus = queries.find_footprints(on_net="__nonexistent__")
    assert bogus["ok"] is False
    assert "not found" in bogus["reason"]


def test_find_footprints_combined_filters():
    """All filters AND together — result is the intersection."""
    _require_ipc()
    r = queries.find_footprints(ref_prefix="C", layer="F.Cu", on_net="GND")
    assert r["ok"]
    for fp in r["footprints"]:
        assert fp["reference"].startswith("C")
        assert "F_Cu" in fp["layer"]


def test_describe_net_gnd():
    _require_ipc()
    r = queries.describe_net("GND")
    assert r["ok"]
    c = r["counts"]
    # solar_charger's GND: ~95 pads, ~144 tracks, ~81 vias, 4 zones
    assert c["pads"] > 50 and c["tracks"] > 50
    assert c["zones"] >= 1
    assert r["pads"][0]["footprint_ref"]  # resolved to a real ref
    print(f"GND: {c}")


def test_describe_net_unknown():
    _require_ipc()
    r = queries.describe_net("__nonexistent__")
    assert r["ok"] is False and "not found" in r["reason"]


def test_describe_region_counts():
    """The full-board region should catch every footprint; a tiny region almost none."""
    _require_ipc()
    whole = queries.describe_region(0, 0, 500, 500)
    tiny = queries.describe_region(500, 500, 1, 1)
    assert whole["counts"]["footprints"] > tiny["counts"]["footprints"]
    assert tiny["counts"]["footprints"] == 0
    print(f"whole: {whole['counts']}, tiny: {tiny['counts']}")


def test_board_summary_no_drc():
    _require_ipc()
    r = queries.board_summary(run_drc=False)
    assert r["ok"]
    assert r["copper_layer_count"] >= 2
    assert r["outline_mm"] is not None
    # solar_charger is a ~70 x 28 mm board
    assert 50 < r["outline_mm"]["w_mm"] < 200
    assert 10 < r["outline_mm"]["h_mm"] < 100
    assert r["counts"]["footprints"] > 0 and r["counts"]["nets"] > 0
    assert "drc_summary" not in r
    print(
        f"board: {r['outline_mm']['w_mm']:.1f}x{r['outline_mm']['h_mm']:.1f} mm, "
        f"{r['copper_layer_count']} cu layers, {r['counts']}"
    )


def test_board_summary_with_drc():
    _require_ipc()
    r = queries.board_summary(run_drc=True)
    assert r["ok"]
    assert "drc_summary" in r
    assert "violation_count" in r["drc_summary"]
    assert r["drc_summary"]["violation_count"] >= 0
    print(f"DRC: {r['drc_summary']}")


def test_diff_boards_self():
    """Diffing a file against itself yields zero changes."""
    r = queries.diff_boards(str(PCB), str(PCB))
    assert r["ok"]
    assert r["footprints"]["added_count"] == 0
    assert r["footprints"]["removed_count"] == 0
    assert r["footprints"]["moved_count"] == 0
    assert r["tracks"]["added_count"] == 0
    assert r["vias"]["added_count"] == 0


def test_diff_boards_footprint_move(tmp_path: Path):
    """Moving one footprint in a copied file shows up as a single moved entry."""
    text = PCB.read_text()
    mutated = text.replace("(at 118.2 110.5)", "(at 120.2 110.5)", 1)
    assert mutated != text, "solar_charger R29 position string shifted — update test"
    dst = tmp_path / "mutated.kicad_pcb"
    dst.write_text(mutated)

    r = queries.diff_boards(str(PCB), str(dst))
    assert r["ok"]
    assert r["footprints"]["moved_count"] == 1
    moved = r["footprints"]["moved"][0]
    assert moved["ref"] == "R29"
    assert moved["before"]["at"] == (118.2, 110.5)
    assert moved["after"]["at"] == (120.2, 110.5)


# --- phase 6a: autorouter protocol / DSN export / Freerouting backend ---

def test_dsn_export(tmp_path: Path):
    """Round-trip: export a real DSN from solar_charger via bundled pcbnew."""
    dsn_out = tmp_path / "solar_charger.dsn"
    result = dsn_mod.export_dsn(PCB, dsn_out)
    assert result["ok"], result
    assert dsn_out.exists() and dsn_out.stat().st_size > 1000
    head = dsn_out.read_text()[:200]
    assert head.startswith("(pcb"), f"DSN should start with (pcb; got: {head!r}"
    print(f"DSN: {result['size_bytes']:,} bytes, starts with {head.splitlines()[0]!r}")


def test_freerouting_backend_diagnostics():
    """Backend reports its availability clearly regardless of Java presence."""
    backend = FreeroutingJarBackend()
    ok, reason = backend.available()
    print(f"freerouting-jar available={ok} version={backend.version!r} reason={reason!r}")
    # Contract: always returns a (bool, str) shape — never raises.
    assert isinstance(ok, bool)
    assert isinstance(reason, str)
    if not ok:
        assert reason, "unavailable backends must surface a non-empty reason"


@pytest.mark.freerouting
# SR-2117: the SR-307 xfail is dropped — passes on Freerouting 2.5.0 (2 of 2 runs, 2026-10-30).
def test_autoroute_end_to_end(tmp_path: Path):
    """Full export → route → import → DRC loop. Skipped if Java is missing."""
    backend = FreeroutingJarBackend()
    ok, reason = backend.available()
    if not ok:
        pytest.skip(f"Freerouting unavailable: {reason}")

    out_pcb = tmp_path / "solar_charger.routed.kicad_pcb"
    res = autoroute(
        PCB, backend,
        options={"passes": 5},
        out_pcb=out_pcb,
        timeout_s=300.0,
        verify=True,
    )
    assert res["ok"], res
    assert out_pcb.exists()
    print(
        f"autoroute: backend={res['backend_result']['backend']} "
        f"stats={res['backend_result']['stats']} "
        f"drc before={res['drc_delta']['totals']['before']} "
        f"after={res['drc_delta']['totals']['after']} "
        f"net={res['drc_delta']['totals']['net']:+d}"
    )
