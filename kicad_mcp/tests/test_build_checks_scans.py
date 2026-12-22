"""#366 — an emit-block scan that could not read a sheet says so.

* every scan notes an unreadable sheet instead of returning a clean result for it;
* the four ``strict_*`` gates refuse an unread sheet this build wrote, and only report
  one it did not write;
* a sheet of this build that is gone from the output directory is an unread one;
* the selection measurements that answer "none found" when they did not run are
  counted, with their answer unchanged.
"""
from __future__ import annotations

import pytest
from silkroute.authoring.authoring import emit_scans
from silkroute.authoring.authoring.emit_scans import EmitBlockRefusal
from silkroute.authoring.authoring.unread_sheets import noting_unread, unread_warnings
from silkroute.schematic.authoring.sch_gd import run_stats, scoring, ship_lethal_guard

HEAD = '(kicad_sch (version 20250114) (generator "t")'
GOOD = f"{HEAD} (wire (pts (xy 10 10) (xy 20 10))))\n"
BROKEN = {
    "empty": b"",
    "truncated": f'{HEAD} (symbol (lib_id "Device:R") (at 1'.encode(),
    "another-kind-of-file": b"(kicad_pcb (version 20241229))",
    "not-text": b"\xff\xfe\x00\x01",
    "bad-coordinate": (f'{HEAD} (symbol (lib_id "Device:R") (at x y 0) '
                       '(property "Reference" "R1" (at 0 0 0))))').encode(),
}

#: result key → (the scan, the gate it refuses under or None)
SCANS = {
    "lethal_wire_on_pin": (emit_scans._scan_lethal_wire_on_pin, "strict_wire_on_pin"),
    "lethal_net_merge": (emit_scans._scan_net_merge, "strict_net_merge"),
    "lethal_visual_short": (emit_scans._scan_visual_shorts, "strict_visual_short"),
    "lethal_wire_on_body": (emit_scans._scan_lethal_wire_on_body, "strict_wire_on_body"),
    "lethal_other": (emit_scans._scan_lethal_other, None),
    "wire_across_flags": (emit_scans._scan_wires_across_flags, None),
    "stacked_symbols": (emit_scans._scan_stacked_symbols, None),
}
GATED = [k for k, (_scan, gate) in SCANS.items() if gate]


def _run(key: str, out, strict: bool = False):
    scan, gate = SCANS[key]
    return scan(out, strict) if gate else scan(out)


@pytest.fixture
def out(tmp_path):
    (tmp_path / "good.kicad_sch").write_text(GOOD)
    return tmp_path


@pytest.mark.parametrize("key", SCANS)
def test_a_readable_directory_leaves_nothing_unchecked(out, key):
    with noting_unread([out / "good.kicad_sch"]) as unread:
        _run(key, out, strict=True)
    assert unread == [] and unread_warnings(unread) == []


@pytest.mark.parametrize("kind", BROKEN)
@pytest.mark.parametrize("key", SCANS)
def test_a_sheet_the_scan_cannot_read_is_noted_once(out, key, kind):
    bad = out / "bad.kicad_sch"
    bad.write_bytes(BROKEN[kind])
    with noting_unread([bad]) as unread:
        _run(key, out)
    assert [(r["scan"], r["sheet"], r["built"]) for r in unread] == [(key, "bad.kicad_sch", True)]
    assert unread[0]["error"]


@pytest.mark.parametrize("key", GATED)
def test_a_strict_gate_refuses_a_sheet_of_this_build_it_could_not_read(out, key):
    gate = SCANS[key][1]
    bad = out / "bad.kicad_sch"
    bad.write_bytes(BROKEN["truncated"])
    with noting_unread([bad]), pytest.raises(EmitBlockRefusal, match=gate) as exc:
        _run(key, out, strict=True)
    got = exc.value.as_result()
    assert got["ok"] is False and got["refused"] is True and got["gate"] == gate
    assert got[key][0]["sheet"] == "bad.kicad_sch"
    assert got[key][0]["description"].startswith("not checked:")


@pytest.mark.parametrize("key", GATED)
def test_a_strict_gate_only_reports_a_sheet_this_build_did_not_write(out, key):
    (out / "stale.kicad_sch").write_bytes(BROKEN["truncated"])
    with noting_unread([out / "good.kicad_sch"]) as unread:
        _run(key, out, strict=True)
    assert [(r["sheet"], r["built"]) for r in unread] == [("stale.kicad_sch", False)]


@pytest.mark.parametrize("key", SCANS)
def test_a_sheet_this_build_wrote_that_is_gone_is_unread(out, key):
    gone = out / "gone.kicad_sch"
    with noting_unread([out / "good.kicad_sch", gone]) as unread:
        _run(key, out)
    assert [(r["scan"], r["sheet"], r["built"]) for r in unread] == [(key, gone.name, True)]
    if key in GATED:
        with noting_unread([gone]), pytest.raises(EmitBlockRefusal, match=r"gone\.kicad_sch"):
            _run(key, out, strict=True)


def test_a_scan_called_on_its_own_refuses_an_unread_sheet(out):
    (out / "bad.kicad_sch").write_bytes(BROKEN["empty"])
    assert _run("lethal_net_merge", out)["total"] == 0
    with pytest.raises(EmitBlockRefusal):
        _run("lethal_net_merge", out, strict=True)


def test_both_halves_of_the_net_merge_scan_are_noted(out, monkeypatch):
    """The off-wire label half has its own reader, which used to be suppressed."""
    from silkroute.schematic.authoring.sch import offwire_merge

    def boom(_pool):
        msg = "no pool"
        raise RuntimeError(msg)
    monkeypatch.setattr(offwire_merge, "_detect_offwire_label_merge", boom)
    with noting_unread([]) as unread:
        _run("lethal_net_merge", out)
    assert [r["error"] for r in unread] == ["RuntimeError: no pool"]


def test_one_warning_per_sheet_names_its_scans():
    rows = [{"scan": s, "sheet": n, "built": b, "error": "ValueError: x"}
            for n, b in (("a.kicad_sch", True), ("b.kicad_sch", False))
            for s in ("lethal_other", "stacked_symbols")]
    warned = unread_warnings(rows)
    assert len(warned) == 2
    assert all("2 scan(s) (lethal_other, stacked_symbols)" in w for w in warned)
    assert "not written by this build" not in warned[0]
    assert "not written by this build" in warned[1]


# --- selection: "did not look" is counted, the answer stays (0, 0) --------------------

def test_a_netlist_kicad_did_not_give_is_counted(monkeypatch, tmp_path):
    import silkroute.core.authoring.netlist_partition as np_
    monkeypatch.setattr(np_, "check_netlist_partition",
                        lambda _p, _n: {"checked": False, "reason": "no cli"})
    with run_stats.unmeasured() as skipped:
        got = ship_lethal_guard.shipped_partition_counts({"nets": []}, tmp_path / "s")
    assert got == (0, 0) and skipped == {"partition": 1}
    monkeypatch.setattr(np_, "check_netlist_partition",
                        lambda _p, _n: {"checked": True, "merged": [], "split": []})
    with run_stats.unmeasured() as skipped:
        got = ship_lethal_guard.shipped_partition_counts({"nets": []}, tmp_path / "s")
    assert got == (0, 0) and skipped == {}


def test_a_candidate_that_cannot_be_scored_is_counted():
    with run_stats.collecting() as outer:           # the MCP tool's block still counts
        run_stats.bump("pipeline_runs")
        assert scoring._serialized_visual(None, None) == (0, 0)
        with run_stats.unmeasured() as skipped:
            assert scoring._serialized_visual(None, None) == (0, 0)
    assert skipped == {"visual_short": 1}           # and not the one before the block
    assert outer == {"pipeline_runs": 1, run_stats.UNMEASURED["visual_short"]: 2}


def test_a_shipped_sheet_the_guard_cannot_count_is_counted(monkeypatch):
    """The pick stays, and the build can say nobody looked at it."""
    def guard():
        return ship_lethal_guard.guard_ship({"parts": [], "nets": []}, {"a": 1}, "RES",
                                            incumbents=[{}], ship=lambda _c: "X")
    with run_stats.unmeasured() as skipped:
        assert guard() == ({"a": 1}, "RES")
    assert skipped == {"ship_lethal": 1}
    monkeypatch.setattr(ship_lethal_guard, "shipped_lethal_kinds", lambda *_a: {})
    with run_stats.unmeasured() as skipped:
        assert guard() == ({"a": 1}, "RES")
    assert skipped == {}


@pytest.mark.parametrize(("name", "clean", "counted"), [
    ("_overlay_short_count", 0, "visual_short"),
    ("_orient_override_metrics", (0, 0, 0, 0, 0), "wire_family"),
    ("_serialized_caption_overlaps", (0, 0), "caption_overlap")])
def test_every_count_that_reads_as_clean_when_it_failed_is_counted(name, clean, counted):
    with run_stats.unmeasured() as skipped:
        assert getattr(scoring, name)(None, None) == clean
    assert skipped == {counted: 1}
