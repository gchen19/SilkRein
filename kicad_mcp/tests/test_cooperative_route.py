"""Capability-dispatched cooperative routing (phase18 #1, lead 4).

The novel logic is the *dispatch + orchestration*: Freerouting routes the
board, the KRT diagnosis classifies the residual, KRT finishes the
congestion-class nets, placement-bound nets are reported as needing placement.
These tests drive the whole flow deterministically via fake backends + patched
DRC/diagnosis (FR live is covered by test_phase_6b_autoroute and is jdk25-gated;
the cooperative *control flow* is what matters here). Plus hermetic
``_partition_residual`` cases.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.autorouter import cooperative as coop
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.cooperative import (
    _partition_residual, cooperative_route, krt_finish_residual, poured_plane_nets,
)


# --- hermetic dispatch logic ------------------------------------------------


def test_partition_excludes_only_placement_bound():
    diag = {"ok": True, "placement_bound": ["PMID", "BAT"],
            "failed": [{"net": "PMID", "blocker_kind": "placement"},
                       {"net": "SDA", "blocker_kind": "congestion"}]}
    p = _partition_residual(["PMID", "BAT", "SDA", "VOUT"], diag)
    assert p["needs_placement"] == ["PMID", "BAT"]
    assert set(p["finish"]) == {"SDA", "VOUT"}        # VOUT: KRT could route it
    assert p["detail"]["SDA"] == "congestion" and p["detail"]["VOUT"] == "routable"


def test_partition_when_diagnosis_unavailable_everything_finishable():
    p = _partition_residual(["A", "B"], {"ok": False, "available": False})
    assert p["finish"] == ["A", "B"] and p["needs_placement"] == []


# --- orchestration flow (fake backends, patched DRC/diagnosis) --------------


class _FakeBackend:
    def __init__(self, name, version="x", available=(True, ""), route_ok=True):
        self.name, self.version = name, version
        self._av, self._ok = available, route_ok

    def available(self):
        return self._av

    def route_pcb(self, pcb_in, pcb_out, **kw):
        Path(pcb_out).write_text("(kicad_pcb)")   # produce the output artifact
        return AutorouterResult(ok=self._ok, backend=self.name,
                                pcb_out=Path(pcb_out),
                                reason=None if self._ok else "boom")


class _Cli:
    """SR-1903: ``cooperative_route`` now GRADES the boards it ships (the SR-1864
    adoption gate), so the flow tests hand it a DRC instead of letting the real
    kicad-cli read the fakes' ``(kicad_pcb)`` stubs. ``unconnected`` maps a
    board-name suffix to its unconnected count (default 0, no errors)."""

    def __init__(self, unconnected: dict | None = None):
        self.unconnected = unconnected or {}

    def drc(self, board, **kw):
        from types import SimpleNamespace
        n = next((v for k, v in self.unconnected.items() if Path(board).name.endswith(k)), 0)
        return SimpleNamespace(report={"violations": [],
                                       "unconnected_items": [{} for _ in range(n)]})

    def refill_zones(self, board, **kw):
        pass


def _patch_drc(monkeypatch, *residual_sequences):
    """Make list_unrouted_nets return successive residual sets per call."""
    seq = iter(residual_sequences)

    def fake(pcb, cli=None):
        return {"nets": [{"name": n} for n in next(seq)]}
    monkeypatch.setattr(coop, "list_unrouted_nets", fake)


def test_fr_unavailable_stops_early(tmp_path):
    fr = _FakeBackend("fr", available=(False, "no java"))
    out = cooperative_route(tmp_path / "b.kicad_pcb", out_pcb=tmp_path / "o.kicad_pcb",
                            fr_backend=fr, krt_backend=_FakeBackend("krt"))
    assert out["ok"] is False and out["stage"] == "freerouting_unavailable"


def test_fr_closes_everything(tmp_path, monkeypatch):
    _patch_drc(monkeypatch, [])                       # no residual after FR
    out = cooperative_route(
        tmp_path / "b.kicad_pcb", out_pcb=tmp_path / "o.kicad_pcb",
        fr_backend=_FakeBackend("fr"), krt_backend=_FakeBackend("krt"), cli=_Cli())
    assert out["ok"] and out["stage"] == "fr_complete"
    assert out["final_residual_count"] == 0
    assert out["drc_clean"] is True                   # SR-1903: the verdict rides along


def test_all_placement_bound_skips_finish(tmp_path, monkeypatch):
    _patch_drc(monkeypatch, ["PMID", "BAT"])          # FR residual
    monkeypatch.setattr(coop, "diagnose_routability", lambda *a, **k: {
        "ok": True, "placement_bound": ["PMID", "BAT"],
        "failed": [{"net": "PMID", "blocker_kind": "placement"},
                   {"net": "BAT", "blocker_kind": "placement"}]})
    out = cooperative_route(
        tmp_path / "b.kicad_pcb", out_pcb=tmp_path / "o.kicad_pcb",
        fr_backend=_FakeBackend("fr"), krt_backend=_FakeBackend("krt"),
        cli=_Cli({"o.coopcount.kicad_pcb": 2}))
    assert out["stage"] == "all_placement_bound"
    assert out["finish_attempted"] == [] and out["needs_placement"] == ["PMID", "BAT"]
    assert out["final_residual_count"] == 2           # unchanged — router can't help


def test_krt_finishes_congestion_residual(tmp_path, monkeypatch):
    # FR leaves [PMID, SDA]; PMID placement-bound, SDA congestion; after KRT
    # finishes, only PMID remains.
    _patch_drc(monkeypatch, ["PMID", "SDA"], ["PMID"])
    monkeypatch.setattr(coop, "diagnose_routability", lambda *a, **k: {
        "ok": True, "placement_bound": ["PMID"],
        "failed": [{"net": "PMID", "blocker_kind": "placement"},
                   {"net": "SDA", "blocker_kind": "congestion"}]})
    out = cooperative_route(
        tmp_path / "b.kicad_pcb", out_pcb=tmp_path / "o.kicad_pcb",
        fr_backend=_FakeBackend("fr"), krt_backend=_FakeBackend("krt"),
        route_nets=["*", "!GND"],
        cli=_Cli({"o.coopcount.kicad_pcb": 2, "o.finished.coopcount.kicad_pcb": 1}))
    assert out["stage"] == "krt_finished"
    assert out["adoption"]["adopted"] is True         # SR-1903: fewer open, no added error
    assert out["finish_attempted"] == ["SDA"]         # PMID excluded (placement)
    assert out["closed"] == ["SDA"]
    assert out["final_residual"] == ["PMID"] and out["needs_placement"] == ["PMID"]
    assert out["pcb_out"].endswith(".finished.kicad_pcb")


def test_krt_unavailable_returns_fr_board_unclassified(tmp_path, monkeypatch):
    _patch_drc(monkeypatch, ["PMID"])
    out = cooperative_route(
        tmp_path / "b.kicad_pcb", out_pcb=tmp_path / "o.kicad_pcb",
        fr_backend=_FakeBackend("fr"),
        krt_backend=_FakeBackend("krt", available=(False, "no krt")),
        cli=_Cli({"o.coopcount.kicad_pcb": 1}))
    assert out["ok"] and out["stage"] == "krt_unavailable"
    assert out["final_residual"] == ["PMID"]


# --- poured_plane_nets (the main-pipeline plane auto-exclusion) --------------


def test_poured_plane_nets_recognizes_both_zone_dialects(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb\n'
        '  (zone (net 1) (net_name "GND") (layer "In1.Cu"))\n'      # emitter form
        '  (zone (net 2) (net_name "VIN") (layer "In2.Cu"))\n'
        '  (zone (net "VOUT") (layer "B.Cu"))\n'                     # SES name-form
        '  (zone (net 0) (name "keepout") (layer "F.Cu"))\n'         # keep-out: no net
        ')\n')
    assert poured_plane_nets(pcb) == ["GND", "VIN", "VOUT"]          # keep-out excluded


def test_poured_plane_nets_missing_file_is_empty(tmp_path):
    assert poured_plane_nets(tmp_path / "nope.kicad_pcb") == []


# --- krt_finish_residual (finish-only on an already-routed board) ------------
#
# The finish half of cooperative_route, factored so orchestrator.autoroute can
# augment an FR route WITHOUT re-running Freerouting. Same control flow, fake
# backends + patched DRC/diagnosis.


def test_finish_already_complete_is_noop(tmp_path, monkeypatch):
    _patch_drc(monkeypatch, [])                        # no residual on the routed board
    out = krt_finish_residual(tmp_path / "routed.kicad_pcb",
                              krt_backend=_FakeBackend("krt"))
    assert out["ok"] and out["stage"] == "already_complete"
    assert out["finished"] is False


def test_finish_krt_unavailable_degrades(tmp_path, monkeypatch):
    _patch_drc(monkeypatch, ["PMID"])
    out = krt_finish_residual(
        tmp_path / "routed.kicad_pcb",
        krt_backend=_FakeBackend("krt", available=(False, "not built")))
    assert out["ok"] is False and out["stage"] == "krt_unavailable"
    assert out["finished"] is False and out["final_residual"] == ["PMID"]


def test_finish_all_placement_bound_is_noop(tmp_path, monkeypatch):
    _patch_drc(monkeypatch, ["PMID"])
    monkeypatch.setattr(coop, "diagnose_routability", lambda *a, **k: {
        "ok": True, "placement_bound": ["PMID"],
        "failed": [{"net": "PMID", "blocker_kind": "placement"}]})
    out = krt_finish_residual(tmp_path / "routed.kicad_pcb",
                              krt_backend=_FakeBackend("krt"))
    assert out["stage"] == "all_placement_bound"
    assert out["finished"] is False and out["needs_placement"] == ["PMID"]


def test_finish_closes_congestion_residual(tmp_path, monkeypatch):
    routed = tmp_path / "routed.kicad_pcb"
    routed.write_text("(kicad_pcb)")
    _patch_drc(monkeypatch, ["PMID", "SDA"], ["PMID"])  # before finish, after finish
    monkeypatch.setattr(coop, "diagnose_routability", lambda *a, **k: {
        "ok": True, "placement_bound": ["PMID"],
        "failed": [{"net": "PMID", "blocker_kind": "placement"},
                   {"net": "SDA", "blocker_kind": "congestion"}]})
    out = krt_finish_residual(routed, out_pcb=tmp_path / "fin.kicad_pcb",
                              krt_backend=_FakeBackend("krt"),
                              route_nets=["*", "!GND"])
    assert out["stage"] == "krt_finished" and out["finished"] is True
    assert out["closed"] == ["SDA"]
    assert out["final_residual"] == ["PMID"] and out["needs_placement"] == ["PMID"]
