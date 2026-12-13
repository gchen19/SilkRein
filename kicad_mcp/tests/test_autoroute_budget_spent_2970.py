"""SR-2970 — ``autoroute``'s ``partial`` is true when the budget ran out in ANY
stage, and ``budget_spent`` names the stage.

Measured (SR-2796): daq_node at ``timeout_s=600`` — Freerouting finished inside
its grant, the cooperative KRT finish ran out the rest, and the result said
``partial: False``, ``timed_out: False`` with ``budget.remaining_s`` 0.0 and
``cooperative.stage: "krt_finish_failed"``. The layout-ruler guard read that
board as a finished route.

Driven on stubs and a fake clock: the real orchestrator and the real
``krt_finish_residual``, a stub Freerouting backend, and a stub KRT whose
finish run spends what it is granted. No router runs.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.autorouter import cooperative as coop
from kicad_mcp.autorouter import deadline as dl
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.budget_spent import budget_spent_stage, stamp_budget_spent


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    real = dl.Deadline
    monkeypatch.setattr(dl, "Deadline", lambda budget_s, clock=c: real(budget_s, clock=clock))
    return c


class _KRT:
    """The finish run: spends ``spend`` of its grant (``None`` = all of it) and
    returns what the real backend returns for that outcome."""
    version = "0.22.0"
    name = "krt"

    def __init__(self, clock, *, spend=None, killed=False):
        self.clock, self.spend, self.killed, self.timeouts = clock, spend, killed, []

    def available(self):
        return True, ""

    def route_pcb(self, pcb, out, nets=None, locked_nets=None, options=None, timeout_s=0.0):
        self.timeouts.append(timeout_s)
        self.clock.t += timeout_s if self.spend is None else self.spend
        if self.killed:                     # routability_backend: cut, no board written
            return AutorouterResult(ok=False, backend="krt", pcb_out=Path(out),
                                    reason=f"KRT timed out after {timeout_s}s with no board",
                                    stats={"timed_out": True, "partial": False})
        shutil.copy(pcb, out)
        return AutorouterResult(ok=True, backend="krt", pcb_out=Path(out),
                                stats={"timed_out": False, "partial": False})


def _route(tmp_path, monkeypatch, clock, krt, *, diag_s=15.0, fr_s=300.0, fin_unc=3):
    """``autoroute(cooperative=True, timeout_s=600)``: FR spends ``fr_s`` and
    leaves 3 unconnected; the diagnosis spends ``diag_s``; ``krt`` finishes,
    leaving ``fin_unc`` (0: the finish is adopted, so no per-net fallback)."""
    from kicad_mcp.autorouter import dsn as dsn_mod
    from kicad_mcp.autorouter import orchestrator
    from tests.test_autoroute_stages_1840 import BOARD, FakeCli, StubBackend
    board = tmp_path / "vd.kicad_pcb"
    shutil.copy(BOARD, board)
    FakeCli.unconnected = {"routed.coopcount.kicad_pcb": 3, "finished.coopcount.kicad_pcb": fin_unc}
    FakeCli.errors, FakeCli.seen = {}, []
    monkeypatch.setattr(orchestrator, "KiCadCli", FakeCli)
    monkeypatch.setattr(dsn_mod, "import_ses", lambda pcb_in, ses, pcb_out=None: {"ok": True})
    monkeypatch.setattr(coop, "KiCadRoutingToolsBackend", lambda: krt)
    monkeypatch.setattr(coop, "list_unrouted_nets", lambda b, cli=None: {"nets": [{"name": "N1"}]})
    monkeypatch.setattr(coop, "_partition_residual",
                        lambda res, d: {"finish": list(res), "needs_placement": []})

    def diagnose(board, route_nets=None, backend=None, timeout_s=0.0, **kw):
        clock.t += min(diag_s, timeout_s)
        return {"failed": [], "placement_bound": []}
    monkeypatch.setattr(coop, "diagnose_routability", diagnose)

    class FR(StubBackend):
        def route(self, dsn_path, out_dir, options=None, timeout_s=600.0):
            clock.t += fr_s
            return super().route(dsn_path, out_dir, options, timeout_s)
    return orchestrator.autoroute(board, FR(), verify=False, cooperative=True,
                                  timeout_s=600.0)


def test_a_finish_killed_at_the_deadline_is_a_partial_board(tmp_path, monkeypatch, clock):
    """The SR-2796 daq_node shape: FR inside its grant, the finish eats the rest."""
    krt = _KRT(clock, killed=True)
    r = _route(tmp_path, monkeypatch, clock, krt)
    assert krt.timeouts == [285.0]                  # 600 - 300 (FR) - 15 (diagnosis)
    assert r["budget"]["remaining_s"] == 0.0
    assert r["timed_out"] is False                  # Freerouting's own: it was not cut
    assert r["cooperative"]["stage"] == "krt_finish_failed"
    assert r["cooperative"]["timed_out"] is True
    assert r["budget_spent"] == "krt_finish"
    assert r["partial"] is True
    assert any("krt_finish stage" in w and "PARTIAL" in w for w in r["warnings"])


def test_a_finish_the_remainder_cannot_hold_is_named(tmp_path, monkeypatch, clock):
    """The diagnosis spends all but 5 s: the finish is not started."""
    krt = _KRT(clock)
    r = _route(tmp_path, monkeypatch, clock, krt, diag_s=295.0)
    assert krt.timeouts == []
    assert r["cooperative"]["stage"] == "budget_spent"
    assert r["cooperative"]["budget_stage"] == "krt_finish"
    assert r["budget_spent"] == "krt_finish" and r["partial"] is True


def test_a_finish_that_completes_at_the_wire_is_not_partial(tmp_path, monkeypatch, clock):
    """``remaining_s`` 0 alone is not a cut: the finish ended on its own, using
    every second it was granted. The clock is not the evidence; the stage is."""
    krt = _KRT(clock)                               # spends its whole grant, then writes
    r = _route(tmp_path, monkeypatch, clock, krt, fin_unc=0)
    assert r["budget"]["remaining_s"] == 0.0
    assert r["cooperative"]["adopted"] is True
    assert r["cooperative"]["timed_out"] is False
    assert r["budget_spent"] is None and r["partial"] is False


def test_a_finished_route_says_none(tmp_path, monkeypatch, clock):
    krt = _KRT(clock, spend=10.0)
    r = _route(tmp_path, monkeypatch, clock, krt, fin_unc=0)
    assert r["budget"]["remaining_s"] > 200
    assert r["budget_spent"] is None and r["partial"] is False
    assert not any("budget_spent" in w for w in r.get("warnings") or [])


# ------------------------------------------------------------- the rule

def test_the_first_cut_stage_is_named():
    d = dl.Deadline(100.0, clock=lambda: 0.0)
    assert budget_spent_stage({}, d) is None
    assert budget_spent_stage({"timed_out": True}, d) == "freerouting"
    d2 = dl.Deadline(10.0, clock=lambda: 0.0)
    d2.grant("fanout")                                     # 10 s < STAGE_MIN_S: skipped
    assert budget_spent_stage({"timed_out": True}, d2) == "fanout"


def test_a_per_net_fallback_the_budget_refused_is_named(tmp_path, monkeypatch, clock):
    """The finish completed at the wire but was not adopted (no fewer open): the
    SR-2472 per-net fallback that would follow has no budget left to start."""
    r = _route(tmp_path, monkeypatch, clock, _KRT(clock))
    assert r["cooperative"]["adopted"] is False
    assert r["budget_spent"] == "per_net_finish" and r["partial"] is True


def test_per_net_stopped_on_its_own_cap_is_not_a_budget_cut():
    """``stopped_by: budget_s`` is the caller's clock only when the route's own
    budget is gone too."""
    coop_ = {"cooperative": {"stage": "krt_finished",
                             "per_net_finish": {"stopped_by": "budget_s"}}}
    t = [0.0]
    d = dl.Deadline(600.0, clock=lambda: t[0])
    assert budget_spent_stage(coop_, d) is None
    t[0] = 595.0
    assert budget_spent_stage(coop_, d) == "per_net_finish"


def test_a_freerouting_cut_keeps_its_own_single_warning():
    r = {"timed_out": True, "partial": True, "warnings": ["Freerouting did not finish"]}
    stamp_budget_spent(r, dl.Deadline(600.0, clock=lambda: 0.0))
    assert r["budget_spent"] == "freerouting" and r["partial"] is True
    assert r["warnings"] == ["Freerouting did not finish"]
