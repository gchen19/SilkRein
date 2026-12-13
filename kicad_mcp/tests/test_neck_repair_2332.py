"""SR-2332: tracks Freerouting's fanout stage necked under the board's
``min_track_width`` are widened back to it — only where DRC adds no error."""
import json

import pytest

from kicad_mcp.autorouter.neck_repair import (
    repair_sub_min_tracks,
    sub_min_tracks,
    widen_sub_min_tracks,
)

_HEAD = '(kicad_pcb\n\t(version 20241229)\n'


def _seg(uid, x0, x1, w, y=10.0, net='"+3V0"', locked=False):
    lk = "\t\t(locked yes)\n" if locked else ""
    return (f'\t(segment\n\t\t(start {x0} {y})\n\t\t(end {x1} {y})\n\t\t(width {w})\n'
            f'\t\t(layer "B.Cu")\n{lk}\t\t(net {net})\n\t\t(uuid "{uid}")\n\t)\n')


def _board(*segs):
    return _HEAD + "".join(segs) + ")\n"


def test_finds_only_new_unlocked_sub_min_segments():
    given = _board(_seg("aa01", 0, 1, 0.15))            # the user's own neck
    routed = _board(_seg("aa02", 0, 1, 0.15),           # same shape -> the user's
                    _seg("f1", 2, 3, 0.15),
                    _seg("f2", 4, 5, 0.2),
                    _seg("f3", 6, 7, 0.1, locked=True))
    found = sub_min_tracks(routed, given, 0.2)
    assert [t["uuid"] for t in found] == ["f1"]
    assert found[0]["width"] == 0.15


def test_widen_rewrites_only_the_named_blocks():
    routed = _board(_seg("a", 0, 1, 0.15), _seg("b", 2, 3, 0.15), _seg("c", 4, 5, 0.3))
    found = sub_min_tracks(routed, _HEAD + ")\n", 0.2)
    out = widen_sub_min_tracks(routed, found, 0.2, only={"b"})
    assert out == _board(_seg("a", 0, 1, 0.15), _seg("b", 2, 3, 0.2), _seg("c", 4, 5, 0.3))


def _grader(blame_when_wide):
    """A DRC stand-in: one `clearance` error naming each uuid in
    ``blame_when_wide`` that is at 0.2 mm on the board it is handed, and a
    `track_width` error for every 0.15 mm segment."""
    calls = []

    def grade(board):
        text = board.read_text()
        calls.append(text)
        vs = []
        for uid in ("a", "b"):
            wide = f'(width 0.2)\n\t\t(layer "B.Cu")\n\t\t(net "+3V0")\n\t\t(uuid "{uid}")' in text
            if wide and uid in blame_when_wide:
                vs.append({"type": "clearance", "severity": "error",
                           "items": [{"uuid": uid}, {"uuid": "pad"}]})
            if not wide:
                vs.append({"type": "track_width", "severity": "error",
                           "items": [{"uuid": uid}]})
        return {"violations": vs, "unconnected_items": []}
    return grade, calls


def test_repair_widens_all_when_drc_adds_nothing(tmp_path):
    pin, routed = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    pin.write_text(_HEAD + ")\n")
    routed.write_text(_board(_seg("a", 0, 1, 0.15), _seg("b", 2, 3, 0.15)))
    grade, calls = _grader(set())
    info = repair_sub_min_tracks(pin, routed, 0.2, grade, tmp_path)
    assert info["adopted"] and info["widened"] == 2 and info["kept_narrow"] == []
    assert len(calls) == 2                      # baseline + one candidate
    assert routed.read_text().count("(width 0.2)") == 2


def test_repair_keeps_a_conflicting_track_at_router_width(tmp_path):
    pin, routed = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    pin.write_text(_HEAD + ")\n")
    routed.write_text(_board(_seg("a", 0, 1, 0.15), _seg("b", 2, 3, 0.15)))
    grade, _ = _grader({"b"})
    info = repair_sub_min_tracks(pin, routed, 0.2, grade, tmp_path)
    assert info["adopted"] and info["widened"] == 1 and info["kept_narrow"] == ["b"]
    assert info["added_by_round"] == [{"clearance": 1}]
    assert routed.read_text() == _board(_seg("a", 0, 1, 0.2), _seg("b", 2, 3, 0.15))


def test_repair_unblamed_error_leaves_board_untouched(tmp_path):
    pin, routed = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    pin.write_text(_HEAD + ")\n")
    original = _board(_seg("a", 0, 1, 0.15))
    routed.write_text(original)
    n = {"i": 0}

    def grade(board):
        n["i"] += 1          # every candidate grows a starved thermal nobody names
        return {"violations": [{"type": "starved_thermal", "severity": "error",
                                "items": [{"uuid": "zone"}]}] * (n["i"] > 1)}
    info = repair_sub_min_tracks(pin, routed, 0.2, grade, tmp_path)
    assert not info["adopted"] and info["widened"] == 0 and info["kept_narrow"] == ["a"]
    assert routed.read_text() == original


def test_no_sub_min_track_grades_nothing(tmp_path):
    pin, routed = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    pin.write_text(_HEAD + ")\n")
    routed.write_text(_board(_seg("a", 0, 1, 0.2)))

    def grade(board):
        pytest.fail("no DRC when nothing is necked")
    info = repair_sub_min_tracks(pin, routed, 0.2, grade, tmp_path)
    assert info == {"found": 0, "widened": 0, "kept_narrow": [], "min_track_mm": 0.2,
                    "rounds": 0, "adopted": False}
    json.dumps(info)


def _stage(tmp_path, monkeypatch, name, version, options=None):
    from types import SimpleNamespace

    from kicad_mcp.autorouter import neck_repair as nr
    from kicad_mcp.autorouter.orchestrator import _AutoroutePass
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_HEAD + ")\n")
    (tmp_path / "b.kicad_pro").write_text(json.dumps(
        {"board": {"design_settings": {"rules": {"min_track_width": 0.2}}}}))
    seen = []
    monkeypatch.setattr(nr, "repair_sub_min_tracks",
                        lambda *a, **k: seen.append(a) or {"found": 1})
    p = SimpleNamespace(options=options or {}, pcb=pcb, cli=None, workdir=tmp_path,
                        pcb_out_tmp=pcb, neck_repair_info=None,
                        backend=SimpleNamespace(name=name, version=version))
    _AutoroutePass.neck_repair(p)
    return p, seen


def test_stage_runs_on_fanout_jars_only(tmp_path, monkeypatch):
    p, seen = _stage(tmp_path, monkeypatch, "freerouting-jar", "2.5.0")
    assert p.neck_repair_info == {"found": 1} and seen[0][2] == 0.2
    for name, ver, opts in (("freerouting-jar", "2.2.4", None),
                            ("freerouting-jar", "unknown", None),
                            ("krt", "0.22.0", None),
                            ("freerouting-jar", "2.5.0", {"neck_repair": False})):
        p, seen = _stage(tmp_path, monkeypatch, name, ver, opts)
        assert p.neck_repair_info is None and not seen, (name, ver, opts)
