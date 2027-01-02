"""#1018 — a KRT run is given the board's hole clearance as a rule, the form KRT holds.

KRT 0.25.2 holds Board Setup's ``min_hole_clearance`` between a via and a track only when
it stands in the ``.kicad_dru``. The rule is in the file beside the copy KRT routes, and
only while it routes: the caller's rules, and the ones shipped beside the routed board, are
the bytes they were.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.core.dru_load import check_loaded
from silkrein.route.autorouter import engines, krt_hole_rule, krt_run
from silkrein.route.autorouter.routability import KiCadRoutingToolsBackend

from tests.conftest import require_krt
from tests.test_krt_plan_together_980 import _smd

RULE = '(rule "silkrein_board_hole_clearance"'
#: a user's own rules file, CRLF and a comment before the version included
OWN = ('# ours\r\n(version 1)\r\n(rule "tight_bga"\r\n'
       '\t(constraint hole_clearance (min 0.15mm))\r\n\t(condition "A.Type == \'Via\'"))\r\n')


def _project(pcb: Path, hole_mm: float | None = 0.25) -> None:
    rules = {"min_clearance": 0.1, "min_track_width": 0.1, "min_via_diameter": 0.4,
             "min_via_annular_width": 0.05, "min_through_hole_diameter": 0.2,
             "min_copper_edge_clearance": 0.2, "min_hole_to_hole": 0.25}
    if hole_mm is not None:
        rules["min_hole_clearance"] = hole_mm
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": rules}}, "meta": {"version": 3},
        "net_settings": {"meta": {"version": 4}, "classes": [
            {"name": "Default", "clearance": 0.1, "track_width": 0.15,
             "via_diameter": 0.45, "via_drill": 0.3}]}}))


def _track(n: int, x1: float, y1: float, x2: float, y2: float) -> str:
    return (f'\t(segment\n\t\t(start {x1} {y1})\n\t\t(end {x2} {y2})\n\t\t(width 0.15)\n'
            f'\t\t(layer "F.Cu")\n\t\t(net 1)\n\t\t(uuid "s{n}")\n\t)\n')


def _channel(path: Path) -> Path:
    """Net X starts inside a loop of net U and has to leave it by a via. The loop is narrow
    at the pad (0.44 mm from its middle line to the track's) and wide further on. A 0.45/0.3
    via in the narrow part has the 0.1 mm of copper clearance the class asks for and
    0.215 mm from its hole to the track, where the board asks for 0.25."""
    g, wide, mid = 0.44, 0.8, 10
    walls = [(3, mid - g, 3, mid + g), (25, mid - wide, 25, mid + wide)]
    for s in (-1, 1):
        walls += [(3, mid + s * g, 12, mid + s * g), (12, mid + s * g, 12.6, mid + s * wide),
                  (12.6, mid + s * wide, 25, mid + s * wide)]

    def pad(ref, x, y, net, name, size):
        return _smd(ref, x, y, net, name).replace("(size 1 1)", f"(size {size} {size})")

    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
        '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
        '\t(net 0 "")\n\t(net 1 "U")\n\t(net 2 "X")\n'
        + pad("W1", 3, mid, 1, "U", 0.15) + pad("W2", 25, mid, 1, "U", 0.15)
        + pad("X1", 5, mid, 2, "X", 0.25) + pad("X2", 5, 14, 2, "X", 0.25)
        + "".join(_track(n, *w) for n, w in enumerate(walls))
        + '\t(gr_rect (start 0 0) (end 30 20) (stroke (width 0.05) (type solid))'
          ' (layer "Edge.Cuts") (uuid "edge"))\n)\n')
    _project(path)
    return path


# --- the rule and the file ----------------------------------------------------

def test_the_rule_stands_before_every_rule_of_the_boards_own():
    """The last matching rule decides, in KiCad and in KRT: the board's own must."""
    text = krt_hole_rule.with_rule(OWN, 0.19)
    assert text.index("(version 1)") < text.index(RULE) < text.index('(rule "tight_bga"')
    assert "(constraint hole_clearance (min 0.19mm))" in text
    assert text.startswith("# ours\r\n(version 1)") and text.endswith(OWN.split("(version 1)")[1])


@pytest.mark.parametrize("text", ["", '(rule "a" (constraint hole_clearance (min 1mm)))\n',
                                  "# (version 1)\n"])
def test_a_file_kicad_drops_is_left_as_it_is(tmp_path, text):
    pcb = tmp_path / "b.kicad_pcb"
    _project(pcb)
    pcb.with_suffix(".kicad_dru").write_text(text)
    with krt_hole_rule.held(pcb, pcb) as did:
        assert pcb.with_suffix(".kicad_dru").read_text() == text
    assert did["applied"] is False and "(version 1)" in did["reason"]


def test_the_file_is_put_back_byte_for_byte_whatever_the_run_did(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    dru = pcb.with_suffix(".kicad_dru")
    _project(pcb, 0.19)
    raw = OWN.encode() + b"# caf\xe9\n"                      # not UTF-8
    dru.write_bytes(raw)
    with pytest.raises(RuntimeError), krt_hole_rule.held(pcb, pcb) as did:
        assert did == {"applied": True, "hole_clearance": 0.19}
        assert RULE.encode() in dru.read_bytes() and b"caf\xe9" in dru.read_bytes()
        raise RuntimeError
    assert dru.read_bytes() == raw
    dru.unlink()
    with krt_hole_rule.held(pcb, pcb):
        assert dru.read_text().startswith("(version 1)\n") and RULE in dru.read_text()
    assert not dru.exists()                                  # the board had none


@pytest.mark.parametrize("hole_mm, kw, why", [
    (0.0, {}, "asks for no hole clearance"), (0.25, {"off": "turned off"}, "turned off"),
    (0.25, {"reads_rules": False}, "does not route to")])
def test_a_run_without_the_rule_says_why(tmp_path, hole_mm, kw, why):
    pcb = tmp_path / "b.kicad_pcb"
    _project(pcb, hole_mm)
    with krt_hole_rule.held(pcb, pcb, **kw) as did:
        assert not pcb.with_suffix(".kicad_dru").exists()
    assert did["applied"] is False and why in did["reason"]


def test_a_board_without_a_project_gets_no_made_up_rule(tmp_path):
    with krt_hole_rule.held(tmp_path / "b.kicad_pcb", tmp_path / "b.kicad_pcb") as did:
        assert list(tmp_path.iterdir()) == []
    assert did["applied"] is False and "no project" in did["reason"]


@pytest.mark.parametrize("own", [None, OWN])
def test_kicad_loads_the_file_krt_is_given(tmp_path, own):
    pcb = _channel(tmp_path / "b.kicad_pcb")
    if own:
        pcb.with_suffix(".kicad_dru").write_bytes(own.encode())
    with krt_hole_rule.held(pcb, pcb) as did:
        assert did["applied"]
        assert check_loaded(pcb, pcb.with_suffix(".kicad_dru"), KiCadCli())["dru_loaded"] is True


# --- the backend, with KRT faked ----------------------------------------------

@pytest.fixture
def fake_krt(tmp_path, monkeypatch):
    """A backend whose KRT reads hole rules and writes nothing; ``seen`` is the rules file
    beside the board while it ran."""
    router = tmp_path / "krt" / "py_router"
    router.mkdir(parents=True)
    for name in ("route.py", "hole_rule_routing.py"):
        (router / name).write_text('"--net-clearances"\n')
    backend = KiCadRoutingToolsBackend(krt_dir=tmp_path / "krt", python="python3")
    monkeypatch.setattr(backend, "available", lambda: (True, "ok"))
    seen: list[str | None] = []

    def run(cmd, *, pcb_out, **kw):
        dru = Path(pcb_out).with_suffix(".kicad_dru")
        seen.append(dru.read_text() if dru.exists() else None)
        return krt_run.KrtRun(returncode=0, stdout="", stderr="", seconds=0.1)

    monkeypatch.setattr(krt_run, "run_streamed", run)
    return backend, seen


def _route(backend, tmp_path, **options):
    pcb = _channel(tmp_path / "in.kicad_pcb")
    res = backend.route_pcb(pcb, tmp_path / "out" / "o.kicad_pcb",
                            options={"refill": False, **options}, timeout_s=30)
    return res.stats["hole_clearance_rule"], tmp_path / "out" / "o.kicad_dru"


def test_a_run_has_the_rule_and_the_routed_board_does_not(tmp_path, fake_krt):
    backend, seen = fake_krt
    did, shipped = _route(backend, tmp_path, hole_clearance_rule=True)
    assert did == {"applied": True, "hole_clearance": 0.25} and RULE in seen[0]
    assert not shipped.exists() and not (tmp_path / "in.kicad_dru").exists()


def test_a_run_has_the_rule_unless_it_says_no_or_has_the_guard(tmp_path, fake_krt):
    """On top of the guard it adds nothing (measured on solar_charger)."""
    backend, seen = fake_krt
    assert _route(backend, tmp_path)[0]["applied"] is True
    guarded = _route(backend, tmp_path, hole_clearance_guard=True)[0]
    assert guarded["applied"] is False and "guard" in guarded["reason"]
    assert _route(backend, tmp_path, hole_clearance_guard=True,
                  hole_clearance_rule=True)[0]["applied"] is True
    assert _route(backend, tmp_path, hole_clearance_rule=False)[0]["applied"] is False
    assert [bool(s) for s in seen] == [True, False, True, False]


def test_a_guard_that_does_not_apply_leaves_the_rule_on(tmp_path, fake_krt):
    """A clearance as wide as the guard's own: it writes nothing, and KRT's ``--clearance``
    is the Default class only."""
    backend, seen = fake_krt
    did, _ = _route(backend, tmp_path, hole_clearance_guard=True, clearance=0.6)
    assert did["applied"] is True and RULE in seen[0]


def test_a_run_whose_rules_krt_writes_back_is_left_alone(tmp_path, fake_krt):
    """``relax_drc_settings`` lets KRT write the rules file; putting it back would undo that."""
    backend, seen = fake_krt
    did, _ = _route(backend, tmp_path, relax_drc_settings=True)
    assert did["applied"] is False and seen == [None]


def test_a_check_the_project_ignores_is_not_held(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _project(pcb)
    pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    for severity, applied in (("ignore", False), ("warning", True)):
        pro["board"]["design_settings"]["rule_severities"] = {"hole_clearance": severity}
        pcb.with_suffix(".kicad_pro").write_text(json.dumps(pro))
        with krt_hole_rule.held(pcb, pcb) as did:
            assert did["applied"] is applied


@pytest.mark.parametrize("own", [None, OWN])
@pytest.mark.parametrize("off", [None, "turned off"])
def test_what_a_killed_run_left_is_not_the_callers(tmp_path, own, off):
    """A kill skips the restore. The old value stood after the new one, so it won, and the
    file kept it for good."""
    pcb, out = tmp_path / "b.kicad_pcb", tmp_path / "o.kicad_pcb"
    _project(pcb, 0.15)
    if own:
        pcb.with_suffix(".kicad_dru").write_bytes(own.encode())
    dru = out.with_suffix(".kicad_dru")
    dru.write_bytes(krt_hole_rule.with_rule(own or "(version 1)\n", 0.25).encode())
    with krt_hole_rule.held(out, pcb, off=off):
        seen = dru.read_bytes().decode() if dru.exists() else ""
        assert "0.25mm" not in seen and seen.count(RULE) == (off is None)
    assert (dru.read_bytes().decode() if dru.exists() else None) == own


def test_rules_written_after_a_killed_run_are_the_ones_used(tmp_path):
    """The killed run had made the file, so the copy of the board's own was skipped over it."""
    pcb, out = tmp_path / "b.kicad_pcb", tmp_path / "o.kicad_pcb"
    _project(pcb, 0.15)
    dru = out.with_suffix(".kicad_dru")
    dru.write_bytes(krt_hole_rule.with_rule("(version 1)\n", 0.25).encode())
    pcb.with_suffix(".kicad_dru").write_bytes(OWN.encode())
    with krt_hole_rule.held(out, pcb):
        assert dru.read_bytes().decode() == krt_hole_rule.with_rule(OWN, 0.15)
    assert dru.read_bytes().decode() == OWN


def test_the_users_empty_rules_file_stays(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _project(pcb)
    pcb.with_suffix(".kicad_dru").write_text("(version 1)\n")
    with krt_hole_rule.held(pcb, pcb) as did:
        assert did["applied"]
    assert pcb.with_suffix(".kicad_dru").read_text() == "(version 1)\n"


def test_a_result_names_only_the_users_rules_beside_open_nets():
    ours = {"rule": krt_hole_rule.RULE_NAME, "nets": ["X"]}
    own = {"rule": "tight_bga", "nets": ["X"]}
    both = krt_hole_rule.without_ours({"design_rules": {"held_open": [ours, own], "a": 1}})
    assert both == {"design_rules": {"held_open": [own], "a": 1}}
    assert krt_hole_rule.without_ours({"design_rules": {"held_open": [ours]}}) == {
        "design_rules": {}}
    assert krt_hole_rule.without_ours(None) is None


def test_the_ways_a_krt_run_is_reported_say_if_it_had_the_rule():
    from silkrein.route.autorouter import cooperative, hybrid
    did = {"applied": True, "hole_clearance": 0.25}
    br = type("R", (), {"stats": {"hole_clearance_rule": did}})()
    assert cooperative._rules_integrity(br) == {"hole_clearance_rule": did}
    assert hybrid._stage_summary({"hole_clearance_rule": did}) == {"hole_clearance_rule": did}


def test_the_fanout_run_holds_the_rule_under_the_boards_own(tmp_path, fake_krt, monkeypatch):
    """#1285: every KRT run. The board's own ``.kicad_dru`` goes to KRT with it, and stands
    after the rule: where it allows less it still decides."""
    from silkrein.route.autorouter import fanout_prepass, routability
    backend, seen = fake_krt
    pcb = _channel(tmp_path / "in.kicad_pcb")
    pcb.with_suffix(".kicad_dru").write_bytes(OWN.encode())
    monkeypatch.setattr(routability, "KiCadRoutingToolsBackend", lambda **kw: backend)
    monkeypatch.setattr(fanout_prepass, "generate_fanout", lambda *a, **kw: type(
        "F", (), {"ok": False, "copper": None, "to_dict": lambda self: {}})())
    out = tmp_path / "f" / "o.kicad_pcb"
    fanout_prepass.fanout_then_krt(pcb, out, options={"refill": False})
    assert len(seen) == 1 and 0 < seen[0].index(RULE) < seen[0].index('(rule "tight_bga"')
    assert out.with_suffix(".kicad_dru").read_bytes() == OWN.encode()


@pytest.mark.parametrize(("open_without_fanout", "whose"), [(0, "base"), (1, "fanout")])
def test_a_netclass_route_says_what_its_fine_pitch_copper_was_held_to(
        tmp_path, monkeypatch, open_without_fanout, whose):
    """The finish and the copper it is locked around each say it, and neither is told to go
    without the rule."""
    from types import SimpleNamespace as Ns

    from silkrein.route.autorouter import cooperative as co
    pcb = _channel(tmp_path / "in.kicad_pcb")
    had = {w: {"applied": True, "hole_clearance": 0.25, "from": w}
           for w in ("base", "fanout", "r")}

    def route(pcb_in, out, *, options, **_kw):
        Path(out).write_bytes(Path(pcb_in).read_bytes())
        assert "hole_clearance_rule" not in options
        did = had["base" if "base" in Path(out).name else "r"]
        return Ns(ok=True, reason=None, stats={"hole_clearance_rule": did})

    def fanned(pcb_in, out, *, options, **_kw):
        assert "hole_clearance_rule" not in options
        Path(out).write_bytes(Path(pcb_in).read_bytes())
        return {"ok": True, "backend_result": {"stats": {"hole_clearance_rule": had["fanout"]}}}

    router = Ns(version="0", available=lambda: (True, None), route_pcb=route)
    monkeypatch.setattr(co, "generate_fanout",
                        lambda *a, timeout_s=180.0, **kw: Ns(ok=True, copper=[1], to_dict=dict))
    monkeypatch.setattr(co, "_fine_pitch_nets", lambda copper: ["A", "B"])
    monkeypatch.setattr(co, "fanout_then_krt", fanned)
    monkeypatch.setattr(co, "_fp_unrouted",
                        lambda b, *a: open_without_fanout if "base" in b.name else 0)
    monkeypatch.setattr(co, "_open_nets", lambda *a: ["C"])
    out = co.cooperative_route_netclass(pcb, out_pcb=tmp_path / "o" / "r.kicad_pcb",
                                        fr_backend=router, krt_backend=router, cli=Ns())
    assert out["stage"] == "netclass_finished" and out["hole_clearance_rule"] == had["r"]
    assert out["gate"]["hole_clearance_rule"] == had[whose]


@pytest.fixture
def seen_by_krt(fake_krt, monkeypatch):
    """What the rules file beside the board says whenever a KRT script other than a streamed
    ``route.py`` runs on it."""
    import subprocess

    from silkrein.route.autorouter import routability_backend, routability_diagnose
    backend, _ = fake_krt
    for name in ("route_diff.py", "route_planes.py", "route_disconnected_planes.py"):
        backend.script("route.py").with_name(name).write_text("")
    seen: list[str] = []

    def run(cmd, **_kw):
        board = next(a for a in map(str, cmd) if a.endswith(".kicad_pcb"))
        dru = Path(board).with_suffix(".kicad_dru")
        seen.append(dru.read_text() if dru.exists() else "")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    for module in (routability_backend, routability_diagnose):
        monkeypatch.setattr(module, "subprocess", type("S", (), {
            "run": staticmethod(run), "DEVNULL": -3, "TimeoutExpired": subprocess.TimeoutExpired}))
    return backend, seen


STEPS = {
    "pairs": lambda b, *a, **kw: b.route_diff_pairs(*a, nets=["X"], **kw),
    "pour": lambda b, *a, **kw: b.route_planes(*a, nets=["U"], plane_layers=["B.Cu"], **kw),
    "repair": lambda b, *a, **kw: b.repair_planes(*a, **kw),
    "stitch": lambda b, *a, **kw: b.stitch_planes(*a, **kw),
}


@pytest.mark.parametrize("step", STEPS)
def test_every_step_that_lays_copper_has_the_rule(tmp_path, seen_by_krt, step):
    backend, seen = seen_by_krt
    pcb, out = _channel(tmp_path / "in.kicad_pcb"), tmp_path / "out" / "o.kicad_pcb"
    res = STEPS[step](backend, pcb, out)
    assert res.stats["hole_clearance_rule"] == {"applied": True, "hole_clearance": 0.25}
    assert RULE in seen[0]
    assert not pcb.with_suffix(".kicad_dru").exists()
    assert not out.with_suffix(".kicad_dru").exists()
    res = STEPS[step](backend, pcb, out, options={"hole_clearance_rule": False})
    assert res.stats["hole_clearance_rule"]["applied"] is False and seen[1] == ""


def test_the_stitch_after_a_route_goes_by_the_routes_option(tmp_path, fake_krt, monkeypatch):
    from silkrein.route.autorouter.base import AutorouterResult
    backend, _ = fake_krt
    given = []
    monkeypatch.setattr(backend, "stitch_planes", lambda *_a, options, **_k: given.append(options)
                        or AutorouterResult(ok=False, backend="t"))
    _route(backend, tmp_path, stitch_planes=True)
    _route(backend, tmp_path, stitch_planes=True, hole_clearance_rule=False)
    assert given == [{}, {"hole_clearance_rule": False}]


def test_the_probe_has_the_rule_and_the_callers_board_does_not(tmp_path, seen_by_krt):
    """Without it the probe calls a net routable that the route then leaves open."""
    from silkrein.route.autorouter.routability import diagnose_routability
    backend, seen = seen_by_krt
    pcb = _channel(tmp_path / "in.kicad_pcb")
    diagnose_routability(pcb, backend=backend)
    assert RULE in seen[0] and not pcb.with_suffix(".kicad_dru").exists()


@pytest.mark.parametrize("asked", [None, True, False])
def test_explain_route_probes_with_the_rule_the_route_had(tmp_path, seen_by_krt, asked):
    """A probe without it closes a net only by breaking the board's own hole clearance, and
    calls it unfinished; one with it blames the board for what the dial would close."""
    from silkrein.route import explain
    from silkrein.route.intent import intent_from_dict
    backend, seen = seen_by_krt
    pcb = _channel(tmp_path / "in.kicad_pcb")
    intent = None if asked is None else intent_from_dict(
        {"dials": {"hole_clearance_rule": asked}})
    explain._probe_opens([{"nets": ["X"]}], pcb, pcb, {"plane_layers": {"layers": []}},
                         timeout_s=1, backend=backend, intent=intent)
    assert seen and all((RULE in s) is (asked is not False) for s in seen)
    assert not pcb.with_suffix(".kicad_dru").exists()


# --- the dial -----------------------------------------------------------------

def test_the_default_is_the_dials():
    from silkrein.route import dials
    dial = next(d for d in dials.DIALS if d.name == "hole_clearance_rule")
    assert dial.default is True and set(dial.routers) == {"krt"}
    assert krt_hole_rule.off_because({}) is None


def test_the_dial_reaches_every_krt_run_and_a_runs_own_option_wins(tmp_path, fake_krt):
    from silkrein.route.intent_route import route_with_intent
    backend, _ = fake_krt
    pcb = _channel(tmp_path / "in.kicad_pcb")

    def route(staged, *, out_pcb, **_kw):
        plain = backend.route_pcb(Path(staged), Path(out_pcb), options={"refill": False})
        own = backend.route_pcb(Path(staged), Path(out_pcb),
                                options={"refill": False, "hole_clearance_rule": True})
        return {"ok": True, "hole_clearance_rule": plain.stats["hole_clearance_rule"],
                "own": own.stats["hole_clearance_rule"]}

    res = route_with_intent(str(pcb), {"dials": {"hole_clearance_rule": False}},
                            route_fn=route, engine="krt", out_pcb=str(tmp_path / "o.kicad_pcb"))
    assert res["hole_clearance_rule"]["applied"] is False and res["own"]["applied"] is True
    (row,) = [r for r in res["dials_used"] if r["set"] == "dials.hole_clearance_rule"]
    assert row["sent"] is False and row["confirmed"] is False
    assert krt_hole_rule.off_because({}) is None          # and not after the route


def test_an_engine_without_krt_says_it_has_no_such_dial():
    from silkrein.route import dials as d
    given = d.RunDials(hole_clearance_rule=False)
    assert d.ignored_dials(given, ["krt"], "krt") == []
    assert [r["field"] for r in d.ignored_dials(given, ["trouting"], "trouting")] == [
        "dials.hole_clearance_rule"]


# --- real KRT, graded by KiCad ------------------------------------------------

def _errors(routed: Path, rules: Path) -> dict:
    return engines.grade_routed(rules, routed, KiCadCli(), workdir=routed.parent)


@pytest.mark.krt
@pytest.mark.parametrize("rule, holes", [(False, True), (True, False)])
def test_real_krt_keeps_a_vias_hole_off_a_track_by_the_rule(tmp_path, rule, holes):
    """Without the rule the via goes in the narrow part. When that half goes green KRT holds
    the board's own value, and the rule and the note in LIMITATIONS.md can go."""
    require_krt()
    pcb, out = _channel(tmp_path / "in.kicad_pcb"), tmp_path / "out" / "o.kicad_pcb"
    res = KiCadRoutingToolsBackend().route_pcb(
        pcb, out, nets=["X"], locked_nets=["X"], options={"hole_clearance_rule": rule},
        timeout_s=120)
    assert res.ok and res.stats["hole_clearance_rule"]["applied"] is rule
    graded = _errors(out, pcb)
    assert graded["unconnected_after"] == 0 and re.search(r"\(via\b", out.read_text())
    assert bool(graded["drc_errors_by_type"].get("hole_clearance")) is holes
    assert set(graded["drc_errors_by_type"]) <= {"hole_clearance"}
    assert not out.with_suffix(".kicad_dru").exists()
