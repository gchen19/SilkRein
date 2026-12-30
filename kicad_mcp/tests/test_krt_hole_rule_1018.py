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
    (0.0, {}, "asks for no hole clearance"), (0.25, {"enabled": False}, "not asked for"),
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


def test_only_a_run_that_asks_has_the_rule(tmp_path, fake_krt, monkeypatch):
    """It closes fewer nets on some boards. On by default it still would not be put on top
    of the guard, which adds nothing to it (measured on solar_charger)."""
    backend, seen = fake_krt
    assert _route(backend, tmp_path)[0]["applied"] is False
    monkeypatch.setattr(krt_hole_rule, "ON_BY_DEFAULT", True)
    assert _route(backend, tmp_path)[0]["applied"] is True
    assert _route(backend, tmp_path, hole_clearance_guard=True)[0]["applied"] is False
    assert _route(backend, tmp_path, hole_clearance_guard=True,
                  hole_clearance_rule=True)[0]["applied"] is True
    assert _route(backend, tmp_path, hole_clearance_rule=False)[0]["applied"] is False
    assert [bool(s) for s in seen] == [False, True, False, True, False]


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
