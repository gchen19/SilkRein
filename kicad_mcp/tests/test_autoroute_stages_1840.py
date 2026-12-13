"""SR-1840 — ``orchestrator.autoroute``'s branches, in a fully faked environment.

The SR-1840 record/replay gate (``scratchpad/ar_replay_1840.py``) runs the routing test files
against the real orchestrator. Those tests never take the backend-unavailable exit, an
export or import failure, the zero-margin retry, the fanout pre-pass, the cooperative KRT
finish, the SR-1229 adopted-with-violations verdict, or the SR-751 isolation gate. These tests
reach each one without Freerouting, KRT or kicad-cli:
- a stub backend writes a placeholder SES;
- the SES import is a no-op;
- ``KiCadCli`` is replaced by a scripted DRC;
- the fanout, KRT and isolation hooks are stubbed at the modules the orchestrator imports
  them from.

The design-file export and its clearance/hole guards run for real on a committed 3-part board.
Each test asserts the branch's contract, and under the gate plugin every return is hashed in
full. They pass on the function before its extraction and after.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from kicad_mcp.autorouter import cooperative as coop_mod
from kicad_mcp.autorouter import dsn as dsn_mod
from kicad_mcp.autorouter import fanout_prepass as fanout_mod
from kicad_mcp.autorouter import isolation_dsn as iso_mod
from kicad_mcp.autorouter import orchestrator
from kicad_mcp.autorouter.base import AutorouterResult

BOARD = Path(__file__).resolve().parents[1] / "examples/phase_4a/voltage_divider.kicad_pcb"


class StubBackend:
    """Routes nothing; ``plan`` says which calls succeed (default: all)."""
    name = "stub"

    def __init__(self, plan=(), available=True):
        self.plan, self.calls, self._available = list(plan), [], available

    def available(self):
        return (True, None) if self._available else (False, "stub backend switched off")

    def route(self, dsn_path, out_dir, options=None, timeout_s=600.0):
        self.calls.append(Path(dsn_path).name)
        if self.plan and not self.plan.pop(0):
            return AutorouterResult(ok=False, backend=self.name, reason="stub refused")
        ses = Path(out_dir) / (Path(dsn_path).stem + ".ses")
        ses.write_text("(session stub)\n")
        return AutorouterResult(ok=True, backend=self.name, ses_path=ses, log="stub log",
                                stats={"routed": 1})


class FakeCli:
    """``KiCadCli`` with a scripted DRC: ``unconnected[stem-suffix]`` and ``errors[...]``."""
    unconnected: ClassVar[dict] = {}
    errors: ClassVar[dict] = {}
    seen: ClassVar[list] = []

    def _pick(self, table, name):
        for suffix, v in table.items():
            if name.endswith(suffix):
                return v
        return 0

    def drc(self, board, report_path=None, schematic_parity=False, rules_from=None):
        name = Path(board).name
        FakeCli.seen.append(name)
        n_unc = self._pick(self.unconnected, name)
        errs = self._pick(self.errors, name)
        report = {"violations": [{"type": "track_width", "severity": "error"}] * errs,
                  "unconnected_items": [{"n": i} for i in range(n_unc)]}
        return SimpleNamespace(report=report)

    def refill_zones(self, board, rules_from=None):
        FakeCli.seen.append("refill:" + Path(board).name)


@pytest.fixture
def board(tmp_path, monkeypatch):
    b = tmp_path / "vd.kicad_pcb"
    shutil.copy(BOARD, b)
    FakeCli.unconnected, FakeCli.errors, FakeCli.seen = {}, {}, []
    monkeypatch.setattr(orchestrator, "KiCadCli", FakeCli)
    monkeypatch.setattr(dsn_mod, "import_ses", lambda pcb_in, ses, pcb_out=None: {"ok": True})
    return b


def test_an_unavailable_backend_returns_before_exporting(board):
    backend = StubBackend(available=False)
    assert orchestrator.autoroute(board, backend) == {
        "ok": False, "backend": "stub", "reason": "stub backend switched off"}
    assert backend.calls == []


def test_an_export_failure_is_reported_at_its_stage(board, monkeypatch):
    monkeypatch.setattr(dsn_mod, "export_dsn", lambda pcb, out: {"ok": False, "why": "x"})
    r = orchestrator.autoroute(board, StubBackend())
    assert r == {"ok": False, "backend": "stub", "stage": "export_dsn",
                 "detail": {"ok": False, "why": "x"}}


def test_a_failed_padded_route_retries_once_at_zero_margin(board):
    backend = StubBackend(plan=[False, True])
    r = orchestrator.autoroute(board, backend, verify=False)
    assert backend.calls == ["vd.dsn", "vd.m0.dsn"]
    assert r["ok"] is True
    assert (r["clearance_margin_um_used"], r["margin_fallback_used"]) == (0.0, True)
    # SR-2203: the DSN that routed (the m0 one) is kept beside the routed board
    assert r["dsn_path"].endswith("vd.routed.dsn") and Path(r["dsn_path"]).exists()


def test_a_route_that_fails_at_both_margins_is_reported(board):
    backend = StubBackend(plan=[False, False])
    r = orchestrator.autoroute(board, backend)
    assert r["stage"] == "route" and r["ok"] is False
    assert (r["clearance_margin_um_used"], r["margin_fallback_used"]) == (5.0, False)
    assert r["backend_result"]["reason"] == "stub refused"


def test_no_retry_when_the_fallback_is_off(board):
    backend = StubBackend(plan=[False, True])
    r = orchestrator.autoroute(board, backend, margin_fallback=False)
    assert backend.calls == ["vd.dsn"] and r["stage"] == "route"


def test_an_import_failure_is_reported_at_its_stage(board, monkeypatch):
    monkeypatch.setattr(dsn_mod, "import_ses",
                        lambda pcb_in, ses, pcb_out=None: {"ok": False, "error": "bad ses"})
    r = orchestrator.autoroute(board, StubBackend())
    assert r["stage"] == "import_ses" and r["detail"] == {"ok": False, "error": "bad ses"}
    assert r["backend_result"]["log"] == "stub log"


def test_a_clean_route_ships_the_board_and_its_verdict(board, tmp_path):
    out = tmp_path / "out" / "routed.kicad_pcb"
    r = orchestrator.autoroute(board, StubBackend(), out_pcb=out)
    assert r["ok"] is True and Path(r["pcb_out"]) == out.resolve() and out.exists()
    assert r["drc_clean"] is True and r["drc_errors_added_by_type"] == {}
    assert r["drc_delta"]["totals"] == {"before": 0, "after": 0, "net": 0}
    assert FakeCli.seen == ["vd.kicad_pcb", "vd.routed.kicad_pcb"]


def test_the_fanout_prepass_feeds_fixed_copper_and_is_stamped(board, monkeypatch):
    stamped, augmented = [], []
    fo = SimpleNamespace(ok=True, copper=["dogbone"], fixed_wires=["W"], fixed_vias=["V"],
                         to_dict=lambda: {"ok": True, "escapes": 1})
    monkeypatch.setattr(fanout_mod, "generate_fanout", lambda pcb, **kw: fo)
    monkeypatch.setattr(fanout_mod, "stamp_fanout_file",
                        lambda pcb, copper: stamped.append((Path(pcb).name, copper)))
    monkeypatch.setattr(dsn_mod, "augment_dsn_file",
                        lambda dsn, **kw: augmented.append(kw) or {"augmented": True})
    r = orchestrator.autoroute(board, StubBackend(), verify=False, fanout_prepass=True,
                               fixed_wires=["W0"])
    assert r["fanout"] == {"ok": True, "escapes": 1}
    assert r["dsn_si"] == {"augmented": True}
    assert augmented[0]["fixed_wires"] == ["W0", "W"] and augmented[0]["fixed_vias"] == ["V"]
    assert stamped == [("vd.routed.kicad_pcb", ["dogbone"])]


def _stub_krt(monkeypatch, calls, pro_text=None):
    def finish(pcb_in, *, out_pcb, route_nets, sidecar_src, cli, timeout_s):
        calls.append(route_nets)
        shutil.copy(pcb_in, out_pcb)
        if pro_text is not None:                       # KRT's rewritten project file
            Path(out_pcb).with_suffix(".kicad_pro").write_text(pro_text)
        return {"stage": "krt", "backend": "krt-stub", "closed": 2, "finished": True,
                "pcb_out": str(out_pcb), "needs_placement": [], "sub_rule_rescued": ["N1"],
                "design_rules_rewritten": False}
    monkeypatch.setattr(coop_mod, "krt_finish_residual", finish)
    monkeypatch.setattr(coop_mod, "poured_plane_nets", lambda pcb: ["GND"])


def test_a_cooperative_finish_that_routes_more_is_adopted_without_its_sidecars(
        board, monkeypatch, tmp_path):
    calls = []
    board.with_suffix(".kicad_pro").write_text('{"the": "board\'s own rules"}')
    _stub_krt(monkeypatch, calls, pro_text='{"krt": "rewritten"}')
    FakeCli.unconnected = {"routed.coopcount.kicad_pcb": 3, "finished.coopcount.kicad_pcb": 1}
    out = tmp_path / "ship" / "routed.kicad_pcb"
    r = orchestrator.autoroute(board, StubBackend(), verify=False, cooperative=True,
                               out_pcb=out)
    assert calls == [["*", "!GND"]]                    # poured plane excluded
    c = r["cooperative"]
    assert (c["fr_unrouted"], c["finished_unrouted"], c["adopted"]) == (3, 1, True)
    assert c["sub_rule_rescued"] == ["N1"]
    # SR-1864: the board is adopted, the finish's rewritten .kicad_pro is NOT —
    # the shipped project is the input board's
    assert Path(r["pro_out"]).read_text() == '{"the": "board\'s own rules"}'
    assert board.with_suffix(".kicad_pro").read_text() == '{"the": "board\'s own rules"}'
    assert c["errors_added_by_type"] == {} and c["rolled_back_nets"] == []


def test_a_cooperative_finish_that_routes_no_more_is_not_adopted(board, monkeypatch):
    calls = []
    _stub_krt(monkeypatch, calls)
    FakeCli.unconnected = {"routed.coopcount.kicad_pcb": 2, "finished.coopcount.kicad_pcb": 2}
    r = orchestrator.autoroute(board, StubBackend(), verify=False, cooperative=True,
                               route_nets=["A"])
    assert calls == [["A"]]                            # an explicit route_nets wins
    assert r["cooperative"]["adopted"] is False


def test_a_fully_routed_fr_board_skips_the_krt_finish(board, monkeypatch):
    calls = []
    _stub_krt(monkeypatch, calls)
    r = orchestrator.autoroute(board, StubBackend(), verify=False, cooperative=True)
    assert calls == [] and "cooperative" not in r


def test_a_finish_that_adds_drc_errors_is_not_adopted(board, monkeypatch):
    """SR-1864 — this used to be adopted (fewer unconnected was the whole test) and
    then reported ``ok: False``; the board with the errors still shipped."""
    calls = []
    _stub_krt(monkeypatch, calls)
    FakeCli.unconnected = {"routed.coopcount.kicad_pcb": 3, "finished.coopcount.kicad_pcb": 0,
                           "vd.routed.kicad_pcb": 3}
    FakeCli.errors = {"finished.coopcount.kicad_pcb": 2}
    r = orchestrator.autoroute(board, StubBackend(), cooperative=True)
    c = r["cooperative"]
    assert c["adopted"] is False and c["errors_added_by_type"] == {"track_width": 2}
    assert "ADDS DRC errors" in c["rejected_reason"]
    assert (c["fr_unrouted"], c["finished_unrouted"]) == (3, 0)
    # the Freerouting board ships: no errors, its three nets still open and visible
    assert r["ok"] is True and r["drc_errors_by_type"] == {} and r["unconnected_after"] == 3
    assert "adopted_with_violations" not in c


def test_freeroutings_own_errors_are_not_blamed_on_a_clean_finish(board, monkeypatch):
    """The finish adds no error of its own, so it is adopted, and the errors
    Freerouting laid are a warning — not ``ok: False`` in the finish's name."""
    calls = []
    _stub_krt(monkeypatch, calls)
    FakeCli.unconnected = {"routed.coopcount.kicad_pcb": 3, "finished.coopcount.kicad_pcb": 1}
    FakeCli.errors = {"routed.coopcount.kicad_pcb": 2, "finished.coopcount.kicad_pcb": 2,
                      "vd.routed.kicad_pcb": 2}
    r = orchestrator.autoroute(board, StubBackend(), cooperative=True)
    c = r["cooperative"]
    assert c["adopted"] is True and c["errors_added_by_type"] == {}
    assert c["fr_drc_errors_by_type"] == {"track_width": 2}
    assert r["ok"] is True and "adopted_with_violations" not in c
    assert any("route added DRC errors" in w for w in r["warnings"])


def test_both_candidates_are_graded_against_the_input_boards_rules(board, monkeypatch):
    """The finish's own (possibly written-back) sidecars never grade it."""
    calls, rules = [], []
    _stub_krt(monkeypatch, calls, pro_text='{"krt": "rewritten"}')
    real = FakeCli.drc

    def drc(self, b, report_path=None, schematic_parity=False, rules_from=None):
        if Path(b).name.endswith(".coopcount.kicad_pcb"):
            rules.append(rules_from)
        return real(self, b, report_path, schematic_parity, rules_from)

    monkeypatch.setattr(FakeCli, "drc", drc)
    FakeCli.unconnected = {"routed.coopcount.kicad_pcb": 3, "finished.coopcount.kicad_pcb": 1}
    orchestrator.autoroute(board, StubBackend(), verify=False, cooperative=True)
    assert rules == [board.resolve(), board.resolve()]


def test_the_isolation_gate_refuses_a_violating_route_and_names_a_preexisting_one(
        board, monkeypatch):
    seen = []

    def check(pcb, *, cli, report_path, certified_barriers):
        seen.append((Path(pcb).name, Path(report_path).name, certified_barriers))
        if Path(pcb).name == "vd.kicad_pcb":
            return {"ok": False, "violations": [{"a": 1}], "counts": {"violations": 1}}
        return {"ok": False, "violations": [{"a": 1}, {"b": 2}], "counts": {"violations": 2}}
    monkeypatch.setattr(iso_mod, "check_routed_isolation", check)
    monkeypatch.setattr(dsn_mod, "augment_dsn_file",
                        lambda dsn, **kw: {"isolation": {"pairs": 1}})
    board.with_suffix(".kicad_pro").write_text("{}\n")  # SR-2410: the gate refuses a bare board
    r = orchestrator.autoroute(board, StubBackend(), isolation_rules=["rule"],
                               isolation_certified_barriers={"U1": "cert"})
    assert [s[:2] for s in seen] == [("vd.routed.kicad_pcb", "isolation.drc.json"),
                                     ("vd.kicad_pcb", "isolation.pre.drc.json")]
    assert r["ok"] is False and r["stage"] == "isolation_gate"
    assert r["reason"].startswith("2 isolation spacing violation(s)")
    assert r["isolation"]["dsn"] == {"pairs": 1}
    assert r["isolation"]["pre_route_warning"].startswith("1 isolation violation(s) existed")
