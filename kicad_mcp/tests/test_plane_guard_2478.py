"""SR-2478 — an adopted batch finish ships no signal track on a plane layer.

On solar_charger KRT was handed ``--layer-costs -1`` on In1.Cu and In2.Cu and
still laid VBUS across the In1.Cu GND plane (3 tracks) and
``TPS61235P_SW`` on In2.Cu (7); that finish was adopted, and the SR-1824
warning named the tracks while they shipped. The batch finish now puts every
net it gave a signal track on a plane layer back to its Freerouting copper
before it is judged (:func:`finish_adoption.judge_finish_off_planes`), and the
per-net fallback (SR-2472) refuses such a net through the same reader
(:func:`plane_layers.signal_tracks_added_by_net`).

Route-free and JVM-free: the guard, the grade is a fake that counts copper.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import finish_adoption as fa
from kicad_mcp.autorouter import orchestrator
from kicad_mcp.autorouter import plane_layers as pl

from .test_plane_layers_1824 import (  # noqa: F401
    PLANES,
    CapturingBackend,
    _four_layer,
    no_ses_import,
)


def _seg(layer: str, net: str, x: float, uid: int) -> str:
    return (f'\t(segment\n\t\t(start {x} 40)\n\t\t(end {x + 2} 40)\n\t\t(width 0.2)\n'
            f'\t\t(layer "{layer}")\n\t\t(net {net})\n'
            f'\t\t(uuid "00000000-0000-4000-8000-{uid:012d}")\n\t)\n')


def _with(board: Path, out: Path, *segs: str) -> Path:
    text = board.read_text()
    end = text.rstrip().rfind(")")
    out.write_text(text[:end] + "".join(segs) + ")\n")
    return out


def _grade_by_copper(start: int = 5):
    """A refilled-DRC stand-in: no errors, and one unconnected item fewer for
    every track on the board (so any copper the finish keeps "routes more")."""
    def grade(board: Path) -> dict:
        n = len(fa._copper_spans(Path(board).read_text()))
        return {"violations": [], "unconnected_items": [{}] * max(0, start - n)}
    return grade


# --------------------------------------------------------------------------
# the shared reader
# --------------------------------------------------------------------------

def test_only_foreign_nets_added_on_a_plane_layer_are_signal_tracks(tmp_path):
    board = _four_layer(tmp_path / "fr.kicad_pcb", zones=PLANES)
    before = _with(board, tmp_path / "before.kicad_pcb", _seg("In2.Cu", '2 "VOUT"', 90, 1))
    after = _with(board, tmp_path / "after.kicad_pcb",
                  _seg("In2.Cu", '2 "VOUT"', 90, 1),      # already there: not added
                  _seg("In2.Cu", '2 "VOUT"', 93, 2),      # added, foreign to the VIN plane
                  _seg("In1.Cu", '"VIN"', 96, 3),         # VIN on the GND plane: foreign
                  _seg("In1.Cu", "3", 99, 4),             # GND on its own plane: merges
                  _seg("In2.Cu", '1 "VIN"', 102, 5),      # VIN on its own plane: merges
                  _seg("F.Cu", '2 "VOUT"', 105, 6))       # not a plane layer
    info = pl.detect_plane_layers(board)
    assert pl.signal_tracks_added_by_net(info, before, after) == {
        "VIN": {"In1.Cu": 1}, "VOUT": {"In2.Cu": 1}}
    assert pl.signal_tracks_added_by_net(info, after, after) == {}
    assert pl.signal_tracks_added_by_net({"layers": []}, before, after) == {}


# --------------------------------------------------------------------------
# the batch judge
# --------------------------------------------------------------------------

def test_the_batch_finish_puts_its_plane_layer_nets_back_before_it_is_judged(tmp_path):
    """The net that strayed goes back WHOLE (its F.Cu track too); the rest of
    the finish is judged and adopted on a fresh grade of what ships."""
    fr = _four_layer(tmp_path / "fr.kicad_pcb", zones=PLANES)
    fin = _with(fr, tmp_path / "fin.kicad_pcb",
                _seg("In2.Cu", '2 "VOUT"', 90, 1), _seg("F.Cu", '2 "VOUT"', 93, 2),
                _seg("B.Cu", '1 "VIN"', 96, 3))
    graded: list[str] = []
    grade = _grade_by_copper()

    def spy(board):
        graded.append(Path(board).name)
        return grade(board)

    adopt, summary = fa.judge_finish_off_planes(
        fr, fin, fr_report=grade(fr), grade=spy, workdir=tmp_path,
        plane_info=pl.detect_plane_layers(fr))
    assert adopt is not None and adopt.name == "fin.offplanes.kicad_pcb"
    assert graded == ["fin.offplanes.kicad_pcb"]          # the stripped board, nothing else
    assert summary["plane_layer_guard"] == {
        "layers": ["In1.Cu", "In2.Cu"], "nets": {"VOUT": {"In2.Cu": 1}},
        "rolled_back_nets": ["VOUT"]}
    shipped = fa.copper_by_net(adopt.read_text())
    assert set(shipped) == {"VIN"}                        # VOUT's F.Cu track went with it
    assert summary["finish_unrouted"] == summary["finished_unrouted"] == 4
    assert pl.signal_tracks_added_by_net(pl.detect_plane_layers(fr), fr, adopt) == {}


def test_a_finish_that_only_strayed_onto_a_plane_is_refused(tmp_path):
    fr = _four_layer(tmp_path / "fr.kicad_pcb", zones=PLANES)
    fin = _with(fr, tmp_path / "fin.kicad_pcb", _seg("In1.Cu", '2 "VOUT"', 90, 1))
    grade = _grade_by_copper()
    adopt, summary = fa.judge_finish_off_planes(
        fr, fin, fr_report=grade(fr), grade=grade, workdir=tmp_path,
        plane_info=pl.detect_plane_layers(fr))
    assert adopt is None and "routes no more" in summary["rejected_reason"]
    assert summary["plane_layer_guard"]["rolled_back_nets"] == ["VOUT"]


def test_the_opt_in_and_a_plane_less_board_are_judged_exactly_as_before(tmp_path):
    fr = _four_layer(tmp_path / "fr.kicad_pcb", zones=PLANES)
    fin = _with(fr, tmp_path / "fin.kicad_pcb", _seg("In2.Cu", '2 "VOUT"', 90, 1))
    grade = _grade_by_copper()
    for info in (None, {"layers": []}):
        adopt, summary = fa.judge_finish_off_planes(
            fr, fin, fr_report=grade(fr), grade=grade, workdir=tmp_path, plane_info=info)
        assert adopt == fin and "plane_layer_guard" not in summary
        assert summary == fa.judge_finish(fr, fin, fr_report=grade(fr), grade=grade,
                                          workdir=tmp_path)[1]


def test_a_judged_board_that_still_carries_plane_tracks_is_refused(tmp_path, monkeypatch):
    """The backstop: should anything hand back a board with a signal track on a
    plane layer after the strip, it is refused rather than shipped."""
    fr = _four_layer(tmp_path / "fr.kicad_pcb", zones=PLANES)
    fin = _with(fr, tmp_path / "fin.kicad_pcb", _seg("In2.Cu", '2 "VOUT"', 90, 1))
    monkeypatch.setattr(fa, "judge_finish", lambda fr_board, cand, **kw: (fin, {}))
    adopt, summary = fa.judge_finish_off_planes(
        fr, fin, fr_report={}, grade=_grade_by_copper(), workdir=tmp_path,
        plane_info=pl.detect_plane_layers(fr))
    assert adopt is None
    assert summary["plane_layer_guard"]["left_after_judging"] == {"VOUT": {"In2.Cu": 1}}
    assert "SR-1824" not in summary["rejected_reason"]


# --------------------------------------------------------------------------
# the seam: autoroute(cooperative=True)
# --------------------------------------------------------------------------

def _coop(tmp_path, monkeypatch, **kw):
    """``autoroute(cooperative=True)`` with a KRT finish that adds a VOUT track
    on In2.Cu and a VIN track on B.Cu, graded by copper count."""
    from kicad_mcp.autorouter import cooperative as coop_mod

    def fake_finish(routed, *, out_pcb, **_):
        _with(Path(routed), Path(out_pcb), _seg("In2.Cu", '2 "VOUT"', 90, 1),
              _seg("B.Cu", '1 "VIN"', 96, 3))
        return {"stage": "krt_finished", "finished": True, "pcb_out": str(out_pcb)}

    grade = _grade_by_copper()

    class Cli:
        def drc(self, board, **_):
            return SimpleNamespace(report=grade(board))

        def refill_zones(self, board, **_):
            pass

    monkeypatch.setattr(coop_mod, "krt_finish_residual", fake_finish)
    monkeypatch.setattr(orchestrator, "KiCadCli", Cli)
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    return orchestrator.autoroute(board, CapturingBackend(), verify=False, cooperative=True,
                                  out_pcb=tmp_path / "out.kicad_pcb", **kw)


@pytest.mark.usefixtures("no_ses_import")
def test_autoroute_cooperative_ships_no_signal_track_on_a_plane(tmp_path, monkeypatch):
    r = _coop(tmp_path, monkeypatch)
    coop = r["cooperative"]
    assert coop["adopted"] is True
    assert coop["plane_layer_guard"]["rolled_back_nets"] == ["VOUT"]
    assert r["plane_layers"]["signal_segments_on_plane_layers"] == 0
    assert not any("SR-1824" in w for w in r.get("warnings") or [])


@pytest.mark.usefixtures("no_ses_import")
def test_autoroute_cooperative_opt_in_keeps_the_plane_tracks(tmp_path, monkeypatch):
    r = _coop(tmp_path, monkeypatch, allow_plane_layer_routing=True)
    assert r["cooperative"]["adopted"] is True
    assert "plane_layer_guard" not in r["cooperative"]
    assert r["plane_layers"]["signal_segments_by_plane_layer"]["In2.Cu"] == 1


# --------------------------------------------------------------------------
# the variance: the finish's net list may not hang on the probe's 180 s
# --------------------------------------------------------------------------

def test_the_finish_probe_gets_the_finish_budget_not_its_own_180_s(tmp_path, monkeypatch):
    """On solar the probe takes 200-280 s on a loaded box. At its default 180 s
    it timed out in some runs and not others, and a timed-out probe puts every
    residual net in the finish (BQ25622_CE included) — a different KRT job."""
    from kicad_mcp.autorouter import cooperative as coop_mod
    seen: list[float] = []

    def fake_diag(routed, **kw):
        seen.append(kw.get("timeout_s"))
        return {"ok": False, "available": True, "reason": "KRT timed out after 1s"}

    class Krt:
        version = "stub"

        def available(self):
            return True, None

    monkeypatch.setattr(coop_mod, "diagnose_routability", fake_diag)
    monkeypatch.setattr(coop_mod, "list_unrouted_nets",
                        lambda board, cli=None: {"nets": [{"name": "VOUT"}]})
    fr = _four_layer(tmp_path / "fr.kicad_pcb", zones=PLANES)
    orig = coop_mod._partition_residual       # stop before any routing
    monkeypatch.setattr(coop_mod, "_partition_residual",
                        lambda res, diag: {**orig(res, diag), "finish": []})
    r = coop_mod.krt_finish_residual(fr, krt_backend=Krt(), timeout_s=1234.0, cli=object())
    assert seen == [1234.0]
    assert r["classification"]["diagnosis"] == {"ok": False, "elapsed_s": None,
                                                "reason": "KRT timed out after 1s"}


def test_the_split_reports_whether_it_rests_on_a_finished_probe():
    from kicad_mcp.autorouter.cooperative import _partition_residual
    done = _partition_residual(["A", "B"], {"ok": True, "elapsed_s": 201.5,
                                            "placement_bound": ["B"], "failed": []})
    assert done["finish"] == ["A"] and done["needs_placement"] == ["B"]
    assert done["diagnosis"] == {"ok": True, "elapsed_s": 201.5}
    died = _partition_residual(["A", "B"], {"ok": False, "reason": "KRT timed out after 180.0s"})
    assert died["finish"] == ["A", "B"]
    assert died["diagnosis"]["ok"] is False and "timed out" in died["diagnosis"]["reason"]


def test_the_per_net_fallback_reads_plane_tracks_through_the_same_guard(tmp_path):
    """SR-2472's per-net refusal and the batch strip share one reader: with the
    board's plane info a plane's own net may tap it (as SR-1824 counts), a
    foreign net may not; bare layer names keep counting every track."""
    from kicad_mcp.autorouter.per_net_finish import _plane_tracks_added
    fr = _four_layer(tmp_path / "fr.kicad_pcb", zones=PLANES)
    cand = _with(fr, tmp_path / "c.kicad_pcb", _seg("In1.Cu", "3", 90, 1),   # GND on GND
                 _seg("In2.Cu", '2 "VOUT"', 93, 2))                         # VOUT on VIN
    info = pl.detect_plane_layers(fr)
    assert _plane_tracks_added(fr, cand, info) == {"In2.Cu": 1}
    assert _plane_tracks_added(fr, cand, ("In1.Cu", "In2.Cu")) == {"In1.Cu": 1, "In2.Cu": 1}
    assert _plane_tracks_added(fr, cand, ()) == {}
