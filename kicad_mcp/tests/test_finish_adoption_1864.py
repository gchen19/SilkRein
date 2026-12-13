"""SR-1864 — the cooperative KRT finish is adopted on the fab-legal verdict, and
it never changes the board's rules files.

On the SR-1810 boards the finish closed nets with vias the fab rejects
(``drill_out_of_range`` / ``annular_width``) and was adopted anyway: the test
was "fewer unconnected", and no DRC violation was read. Route-free — the rule
(:mod:`finish_adoption`), the per-net rollback, and the orchestrator's finish
stage driven by a scripted DRC.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from kicad_mcp.autorouter import cooperative as coop_mod
from kicad_mcp.autorouter import dsn as dsn_mod
from kicad_mcp.autorouter import finish_adoption as fa
from kicad_mcp.autorouter import orchestrator
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.engines import fab_key

BOARD = Path(__file__).resolve().parents[1] / "examples/phase_4a/voltage_divider.kicad_pcb"


def _rep(errors: dict | None = None, unconnected: int = 0, items: dict | None = None) -> dict:
    """A kicad-cli DRC report: ``errors`` = {type: n}; ``items`` = {type: [descriptions]}."""
    violations = []
    for t, n in (errors or {}).items():
        descs = (items or {}).get(t, [])
        violations.extend({"type": t, "severity": "error",
                           "items": [{"description": d} for d in descs[i:i + 1]]}
                          for i in range(n))
    violations.append({"type": "via_dangling", "severity": "warning",
                       "items": [{"description": "Via [WARN_ONLY] on F.Cu - B.Cu"}]})
    return {"violations": violations, "unconnected_items": [{"n": i} for i in range(unconnected)]}


# --------------------------------------------------------------------------
# the rule
# --------------------------------------------------------------------------

def test_a_finish_that_routes_more_and_adds_no_error_is_adopted():
    v = fa.adoption_verdict(_rep({}, 5), _rep({}, 2))
    assert v["adopt"] is True and v["reason"] is None
    assert (v["fr_unrouted"], v["finished_unrouted"]) == (5, 2)
    assert v["errors_added_by_type"] == {}


def test_a_finish_that_buys_connections_with_sub_fab_vias_is_refused():
    """rp2040_min arm E: fewer unconnected, plus drill_out_of_range / annular_width."""
    v = fa.adoption_verdict(_rep({}, 5), _rep({"drill_out_of_range": 2, "annular_width": 1}, 0))
    assert v["adopt"] is False
    assert v["errors_added_by_type"] == {"annular_width": 1, "drill_out_of_range": 2}
    assert "ADDS DRC errors" in v["reason"]


def test_errors_freerouting_already_had_do_not_count_against_the_finish():
    v = fa.adoption_verdict(_rep({"clearance": 3}, 5), _rep({"clearance": 3}, 2))
    assert v["adopt"] is True
    worse = fa.adoption_verdict(_rep({"clearance": 3}, 5), _rep({"clearance": 4}, 2))
    assert worse["adopt"] is False and worse["errors_added_by_type"] == {"clearance": 1}
    # fewer of one type does not pay for more of another
    traded = fa.adoption_verdict(_rep({"clearance": 3}, 5),
                                 _rep({"clearance": 1, "hole_clearance": 1}, 2))
    assert traded["adopt"] is False and traded["errors_added_by_type"] == {"hole_clearance": 1}


def test_a_finish_that_routes_no_more_is_refused_whatever_its_errors():
    v = fa.adoption_verdict(_rep({}, 2), _rep({}, 2))
    assert v["adopt"] is False and "routes no more" in v["reason"]


def test_warnings_are_not_errors():
    assert fa.errors_by_type(_rep({}, 0)) == {}
    assert fa.violation_nets(_rep({}, 0)) == []


@pytest.mark.parametrize(("fr", "fin"), [
    (({}, 5), ({}, 2)),
    (({"clearance": 3}, 5), ({"clearance": 3}, 1)),
    (({"clearance": 3}, 5), ({"clearance": 1}, 4)),
])
def test_an_adopted_finish_never_ranks_behind_the_board_it_replaces(fr, fin):
    """The rule is ``best``'s fab key, tightened: whatever it adopts, the fab
    key (error veto, then unconnected) also prefers."""
    v = fa.adoption_verdict(_rep(*fr), _rep(*fin))
    assert v["adopt"] is True
    key = lambda e, u: fab_key((u, sum(e.values()), 0, 0.0))        # noqa: E731
    assert key(*fin) < key(*fr)


def test_violation_nets_reads_the_bracketed_net_of_the_named_types():
    rep = _rep({"drill_out_of_range": 2, "clearance": 1}, 0, items={
        "drill_out_of_range": ["Via [USB_CONN_DP] on F.Cu - B.Cu",
                               "Via [USB_CONN_DM] on F.Cu - B.Cu"],
        "clearance": ["Track [GPIO3] on F.Cu, length 1.2 mm"]})
    assert fa.violation_nets(rep, {"drill_out_of_range"}) == ["USB_CONN_DM", "USB_CONN_DP"]
    assert fa.violation_nets(rep) == ["GPIO3", "USB_CONN_DM", "USB_CONN_DP"]


# --------------------------------------------------------------------------
# per-net rollback
# --------------------------------------------------------------------------

def _seg(net: str, x: float, layer: str = "F.Cu", uuid: str = "0") -> str:
    return (f'(segment\n\t\t(start {x} 10)\n\t\t(end {x} 20)\n\t\t(width 0.2)\n'
            f'\t\t(layer "{layer}")\n\t\t(net {net})\n\t\t(uuid "{uuid}")\n\t)')


def _via(net: str, x: float, drill: float = 0.3, uuid: str = "0") -> str:
    return (f'(via\n\t\t(at {x} 15)\n\t\t(size 0.6)\n\t\t(drill {drill})\n'
            f'\t\t(layers "F.Cu" "B.Cu")\n\t\t(net {net})\n\t\t(uuid "{uuid}")\n\t)')


def _board(*copper: str) -> str:
    head = ('(kicad_pcb\n\t(version 20241229)\n\t(net 0 "")\n\t(net 1 "A")\n\t(net 2 "USB_DP")\n'
            '\t(footprint "x"\n\t\t(layer "F.Cu")\n\t\t(fp_line (start 0 0) (end 1 1) '
            '(layer "F.SilkS"))\n\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") '
            '(net 1 "A"))\n\t)\n')
    return head + "".join("\t" + c + "\n" for c in copper) + ")\n"


def test_copper_is_read_by_net_through_all_three_net_forms():
    text = _board(_seg('1 "A"', 1), _seg('"A"', 2), _seg("1", 3), _via('2 "USB_DP"', 4))
    by_net = fa.copper_by_net(text)
    assert {k: len(v) for k, v in by_net.items()} == {"A": 3, "USB_DP": 1}


def test_changed_nets_ignores_uuids_and_lock_flags():
    fr = _board(_seg('"A"', 1, uuid="fr-1"), _seg('"USB_DP"', 5, uuid="fr-2"))
    fin = _board(_seg('"A"', 1, uuid="krt-9").replace('(layer "F.Cu")',
                                                     '(layer "F.Cu")\n\t\t(locked yes)'),
                 _seg('"USB_DP"', 5), _via('"USB_DP"', 6, drill=0.2))
    assert fa.changed_nets(fr, fin) == ["USB_DP"]


def test_rollback_puts_one_net_back_to_its_freerouting_copper_and_leaves_the_rest():
    fr = _board(_seg('"A"', 1), _seg('"USB_DP"', 5, uuid="fr-usb"))
    fin = _board(_seg('"A"', 1), _seg('"A"', 2, uuid="krt-a"),            # the finish closed A
                 _seg('"USB_DP"', 7, uuid="krt-usb"), _via('"USB_DP"', 6, drill=0.2))
    out = fa.rollback_nets(fr, fin, ["USB_DP"])
    by_net = fa.copper_by_net(out)
    assert by_net["USB_DP"] == fa.copper_by_net(fr)["USB_DP"]                # FR's, exactly
    assert "(drill 0.2)" not in out and "krt-usb" not in out
    assert "krt-a" in out and len(by_net["A"]) == 2                           # A keeps its finish
    assert "(footprint" in out and "(fp_line" in out and out.count("(pad ") == 1
    assert out.count("(") == out.count(")") and out.rstrip().endswith(")")
    assert fa.changed_nets(fr, out) == ["A"]
    assert fa.rollback_nets(fr, fin, []) == fin


# --------------------------------------------------------------------------
# the finish stage of orchestrator.autoroute, with a scripted DRC
# --------------------------------------------------------------------------

class StubBackend:
    name = "stub"

    def available(self):
        return True, None

    def route(self, dsn_path, out_dir, options=None, timeout_s=600.0):
        ses = Path(out_dir) / (Path(dsn_path).stem + ".ses")
        ses.write_text("(session stub)\n")
        return AutorouterResult(ok=True, backend=self.name, ses_path=ses, log="", stats={})


class ScriptedCli:
    """DRC by board-name suffix; records ``(board, rules_from)`` for every call."""
    reports: ClassVar[dict] = {}
    seen: ClassVar[list] = []

    def drc(self, board, report_path=None, schematic_parity=False, rules_from=None):
        name = Path(board).name
        ScriptedCli.seen.append((name, rules_from))
        for suffix, rep in self.reports.items():
            if name.endswith(suffix):
                return SimpleNamespace(report=rep)
        return SimpleNamespace(report=_rep({}, 0))

    def refill_zones(self, board, rules_from=None):
        ScriptedCli.seen.append(("refill:" + Path(board).name, rules_from))


USB_SUBFAB = ('\t(via\n\t\t(at 100 52)\n\t\t(size 0.45)\n\t\t(drill 0.2)\n'
              '\t\t(layers "F.Cu" "B.Cu")\n\t\t(net "VOUT")\n\t\t(uuid "krt-subfab")\n\t)\n')
GOOD_FINISH = ('\t(segment\n\t\t(start 99 50)\n\t\t(end 101 50)\n\t\t(width 0.2)\n'
               '\t\t(layer "F.Cu")\n\t\t(net "VIN")\n\t\t(uuid "krt-good")\n\t)\n')


@pytest.fixture
def board(tmp_path, monkeypatch):
    b = tmp_path / "vd.kicad_pcb"
    shutil.copy(BOARD, b)
    b.with_suffix(".kicad_pro").write_text('{"rules": "the board\'s own"}')
    b.with_suffix(".kicad_dru").write_text("(version 1)\n")
    ScriptedCli.reports, ScriptedCli.seen = {}, []
    monkeypatch.setattr(orchestrator, "KiCadCli", ScriptedCli)
    monkeypatch.setattr(dsn_mod, "import_ses", lambda pcb_in, ses, pcb_out=None: {"ok": True})
    monkeypatch.setattr(coop_mod, "poured_plane_nets", lambda pcb: [])
    return b


def _krt_finish(monkeypatch, added: str, *, clobber_rules: bool = True):
    """A KRT finish that appends ``added`` copper and, like the real one,
    writes its own idea of the project beside BOTH boards it touched."""
    def finish(pcb_in, *, out_pcb, route_nets, sidecar_src, cli, timeout_s):
        text = Path(pcb_in).read_text()
        end = text.rstrip().rfind(")")
        Path(out_pcb).write_text(text[:end] + added + ")\n")
        if clobber_rules:
            for b in (Path(pcb_in), Path(out_pcb)):
                b.with_suffix(".kicad_pro").write_text('{"min_hole_clearance": "KRT WRITEBACK"}')
                b.with_suffix(".kicad_dru").write_text("(version 1) (rule krt_relaxed)\n")
        return {"stage": "krt_finished", "backend": "krt-stub", "finished": True,
                "pcb_out": str(out_pcb), "closed": ["VIN"], "needs_placement": [],
                "sub_rule_rescued": [], "design_rules_rewritten": False}
    monkeypatch.setattr(coop_mod, "krt_finish_residual", finish)


def test_a_sub_fab_finish_is_refused_and_the_freerouting_board_ships(board, monkeypatch, tmp_path):
    _krt_finish(monkeypatch, USB_SUBFAB)
    ScriptedCli.reports = {
        "routed.coopcount.kicad_pcb": _rep({}, 4),
        "finished.coopcount.kicad_pcb": _rep({"drill_out_of_range": 1}, 1),   # no net named
        "vd.routed.kicad_pcb": _rep({}, 4),
    }
    out = tmp_path / "ship" / "vd.routed.kicad_pcb"
    r = orchestrator.autoroute(board, StubBackend(), cooperative=True, out_pcb=out)
    c = r["cooperative"]
    assert c["adopted"] is False and c["errors_added_by_type"] == {"drill_out_of_range": 1}
    assert "krt-subfab" not in out.read_text()
    assert r["ok"] is True and r["drc_errors_by_type"] == {} and r["unconnected_after"] == 4


def test_the_offending_net_is_rolled_back_and_the_rest_of_the_finish_is_kept(
        board, monkeypatch, tmp_path):
    """The finish closes VIN cleanly and VOUT with a 0.2 mm drill. VOUT goes
    back to its Freerouting copper, the board is graded again, and what is
    adopted is the finish minus the sub-fab via."""
    _krt_finish(monkeypatch, GOOD_FINISH + USB_SUBFAB)
    ScriptedCli.reports = {
        "routed.coopcount.kicad_pcb": _rep({}, 4),
        "finished.coopcount.kicad_pcb": _rep(
            {"drill_out_of_range": 1}, 1,
            items={"drill_out_of_range": ["Via [VOUT] on F.Cu - B.Cu"]}),
        "finished.rb1.coopcount.kicad_pcb": _rep({}, 2),
        "vd.routed.kicad_pcb": _rep({}, 2),
    }
    out = tmp_path / "ship" / "vd.routed.kicad_pcb"
    r = orchestrator.autoroute(board, StubBackend(), cooperative=True, out_pcb=out)
    c = r["cooperative"]
    assert c["adopted"] is True and c["rolled_back_nets"] == ["VOUT"]
    assert c["finish_unrouted"] == 1 and c["finish_drc_errors_added_by_type"] == {
        "drill_out_of_range": 1}                                   # the raw finish, as measured
    assert c["finished_unrouted"] == 2 and c["errors_added_by_type"] == {}    # what was adopted
    shipped = out.read_text()
    assert "krt-good" in shipped and "krt-subfab" not in shipped and "(drill 0.2)" not in shipped
    assert r["ok"] is True and r["drc_clean"] is False and r["unconnected_after"] == 2


def test_a_rollback_that_still_adds_errors_refuses_the_whole_finish(board, monkeypatch, tmp_path):
    _krt_finish(monkeypatch, GOOD_FINISH + USB_SUBFAB)
    bad = _rep({"clearance": 1}, 1, items={"clearance": ["Track [VIN] on F.Cu"]})
    ScriptedCli.reports = {
        "routed.coopcount.kicad_pcb": _rep({}, 4),
        "finished.coopcount.kicad_pcb": _rep(
            {"drill_out_of_range": 1}, 1,
            items={"drill_out_of_range": ["Via [VOUT] on F.Cu - B.Cu"]}),
        "finished.rb1.coopcount.kicad_pcb": bad,
        "finished.rb2.coopcount.kicad_pcb": _rep({"shorting_items": 1}, 4),
        "vd.routed.kicad_pcb": _rep({}, 4),
    }
    out = tmp_path / "ship" / "vd.routed.kicad_pcb"
    r = orchestrator.autoroute(board, StubBackend(), cooperative=True, out_pcb=out)
    c = r["cooperative"]
    assert c["adopted"] is False and c["rolled_back_nets"] == ["VOUT", "VIN"]
    assert "krt-good" not in out.read_text() and "krt-subfab" not in out.read_text()
    assert len([n for n, _ in ScriptedCli.seen if ".rb" in n]) == fa.MAX_ROLLBACK_ROUNDS


def test_every_candidate_is_graded_against_the_input_boards_rules(board, monkeypatch):
    _krt_finish(monkeypatch, GOOD_FINISH)
    ScriptedCli.reports = {"routed.coopcount.kicad_pcb": _rep({}, 4),
                           "finished.coopcount.kicad_pcb": _rep({}, 1)}
    orchestrator.autoroute(board, StubBackend(), verify=False, cooperative=True)
    graded = [(n, rf) for n, rf in ScriptedCli.seen if n.endswith(".coopcount.kicad_pcb")]
    assert [n for n, _ in graded] == ["vd.routed.coopcount.kicad_pcb",
                                      "vd.finished.coopcount.kicad_pcb"]
    assert {rf for _, rf in graded} == {board.resolve()}


def test_krt_writeback_never_reaches_the_shipped_or_the_users_rules_files(
        board, monkeypatch, tmp_path):
    _krt_finish(monkeypatch, GOOD_FINISH)
    ScriptedCli.reports = {"routed.coopcount.kicad_pcb": _rep({}, 4),
                           "finished.coopcount.kicad_pcb": _rep({}, 1)}
    own_pro, own_dru = '{"rules": "the board\'s own"}', "(version 1)\n"
    out = tmp_path / "ship" / "vd.routed.kicad_pcb"
    r = orchestrator.autoroute(board, StubBackend(), cooperative=True, out_pcb=out)
    assert r["cooperative"]["adopted"] is True
    assert r["cooperative"]["rules_files_restored"] == [".kicad_pro"]   # KRT did write; undone
    assert Path(r["pro_out"]).read_text() == own_pro
    # SR-2721: the input's .kicad_dru ships beside the route, byte for byte
    assert Path(r["dru_out"]).read_text() == own_dru == out.with_suffix(".kicad_dru").read_text()
    assert board.with_suffix(".kicad_pro").read_text() == own_pro
    assert board.with_suffix(".kicad_dru").read_text() == own_dru


def test_routing_in_place_does_not_write_the_users_project_file(board, monkeypatch):
    """The SR-1852 bench routes ``out_pcb=pcb``: the board is replaced, its
    ``.kicad_pro`` / ``.kicad_dru`` are not written at all."""
    _krt_finish(monkeypatch, GOOD_FINISH)
    ScriptedCli.reports = {"routed.coopcount.kicad_pcb": _rep({}, 4),
                           "finished.coopcount.kicad_pcb": _rep({}, 1)}
    pro, dru = board.with_suffix(".kicad_pro"), board.with_suffix(".kicad_dru")
    before = (pro.read_bytes(), pro.stat().st_mtime_ns, dru.read_bytes(), dru.stat().st_mtime_ns)
    r = orchestrator.autoroute(board, StubBackend(), cooperative=True, out_pcb=board)
    assert r["cooperative"]["adopted"] is True and "krt-good" in board.read_text()
    assert (pro.read_bytes(), pro.stat().st_mtime_ns,
            dru.read_bytes(), dru.stat().st_mtime_ns) == before


def test_the_mcp_autoroute_tool_reaches_the_same_gate(board, monkeypatch, tmp_path):
    """The tool's Freerouting arm is this orchestrator with ``cooperative`` on."""
    from kicad_mcp.tools import routing as tool
    _krt_finish(monkeypatch, USB_SUBFAB)
    ScriptedCli.reports = {
        "routed.coopcount.kicad_pcb": _rep({}, 4),
        "finished.coopcount.kicad_pcb": _rep({"annular_width": 1, "drill_out_of_range": 1}, 0),
        "vd.routed.kicad_pcb": _rep({}, 4),
    }
    monkeypatch.setattr(tool, "FreeroutingJarBackend", StubBackend)
    out = tmp_path / "ship" / "vd.routed.kicad_pcb"
    r = tool.autoroute(str(board), out_pcb=str(out))
    assert r["cooperative"]["adopted"] is False
    assert r["cooperative"]["errors_added_by_type"] == {"annular_width": 1,
                                                        "drill_out_of_range": 1}
    assert r["drc_errors_by_type"] == {} and "krt-subfab" not in out.read_text()
