"""SR-2203 — the DSN and SES a route made outlive the call.

``orchestrator.autoroute`` routes inside a per-call temp dir that is deleted
before it returns. ``dsn_path`` (documented "kept for inspection") and
``backend_result.ses_path`` used to point into it, so neither existed when the
caller read the result. They are now copied beside the routed board as
``<routed-stem>.dsn`` / ``<routed-stem>.ses`` — the same place SR-2168 put the
board — and a path to a file that was never produced is ``None``, not a
dangling string.

Reuses the stubbed harness of ``test_autoroute_stages_1840`` (no Freerouting,
KRT or kicad-cli).
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.autorouter import dsn as dsn_mod
from kicad_mcp.autorouter import orchestrator
from kicad_mcp.autorouter.base import AutorouterResult

from .test_autoroute_stages_1840 import StubBackend, board  # noqa: F401  (fixture)


def _kept(r: dict) -> tuple[Path, Path]:
    return Path(r["dsn_path"]), Path(r["backend_result"]["ses_path"])


def test_default_out_keeps_dsn_and_ses_beside_the_routed_board(board):  # noqa: F811
    r = orchestrator.autoroute(board, StubBackend())
    assert r["ok"] is True
    dsn, ses = _kept(r)
    assert dsn.exists() and ses.exists()
    routed = Path(r["pcb_out"])
    assert routed == board.resolve().with_name("vd.routed.kicad_pcb") and routed.exists()
    assert dsn == routed.with_suffix(".dsn") and ses == routed.with_suffix(".ses")
    assert dsn.read_text().lstrip().startswith("(pcb")
    assert ses.read_text() == "(session stub)\n"
    assert "kicad_mcp_autoroute_" not in str(dsn) + str(ses)


def test_an_explicit_out_pcb_gets_its_own_stem(board, tmp_path):  # noqa: F811
    out = tmp_path / "ship" / "final.kicad_pcb"
    r = orchestrator.autoroute(board, StubBackend(), out_pcb=out, verify=False)
    dsn, ses = _kept(r)
    assert dsn == out.resolve().with_suffix(".dsn") and dsn.exists()
    assert ses == out.resolve().with_suffix(".ses") and ses.exists()


def test_the_zero_margin_retry_keeps_the_dsn_that_routed(board):  # noqa: F811
    backend = StubBackend(plan=[False, True])
    r = orchestrator.autoroute(board, backend, verify=False)
    assert r["margin_fallback_used"] is True
    dsn, ses = _kept(r)
    assert dsn.exists() and ses.exists()
    # the kept DSN is the m0 one the backend routed, not the padded one
    assert backend.calls == ["vd.dsn", "vd.m0.dsn"]


class _NoSesBackend(StubBackend):
    """Reports ``ok`` with a ``ses_path`` it never wrote."""

    def route(self, dsn_path, out_dir, options=None, timeout_s=600.0):
        self.calls.append(Path(dsn_path).name)
        return AutorouterResult(ok=False, backend=self.name, reason="timed out",
                                ses_path=Path(out_dir) / "never.ses")


def test_a_route_with_no_ses_returns_no_dangling_path(board):  # noqa: F811
    r = orchestrator.autoroute(board, _NoSesBackend())
    assert r["ok"] is False and r["stage"] == "route"
    ses = r["backend_result"].get("ses_path")
    assert ses is None or Path(ses).exists()
    assert "dsn_path" not in r or r["dsn_path"] is None or Path(r["dsn_path"]).exists()


def test_a_failed_import_keeps_the_ses_it_could_not_read(board, monkeypatch):  # noqa: F811
    monkeypatch.setattr(dsn_mod, "import_ses",
                        lambda pcb_in, ses, pcb_out=None: {"ok": False, "error": "bad ses"})
    r = orchestrator.autoroute(board, StubBackend())
    assert r["stage"] == "import_ses"
    dsn, ses = _kept(r)
    assert dsn.exists() and ses.exists()


def test_keep_route_artifacts_drops_a_path_whose_file_is_gone(tmp_path):
    routed = tmp_path / "b.routed.kicad_pcb"
    res = {"dsn_path": str(tmp_path / "gone.dsn"),
           "backend_result": {"ses_path": str(tmp_path / "gone.ses")}}
    orchestrator.keep_route_artifacts(res, routed)
    assert res["dsn_path"] is None and res["backend_result"]["ses_path"] is None
    assert not routed.with_suffix(".dsn").exists()


def test_engine_best_keeps_a_freerouting_winners_artifacts_beside_out_pcb(
        tmp_path, monkeypatch):
    """The best-of arms route into their own temp dir; the winner's DSN/SES
    must follow the board out of it."""
    from kicad_mcp.autorouter import engines

    def fake_fr(pcb_in, out, t=None):
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("(kicad_pcb)")
        res = {"ok": True, "pcb_out": str(out), "unconnected_after": 0,
               "drc_errors_by_type": {}, "drc_after": {"unconnected_items": [],
                                                       "violations": []},
               "vias": 0, "track_mm": 0.0,
               "dsn_path": str(out.with_suffix(".dsn")),
               "backend_result": {"ses_path": str(out.with_suffix(".ses"))}}
        out.with_suffix(".dsn").write_text("(pcb arm)")
        out.with_suffix(".ses").write_text("(session arm)")
        return res

    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    monkeypatch.setattr(engines, "KiCadCli", object)
    out = tmp_path / "o" / "b.kicad_pcb"
    r = engines.route_with_engine(pcb, "best", out_pcb=out, fr_route=fake_fr,
                                  best_arms=("freerouting",), timeout_s=60.0)
    assert r["engine_chosen"] == "freerouting"
    dsn, ses = _kept(r)
    assert dsn == out.with_suffix(".dsn") and dsn.read_text() == "(pcb arm)"
    assert ses == out.with_suffix(".ses") and ses.read_text() == "(session arm)"
