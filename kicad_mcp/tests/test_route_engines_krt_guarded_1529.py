"""SR-1529 slice 1 — ``krt_guarded``: KRT with the SR-1455 copper-to-hole guard as
an arm ``best`` can arbitrate, instead of a caller-side opt-in.

Hermetic: KRT is faked. What is under test is that the arm really asks for the
guard (and keeps the caller's own KRT options), refuses a checkout that cannot
apply it rather than re-routing the plain ``krt`` board under another name, and
competes in ``best`` like any other arm — reachable from the MCP tool through
``best_arms``.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.autorouter import engines


def _graded(out: Path, *, unconnected: int, errors: dict | None = None, vias=0, track=0.0):
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("(kicad_pcb)")
    errors = errors or {}
    return {"ok": True, "pcb_out": str(out), "unconnected_after": unconnected,
            "drc_errors_by_type": errors,
            "drc_after": {"unconnected_items": [{}] * unconnected, "violations": []},
            "vias": vias, "track_mm": track}


class _Krt:
    """A KRT backend double: available, at ``version``, speaking ``--net-clearances``
    iff ``speaks``."""

    def __init__(self, version="0.22.0", speaks=True):
        self.version, self._speaks = version, speaks

    def available(self):
        return True, ""

    def _script_speaks(self, script, token):
        return self._speaks and (script, token) == ("route.py", "--net-clearances")


@pytest.fixture
def board(tmp_path):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    pcb.with_suffix(".kicad_pro").write_text("{}")
    return pcb


def test_krt_guarded_asks_krt_for_the_guard_and_keeps_the_callers_options(board, monkeypatch):
    seen = {}

    def fake_route_krt(pcb_in, *, out_pcb, krt_options=None, **kw):
        seen["krt_options"] = krt_options
        return _graded(Path(out_pcb), unconnected=1)

    monkeypatch.setattr(engines, "route_krt", fake_route_krt)
    monkeypatch.setattr(engines, "KiCadCli", object)
    res = engines.route_with_engine(board, "krt_guarded", out_pcb=board.parent / "o.kicad_pcb",
                                    fr_route=lambda *a: pytest.fail("FR must not run"),
                                    krt_backend=_Krt(), krt_options={"max_ripup": 3})
    # Every KRT arm is also told the board-edge rule KiCad grades (krt_edge).
    edge = res["krt_edge_clearance"]["clearance_mm"]
    assert seen["krt_options"] == {"max_ripup": 3, "hole_clearance_guard": True,
                                   "board_edge_clearance": edge}
    assert res["engine"] == "krt_guarded" and res["unconnected_after"] == 1


def test_krt_guarded_refuses_a_krt_that_cannot_apply_the_guard(board, monkeypatch):
    # KRT < 0.22 has no --net-clearances; routing anyway would hand `best` a
    # second copy of the plain `krt` board and pay the route twice.
    monkeypatch.setattr(engines, "route_krt",
                        lambda *a, **k: pytest.fail("KRT must not route an unguardable arm"))
    monkeypatch.setattr(engines, "KiCadCli", object)
    res = engines.route_with_engine(board, "krt_guarded", out_pcb=board.parent / "o.kicad_pcb",
                                    fr_route=lambda *a: pytest.fail("FR must not run"),
                                    krt_backend=_Krt(version="0.15.11", speaks=False))
    assert res["ok"] is False and res["stage"] == "guard_unsupported"
    assert "0.15.11" in res["reason"] and "--net-clearances" in res["reason"]
    assert engines.m5_key(res) is None                     # never wins ``best``


def test_best_arbitrates_the_guard_per_board(board, monkeypatch):
    """The bench's measured trade, both directions: tps65263-shaped (same open
    nets, the guard removes the hole-clearance errors) the guarded arm wins;
    bq25622-shaped (the wider clearance costs routes) plain ``krt`` does — and
    each time the census names both keys."""
    def run(krt_key, guarded_key):
        def fake_route_krt(pcb_in, *, out_pcb, krt_options=None, **kw):
            u, e = guarded_key if (krt_options or {}).get("hole_clearance_guard") else krt_key
            return _graded(Path(out_pcb), unconnected=u, errors=e)

        monkeypatch.setattr(engines, "route_krt", fake_route_krt)
        monkeypatch.setattr(engines, "KiCadCli", object)
        return engines.route_with_engine(
            board, "best", out_pcb=board.parent / "out" / "o.kicad_pcb",
            fr_route=lambda a, b, t=None: _graded(Path(b), unconnected=7),
            krt_backend=_Krt(), best_arms=("freerouting", "krt", "krt_guarded"))

    res = run(krt_key=(6, {"hole_clearance": 4}), guarded_key=(6, {}))
    assert res["engine_chosen"] == "krt_guarded"
    assert res["engines"]["krt"]["m5_key"][:2] == [6, 4]
    assert res["engines"]["krt_guarded"]["m5_key"][:2] == [6, 0]

    res = run(krt_key=(0, {}), guarded_key=(5, {}))
    assert res["engine_chosen"] == "krt"
    assert res["engines"]["krt_guarded"]["unconnected"] == 5


def test_an_unknown_best_arm_is_a_census_row_not_a_crash(board, monkeypatch):
    monkeypatch.setattr(engines, "KiCadCli", object)
    res = engines.route_with_engine(
        board, "best", out_pcb=board.parent / "o.kicad_pcb",
        fr_route=lambda a, b, t=None: _graded(Path(b), unconnected=2),
        best_arms=("freerouting", "quilter"))
    assert res["engine_chosen"] == "freerouting"
    assert "engine must be one of" in res["engines"]["quilter"]["reason"]


def test_the_guard_stays_out_of_the_default_best_arms():
    # Bench 2026-09-13 (KRT 0.22, 4 frontier boards): the guard wins the M5
    # key on tps65263 only and costs open nets on the other three, while every
    # arm is a whole extra KRT route (20-220 s). Opt-in via best_arms.
    assert "krt_guarded" in engines.ENGINES
    assert "krt_guarded" not in engines.DEFAULT_BEST_ARMS


def test_the_mcp_tool_forwards_best_arms(tmp_path, monkeypatch):
    from kicad_mcp.tools import routing as T

    seen = {}

    def fake_route_with_engine(pcb, engine, **kw):
        seen.update(engine=engine, best_arms=kw["best_arms"])
        return {"ok": True, "engine": engine}

    monkeypatch.setattr(engines, "route_with_engine", fake_route_with_engine)
    monkeypatch.setattr(T, "_stamp_krt_pin_warning", lambda r: r)
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    pcb.with_suffix(".kicad_pro").write_text("{}\n")  # SR-2386: the tool refuses a bare board
    T.autoroute(str(pcb), engine="best", best_arms=["krt", "krt_guarded"], cooperative=False)
    assert seen == {"engine": "best", "best_arms": ("krt", "krt_guarded")}
    T.autoroute(str(pcb), engine="best", cooperative=False)
    assert seen["best_arms"] == engines.DEFAULT_BEST_ARMS
