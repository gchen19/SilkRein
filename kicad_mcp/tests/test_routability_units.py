"""Direct unit tests for the helpers the SR-1686 ``autorouter/routability.py`` split isolates.

30 of the file's 51 top-level definitions were never named by a test: the KRT
checkout discovery, the ``.kicad_pro`` writeback guard (SR-1108), the summary
reconciliation arithmetic (SR-1074 / SR-1109) and the board-rule readers. Each is
small and pure enough to check by hand, so they are checked by hand here.

Helpers are imported from the ``routability_*`` module that OWNS them, which is
also what makes a diff there select this file in ``ci_affected``.
"""
from __future__ import annotations

import json
import os

import pytest

from kicad_mcp.autorouter.routability_board_rules import (
    _board_diff_pair_rules,
    _board_net_names,
    _board_netclass_rules,
    _default_netclass,
    _has_zones,
    _restore_project_rules,
    _snapshot_project_rules,
    _stage_project_file,
)
from kicad_mcp.autorouter.routability_krt_install import (
    _find_krt_dir,
    _find_krt_python,
    _has_rust_core,
    _krt_version,
    _resolve_script,
    _version_tuple,
)
from kicad_mcp.autorouter.routability_summary import (
    FailedNet,
    _apply_reconcile_subset,
    _classify_block,
    _decode,
    _is_reconcile_subset,
    _merge_failures,
    _merge_rescue,
    _parse_json_summary,
    _prune_int,
    _reconciled_summary,
    _split_net_blocks,
    _sub_rule_rescued,
    _summary_net_names,
)

# --- routability_krt_install ---------------------------------------------------------------

@pytest.mark.parametrize("version,expected", [
    ("0.22.0", (0, 22, 0)), ("0.15", (0, 15)), ("0.22.0-rc1", (0, 22, 0)),
    ("v1.2", ()), ("", ()), (None, ()), ("unknown", ()),
])
def test_version_tuple(version, expected):
    assert _version_tuple(version) == expected


def test_krt_version_reads_the_version_file_or_says_unknown(tmp_path):
    assert _krt_version(None) == "unknown"
    assert _krt_version(tmp_path) == "unknown"                      # no VERSION file
    (tmp_path / "VERSION").write_text("")
    assert _krt_version(tmp_path) == "unknown"                      # empty is not a version
    (tmp_path / "VERSION").write_text("  0.22.0\n")
    assert _krt_version(tmp_path) == "0.22.0"


def test_has_rust_core_accepts_either_build_layout(tmp_path):
    assert not _has_rust_core(tmp_path)
    (tmp_path / "grid_router.cpython-312-x86_64-linux-gnu.so").write_bytes(b"")
    assert _has_rust_core(tmp_path)                                 # pre-SR-522 flat layout
    nested = tmp_path / "nested"
    (nested / "rust_router").mkdir(parents=True)
    (nested / "rust_router" / "grid_router.so").write_bytes(b"")
    assert _has_rust_core(nested)


@pytest.mark.skipif(os.name != "nt", reason="Windows build and venv layout")
def test_windows_krt_layout_is_found(tmp_path, monkeypatch):
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_PYTHON", raising=False)
    (tmp_path / "rust_router").mkdir()
    (tmp_path / "rust_router" / "grid_router.pyd").write_bytes(b"")
    assert _has_rust_core(tmp_path)
    venv_py = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_bytes(b"")
    assert _find_krt_python(tmp_path) == str(venv_py)


@pytest.mark.skipif(os.name == "nt", reason="a .pyd is not loadable here")
def test_a_windows_core_does_not_count_elsewhere(tmp_path):
    (tmp_path / "grid_router.pyd").write_bytes(b"")
    assert not _has_rust_core(tmp_path)


def test_resolve_script_prefers_the_real_name_in_any_layout_over_an_alias(tmp_path):
    assert _resolve_script(None, "route.py") is None
    assert _resolve_script(tmp_path, "route.py") is None
    (tmp_path / "py_router").mkdir()
    (tmp_path / "py_router" / "route.py").write_text("")
    assert _resolve_script(tmp_path, "route.py") == tmp_path / "py_router" / "route.py"
    (tmp_path / "route.py").write_text("")                          # flat wins over py_router
    assert _resolve_script(tmp_path, "route.py") == tmp_path / "route.py"
    # the upstream rename is tried only after the real name in EVERY layout
    (tmp_path / "repair_planes.py").write_text("")
    assert (_resolve_script(tmp_path, "route_disconnected_planes.py")
            == tmp_path / "repair_planes.py")
    (tmp_path / "py_router" / "route_disconnected_planes.py").write_text("")
    assert (_resolve_script(tmp_path, "route_disconnected_planes.py")
            == tmp_path / "py_router" / "route_disconnected_planes.py")


def test_find_krt_python_env_only_wins_when_it_exists(tmp_path, monkeypatch):
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_PYTHON", raising=False)
    assert _find_krt_python(None) is None
    assert _find_krt_python(tmp_path) is None
    venv_py = tmp_path / ".venv" / "bin" / "python"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("")
    assert _find_krt_python(tmp_path) == str(venv_py)
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_PYTHON", str(tmp_path / "missing"))
    assert _find_krt_python(tmp_path) == str(venv_py)               # a dead override is ignored
    real = tmp_path / "py"
    real.write_text("")
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_PYTHON", str(real))
    assert _find_krt_python(tmp_path) == str(real)


def test_find_krt_dir_env_override_does_not_fall_back_when_missing(tmp_path, monkeypatch):
    """A named-but-absent checkout is an error the caller must see, not a
    silent swap to whatever else is installed (SR-1567 item 1)."""
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(tmp_path / "nope"))
    assert _find_krt_dir() is None
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(tmp_path))
    assert _find_krt_dir() == tmp_path


# --- routability_board_rules: the .kicad_pro writeback guard (SR-1108) -----------------------

def test_snapshot_project_rules_is_the_sibling_pro_bytes_or_none(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    assert _snapshot_project_rules(pcb) is None
    (tmp_path / "b.kicad_pro").write_bytes(b"{}")
    assert _snapshot_project_rules(pcb) == b"{}"


def test_restore_project_rules_is_a_noop_when_nothing_changed(tmp_path):
    pcb_in, pcb_out = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    assert _restore_project_rules(pcb_in, pcb_out, None) is False   # never existed, still doesn't
    (tmp_path / "out.kicad_pro").write_bytes(b"rules")
    assert _restore_project_rules(pcb_in, pcb_out, b"rules") is False


def test_restore_project_rules_puts_the_staged_bytes_back(tmp_path):
    pcb_in, pcb_out = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    (tmp_path / "out.kicad_pro").write_bytes(b"lowered")
    assert _restore_project_rules(pcb_in, pcb_out, b"mine") is True
    assert (tmp_path / "out.kicad_pro").read_bytes() == b"mine"


def test_restore_project_rules_copies_the_input_project_when_krt_seeded_one(tmp_path):
    pcb_in, pcb_out = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    (tmp_path / "in.kicad_pro").write_bytes(b"real")
    (tmp_path / "out.kicad_pro").write_bytes(b"krt-invented")
    assert _restore_project_rules(pcb_in, pcb_out, None) is True
    assert (tmp_path / "out.kicad_pro").read_bytes() == b"real"


def test_restore_project_rules_removes_an_invented_project_when_neither_side_had_one(tmp_path):
    pcb_in, pcb_out = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    (tmp_path / "out.kicad_pro").write_bytes(b"krt-invented")
    assert _restore_project_rules(pcb_in, pcb_out, None) is True
    assert not (tmp_path / "out.kicad_pro").exists()


def test_stage_project_file_copies_only_into_an_empty_slot(tmp_path):
    src = tmp_path / "in.kicad_pcb"
    out = tmp_path / "o" / "out.kicad_pcb"
    out.parent.mkdir()
    _stage_project_file(src, out)                                   # no project to stage
    assert not (out.parent / "out.kicad_pro").exists()
    (tmp_path / "in.kicad_pro").write_text("in")
    _stage_project_file(src, out)
    assert (out.parent / "out.kicad_pro").read_text() == "in"
    (out.parent / "out.kicad_pro").write_text("already")
    _stage_project_file(src, out)                                   # never overwrites
    assert (out.parent / "out.kicad_pro").read_text() == "already"
    _stage_project_file(src, src)                                   # in-place is a no-op
    assert (tmp_path / "in.kicad_pro").read_text() == "in"


def test_has_zones(tmp_path):
    assert _has_zones(tmp_path / "missing.kicad_pcb") is False
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb (footprint))")
    assert _has_zones(pcb) is False
    pcb.write_text("(kicad_pcb (zone (net 1)))")
    assert _has_zones(pcb) is True


# --- routability_board_rules: the netclass readers -----------------------------------------------

def _pro(classes) -> str:
    return json.dumps({"net_settings": {"classes": classes}})


def test_default_netclass_by_stem_then_by_single_sibling(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    assert _default_netclass(pcb) is None                           # nothing at all
    (tmp_path / "other.kicad_pro").write_text(_pro([{"name": "Default", "clearance": 0.1}]))
    assert _default_netclass(pcb) == {"name": "Default", "clearance": 0.1}   # lone sibling
    (tmp_path / "second.kicad_pro").write_text(_pro([{"name": "Default"}]))
    assert _default_netclass(pcb) is None                           # two siblings: ambiguous
    (tmp_path / "b.kicad_pro").write_text(_pro([{"name": "Power"}, {"name": "Default", "x": 1}]))
    assert _default_netclass(pcb) == {"name": "Default", "x": 1}    # the stem match wins
    assert _default_netclass(tmp_path / "nowhere" / "b.kicad_pcb") is None


@pytest.mark.parametrize("text", ["not json", "[]", json.dumps({"net_settings": {"classes": {}}}),
                                  _pro([{"name": "Power"}])])
def test_default_netclass_never_raises_on_a_malformed_project(tmp_path, text):
    (tmp_path / "b.kicad_pro").write_text(text)
    assert _default_netclass(tmp_path / "b.kicad_pcb") is None


def test_netclass_rule_readers_cast_numbers_and_drop_anything_else(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    assert _board_netclass_rules(pcb) == (None, None)
    assert _board_diff_pair_rules(pcb) == (None, None)
    (tmp_path / "b.kicad_pro").write_text(_pro([{
        "name": "Default", "clearance": 0.15, "track_width": "0.2",
        "diff_pair_gap": 0.1, "diff_pair_width": 0.2}]))
    assert _board_netclass_rules(pcb) == (0.15, None)               # a string is not a width
    assert _board_diff_pair_rules(pcb) == (0.1, 0.2)


def test_board_net_names_reads_both_kicad_9_and_10_forms(tmp_path):
    assert _board_net_names(tmp_path / "missing.kicad_pcb") == []
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(net 0 "") (net 1 "GND") (net 2 "VBUS")\n'
                   '(pad "1" (net "SW")) (pad "2" (net "GND"))')
    assert _board_net_names(pcb) == ["GND", "SW", "VBUS"]           # sorted, unique, no ""


# --- routability_summary: the parsers ----------------------------------------------------------

def test_decode():
    assert _decode(None) == ""
    assert _decode("já") == "já"
    assert _decode(b"j\xc3\xa1") == "já"
    assert _decode(b"\xff") == "�"                             # replaced, never raised


def test_prune_int_is_none_not_zero_when_absent():
    assert _prune_int("pruned 7 stubs", r"pruned (\d+)") == 7
    assert _prune_int("nothing here", r"pruned (\d+)") is None


def test_parse_json_summary_reads_the_last_line_and_a_torn_last_line_is_none():
    out = "noise\nJSON_SUMMARY: {\"successful\": 1}\nJSON_SUMMARY: {\"successful\": 2}\n"
    assert _parse_json_summary(out) == {"successful": 2}
    assert _parse_json_summary(out + "JSON_SUMMARY: {\"succ") is None
    assert _parse_json_summary("STITCH_SUMMARY: {\"stitched\": 3}", prefix="STITCH_SUMMARY:") \
        == {"stitched": 3}
    assert _parse_json_summary("no summary at all") is None


def test_summary_net_names_and_failed_only():
    s = {"routed_single": ["A", 7], "failed_single": ["B"],
         "failed_multipoint": [{"net_name": "C"}, {"net_name": 3}, "junk"]}
    assert _summary_net_names(s) == {"A", "B", "C"}
    assert _summary_net_names(s, failed_only=True) == {"B", "C"}
    assert _summary_net_names({}) == set()


def test_is_reconcile_subset_needs_routing_keys_and_an_overlap_with_the_open_nets():
    base = {"routed_single": ["A"], "failed_single": ["B"], "failed_multipoint": []}
    assert _is_reconcile_subset(base, {"routed_single": ["B"]})
    assert not _is_reconcile_subset(base, {"stitched": 4})          # a plane-script summary
    assert not _is_reconcile_subset(base, {"routed_single": ["A"]})  # A was never open
    clean = {"routed_single": ["A"], "failed_single": []}
    assert not _is_reconcile_subset(clean, {"routed_single": ["A"]})


def test_merge_rescue_unions_lists_sums_numbers_and_replaces_the_rest():
    base = {"recovered": ["A", "B"], "attempts": 2, "elapsed": 0.1, "ok": True, "mode": "x"}
    sub = {"recovered": ["B", "C"], "attempts": 1, "elapsed": 0.2, "ok": False, "mode": "y",
           "new": 1}
    assert _merge_rescue(base, sub) == {
        "recovered": ["A", "B", "C"], "attempts": 3, "elapsed": pytest.approx(0.3),
        "ok": False, "mode": "y", "new": 1}                          # bools are not summed
    assert _merge_rescue(None, sub) is sub and _merge_rescue(base, None) is base


def test_apply_reconcile_subset_moves_recovered_nets_and_their_counters():
    base = {"routed_single": ["A"], "failed_single": ["B", "C"],
            "failed_multipoint": [{"net_name": "D"}, {"net_name": "E"}],
            "successful": 1, "failed": 4, "rescue": {"recovered": ["A"]}}
    sub = {"routed_single": ["B", "D"], "failed_single": ["C"],
           "failed_multipoint": [{"net_name": "E"}], "successful": 2, "failed": 2,
           "rescue": {"recovered": ["B"]}}
    out = _apply_reconcile_subset(base, sub)
    assert out["routed_single"] == ["A", "B", "D"]
    assert out["failed_single"] == ["C"]
    assert out["failed_multipoint"] == [{"net_name": "E"}]
    assert (out["successful"], out["failed"]) == (3, 2)             # route.py's own arithmetic
    assert out["rescue"] == {"recovered": ["A", "B"]}
    assert base["failed_single"] == ["B", "C"]                      # the input is not mutated
    # without a usable ``successful`` the gain is the recovered count; failed never goes negative
    out = _apply_reconcile_subset({**base, "failed": 1}, {**sub, "successful": True})
    assert (out["successful"], out["failed"]) == (3, 0)


def _summary_line(**kw) -> str:
    return "JSON_SUMMARY: " + json.dumps(kw)


_MARKER = "Final reconciliation: retrying 1 incomplete net(s) against the finished board"
_NOTE = "Note: the JSON_SUMMARY above covers only the reconciliation subset"


@pytest.mark.parametrize("bracket", ["marker", "note", "both"])
def test_reconciled_summary_folds_a_reconciliation_pass_into_the_run(bracket):
    """SR-1074: the last summary line covered 1 retried net; the run routed 3.
    Either of KRT's two anchors — the line before the retry, the note after
    its summary — marks the subset on its own."""
    main = _summary_line(routed_single=["A", "B"], failed_single=["C"], successful=2, failed=1)
    sub = _summary_line(routed_single=["C"], failed_single=[], successful=1, failed=0)
    lines = {"marker": [main, _MARKER, sub], "note": [main, sub, _NOTE],
             "both": [main, _MARKER, sub, _NOTE]}[bracket]
    out = _reconciled_summary("\n".join(lines))
    assert out["routed_single"] == ["A", "B", "C"] and out["failed_single"] == []
    assert (out["successful"], out["failed"]) == (3, 0)


def test_reconciled_summary_needs_an_anchor_to_fold_even_when_the_nets_overlap():
    """Without KRT's marker or note a later summary naming an open net is a
    NEW run's tally (the in-process plane scripts), and replaces."""
    main = _summary_line(routed_single=["A", "B"], failed_single=["C"], successful=2, failed=1)
    sub = _summary_line(routed_single=["C"], failed_single=[], successful=1, failed=0)
    assert _reconciled_summary("\n".join([main, sub]))["routed_single"] == ["C"]


def test_reconciled_summary_lets_a_plane_scripts_own_last_line_replace_the_nested_one():
    stdout = "\n".join([
        _summary_line(routed_single=["A"], failed_single=["C"], successful=1, failed=1),
        _summary_line(planes=2, stitched=5),                          # not bracketed, no net keys
    ])
    assert _reconciled_summary(stdout) == {"planes": 2, "stitched": 5}
    assert _reconciled_summary("nothing") is None
    assert _reconciled_summary("JSON_SUMMARY: {torn\n" + _summary_line(x=1)) == {"x": 1}


def test_reconciled_summary_does_not_fold_a_bracketed_summary_that_names_no_open_net():
    stdout = "\n".join([
        _summary_line(routed_single=["A"], failed_single=[], successful=1, failed=0),
        "Final reconciliation: retrying 0 incomplete net(s)",
        _summary_line(routed_single=["Z"], failed_single=[], successful=1, failed=0),
    ])
    assert _reconciled_summary(stdout)["routed_single"] == ["Z"]     # replaced, not merged


def test_split_net_blocks_concatenates_repeat_attempts_of_one_net():
    stdout = ("[1/3] Routing GND (id=1)\n  ok\n"
              "[2/3 (1 failed)] Routing SW (id=2)\n  Blocking obstacles: GND(1)\n"
              "[3/3 (1 failed)] Routing GND (id=1)\n  re-route\n")
    blocks = _split_net_blocks(stdout)
    assert set(blocks) == {"GND", "SW"}
    assert "ok" in blocks["GND"] and "re-route" in blocks["GND"]
    assert blocks["SW"].strip().endswith("GND(1)")
    assert _split_net_blocks("no headers") == {}


def test_classify_block_placement_vs_congestion_vs_unknown():
    placement = ("Blocking obstacles: SYS(1), VBUS(2)\nBlocking obstacles: SYS(3)\n"
                 "No previously-routed nets blocking; boxed in by static obstacles\n"
                 "  Hint: move C3 away from U1\n")
    got = _classify_block(placement)
    assert got["kind"] == "placement" and got["blockers"] == ["SYS", "VBUS"]
    assert got["blocker_counts"] == {"SYS": 4, "VBUS": 2}
    assert got["hint"] == "move C3 away from U1"
    congestion = "Static blockers: pads\n2 previously-routed nets blocking: GND, SW\n"
    assert _classify_block(congestion)["kind"] == "congestion"       # congestion outranks static
    assert _classify_block("failed, no reason given") == {
        "blockers": [], "blocker_counts": {}, "kind": "unknown", "hint": None}


def test_sub_rule_rescued_and_failed_net_to_dict():
    assert _sub_rule_rescued({}) == []
    assert _sub_rule_rescued({"rescue": {"recovered": ["A", 3, "B"]}}) == ["A", "B"]
    fn = FailedNet(net="A", multipoint=False)
    assert fn.to_dict() == {"net": "A", "multipoint": False, "failed_pads": [], "stuck_at": [],
                            "blockers": [], "blocking_objects": [], "blocker_kind": "unknown",
                            "krt_verdict": None, "placement_bound": None,
                            "placement_bound_reason": None, "boxed_by": None, "stable": None,
                            "hint": None}


def test_merge_failures_folds_a_sub_rule_rescue_back_into_the_failure_set():
    summary = {
        "failed_single": ["SW"],
        "failed_multipoint": [{"net_name": "GND", "failed_pads": [
            {"component_ref": "C1", "pad_number": "2", "x": 1.0, "y": 2.0}]}],
        "rescue": {"recovered": ["FB", "SW"]},                       # SW is listed twice: once
    }
    blocks = {"SW": "boxed in by static obstacles\n  Static blockers: pads: VIN (C1)",
              "FB": "1 previously-routed nets blocking"}
    out = _merge_failures(summary, blocks)
    assert [f.net for f in out] == ["SW", "GND", "FB"]
    sw, gnd, fb = out
    assert sw.placement_bound and sw.blocker_kind == "placement" and not sw.multipoint
    assert sw.blockers == ["VIN"]                                   # SR-2041: True needs a name
    bare = _merge_failures({"failed_single": ["SW"]}, {"SW": "boxed in by static obstacles"})[0]
    assert bare.placement_bound is None and bare.blocker_kind == "unknown"
    assert gnd.multipoint
    assert gnd.failed_pads == [{"component": "C1", "pad": "2", "pos_mm": [1.0, 2.0]}]
    assert gnd.blocker_kind == "unknown"                            # no text block for it
    assert fb.blocker_kind == "congestion" and not fb.placement_bound
