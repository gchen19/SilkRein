"""SR-1724: solar_charger on the weekly router bench, benched from the committed
board with its routing stripped. The routed numbers are measured in
``design/router_bench/2026-09-27-1724-solar.md``; this pins the plumbing."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (str(HERE.parent / "scripts"), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import router_bench as RB  # noqa: E402
import router_bench_lane as lane  # noqa: E402

SOLAR = RB.FIXTURE_BOARDS["solar_charger"]


def test_solar_is_a_weekly_board_with_a_timeout_floor():
    assert SOLAR.exists()
    assert "solar_charger" in lane.WEEKLY_BOARDS
    assert "solar_charger" not in lane.NIGHTLY_BOARDS
    assert "solar_charger" in lane.boards_for("weekly")
    assert lane.BOARD_TIMEOUT_S["solar_charger"] >= 3600.0


def test_fixture_cache_key_follows_the_board_file(tmp_path, monkeypatch):
    board = tmp_path / "b.kicad_pcb"
    board.write_text("(kicad_pcb (segment a))")
    monkeypatch.setitem(RB.FIXTURE_BOARDS, "fx", board)
    k1 = lane.pre_cache_key("fx")
    assert k1 == lane.pre_cache_key("fx")
    board.write_text("(kicad_pcb (segment b))")
    assert lane.pre_cache_key("fx") != k1
    assert lane.pre_cache_key("solar_charger") == lane.pre_cache_key("solar_charger")


class _Cli:
    """Stands in for kicad-cli: the census is not what is under test here."""
    def __init__(self):
        self.refilled = []

    def refill_zones(self, pcb, **kw):
        self.refilled.append(Path(pcb))

    def drc(self, pcb, **kw):
        return type("R", (), {"report": {"unconnected_items": [{}] * 3, "violations": []}})()


def test_build_pre_strips_the_routing_and_keeps_the_board(tmp_path):
    cli = _Cli()
    ctx = RB.build_pre("solar_charger", tmp_path, cli, reuse=False)
    pre = Path(ctx["pre"])
    # #658: the baseline counts what the pours do; the routed board stays unfilled
    assert cli.refilled and pre not in cli.refilled
    txt, src = pre.read_text(), SOLAR.read_text()
    assert "(segment" not in txt and "(via" not in txt and "(arc" not in txt
    assert txt.count("\n\t(footprint") == src.count("\n\t(footprint") == 115
    assert txt.count("(zone") == src.count("(zone")
    assert pre.with_suffix(".kicad_pro").exists()             # graded on its own rules
    assert ctx["recipe"] is None and ctx["route_nets"] is None
    assert ctx["stripped"]["segment"] > 1000 and ctx["stripped"]["via"] > 200
    assert ctx["baseline"]["unconnected"] == 3 and len(ctx["pre_sha"]) == 16
    again = RB.build_pre("solar_charger", tmp_path, _Cli(), reuse=True)
    assert again["reused_pre"] and again["pre_sha"] == ctx["pre_sha"]
