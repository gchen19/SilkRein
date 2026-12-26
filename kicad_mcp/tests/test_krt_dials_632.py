"""#632: three KRT dials that did not do what they say.

* the intent compiler's via-cost baseline is KRT's own default, and equal weights
  send no ``--via-cost`` at all;
* ``guide_corridor`` passes the flags that make KRT follow the line it draws, and
  the line does not ship in the routed board;
* a caller's ``krt_env`` no longer costs the run its timeout reserve.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from silkrein.route import intent_krt as ik
from silkrein.route.autorouter import engines, routability_backend
from silkrein.route.autorouter.krt_run import KrtRun
from silkrein.route.autorouter.residual_route import add_guide_corridor, erase_guide_corridor
from silkrein.route.autorouter.routability import KiCadRoutingToolsBackend
from silkrein.route.intent import validate_intent

from .test_krt_timeout_budget_2186 import _FakeKrt, _route_krt

GUIDE = [(10.0, 10.0), (15.0, 4.0), (20.0, 10.0)]


# --- the via-cost baseline ----------------------------------------------------

def _via_cost(vias: float, length: float) -> int | None:
    intent, errors = validate_intent({"objective": {"vias": vias, "length": length}})
    assert errors == []
    return ik.compile_intent_krt(intent)[0].via_cost


@pytest.mark.parametrize(("name", "ours"), [("VIA_COST", ik.KRT_DEFAULT_VIA_COST),
                                            ("TURN_COST", ik.KRT_DEFAULT_TURN_COST)])
def test_the_baseline_is_the_pinned_krts_own_default(name, ours):
    krt_dir = KiCadRoutingToolsBackend().dir
    defaults = krt_dir / "py_router" / "routing_defaults.py" if krt_dir else None
    if defaults is None or not defaults.is_file():
        pytest.skip("no KRT checkout to compare with")
    m = re.search(rf"^{name}\s*=\s*(\d+)", defaults.read_text(), re.MULTILINE)
    assert m, f"KRT moved {name}: find its new home and point this test at it"
    assert int(m.group(1)) == ours


def test_equal_weights_leave_krts_price_alone():
    assert _via_cost(1.0, 1.0) is None
    assert _via_cost(2.5, 2.5) is None
    with ik.intent_krt_active(ik.compile_intent_krt(
            validate_intent({"objective": {"vias": 1.0, "length": 1.0}})[0])[0]):
        args = ik.krt_route_args("/nowhere/r.kicad_pcb", None, lambda f: True)
    assert "--via-cost" not in args["flags"]


def test_four_times_dearer_is_four_times_krts_default():
    assert _via_cost(4.0, 1.0) == 4 * ik.KRT_DEFAULT_VIA_COST
    assert _via_cost(1.0, 2.0) == round(ik.KRT_DEFAULT_VIA_COST / 2)


# --- the bend weight (#655) ---------------------------------------------------

def _turn_cost(objective: dict) -> tuple[int | None, set[str]]:
    intent, errors = validate_intent({"objective": objective})
    assert errors == []
    compiled, ign = ik.compile_intent_krt(intent)
    return compiled.turn_cost, {i["field"] for i in ign}


def test_the_bend_weight_scales_krts_turn_cost():
    assert _turn_cost({"bends": 3.0}) == (3 * ik.KRT_DEFAULT_TURN_COST, set())
    assert _turn_cost({"bends": 0.0}) == (0, set())
    assert _turn_cost({"bends": 1.0, "length": 2.0}) == (ik.KRT_DEFAULT_TURN_COST // 2, set())
    assert _turn_cost({"bends": 2.0, "length": 2.0}) == (None, set())    # equal: KRT's own


@pytest.mark.parametrize("objective", [
    {"vias": 2.0, "length": 2.0}, {"length": 4.0}, {"length": 0.5}, {"vias": 4.0}])
def test_an_intent_that_leaves_bends_out_keeps_krts_own_turn_cost(objective):
    assert _turn_cost(objective) == (None, set())
    intent = validate_intent({"objective": objective})[0]
    assert intent.objective.bends is None
    assert validate_intent(intent.to_dict())[0] == intent        # still left out after JSON
    assert "objective.bends" not in ik.compile_intent_krt(intent)[0].applied


def test_a_huge_bend_weight_is_capped_and_says_so():
    assert _turn_cost({"bends": 100.0}) == (ik.KRT_MAX_TURN_COST, set())
    assert _turn_cost({"bends": 1e6}) == (ik.KRT_MAX_TURN_COST, {"objective.bends"})
    compiled, _ = ik.compile_intent_krt(validate_intent({"objective": {"bends": 1e6}})[0])
    assert "objective.bends" not in compiled.applied             # one list, not both


def test_without_a_length_weight_the_bend_weight_is_named_as_ignored():
    assert _turn_cost({"bends": 3.0, "length": 0.0}) == (
        None, {"objective.length", "objective.bends"})
    assert _turn_cost({"length": 0.0}) == (None, {"objective.length"})


@pytest.mark.parametrize("speaks", [True, False])
def test_the_turn_cost_reaches_route_py_or_is_reported(speaks):
    compiled = ik.compile_intent_krt(validate_intent({"objective": {"bends": 2.0}})[0])[0]
    with ik.intent_krt_active(compiled):
        args = ik.krt_route_args("/nowhere/r.kicad_pcb", None,
                                 lambda flag: speaks or flag != "--turn-cost")
    assert args["flags"] == (["--turn-cost", "2000"] if speaks else [])
    assert [i["field"] for i in args["ignored"]] == ([] if speaks else ["objective.bends"])


# --- the guide corridor -------------------------------------------------------

def _pad(ref: str, x: float, y: float, net: str) -> str:
    return (f'\t(footprint "T:P" (layer "F.Cu") (uuid "{ref}") (at {x} {y})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))\n'
            f'\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask")'
            f' (net {net}) (uuid "{ref}p")))\n')


def _board(path: Path, extra: str = "") -> Path:
    """Two pads on one net, 10 mm apart on a straight line at y = 10."""
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
        '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)'
        ' (39 "User.1" user))\n'
        '\t(net 0 "")\n\t(net 1 "A")\n'
        + _pad("P1", 10, 10, '1 "A"') + _pad("P2", 20, 10, '1 "A"') + extra
        + '\t(gr_rect (start 0 0) (end 30 20) (stroke (width 0.05) (type solid))'
          ' (layer "Edge.Cuts") (uuid "edge"))\n)\n')
    return path


@pytest.fixture
def fake_krt(monkeypatch):
    """A KRT whose ``route.py`` is never run: ``seen`` gets its argv and the
    board text it was handed."""
    seen: dict = {}
    krt = KiCadRoutingToolsBackend()
    monkeypatch.setattr(krt, "available", lambda: (True, None))
    monkeypatch.setattr(krt, "script", lambda name: Path("/krt") / name)
    monkeypatch.setattr(krt, "_script_speaks", lambda script, token: True)

    def run(cmd, timeout_s, pcb_out, env_extra=None, **_):
        seen.update(cmd=[str(c) for c in cmd], board=Path(pcb_out).read_text())
        krt.pth_layers_normalized = 0
        return KrtRun(returncode=0, stdout="", stderr="", seconds=0.0)

    monkeypatch.setattr(krt, "_run_krt_streamed", run)
    monkeypatch.setattr(routability_backend, "hole_clearance_risk", lambda out, src: None)
    return krt, seen


def test_the_flags_go_with_the_line_and_the_line_does_not_ship(tmp_path, fake_krt):
    krt, seen = fake_krt
    pcb, out = _board(tmp_path / "in.kicad_pcb"), tmp_path / "o" / "r.kicad_pcb"
    res = krt.route_pcb(pcb, out, nets=["A"], options={
        "guide_corridor": GUIDE, "guide_corridor_layer": "User.2",
        "guide_corridor_spacing": 0.5})
    assert res.ok
    i = seen["cmd"].index("--guide-corridor")
    assert seen["cmd"][i:i + 5] == ["--guide-corridor", "--guide-corridor-layer", "User.2",
                                    "--guide-corridor-spacing", "0.5"]
    assert seen["board"].count("gr_line") == 2               # KRT saw it
    assert "gr_line" not in out.read_text()                    # the design does not carry it
    assert res.stats["guide_corridor"] == {"layer": "User.2", "lines_erased": 2, "points": 3}


@pytest.mark.parametrize("end", [
    {"returncode": 1}, {"returncode": None, "timed_out": True}])
def test_a_run_that_failed_leaves_no_guide_behind_either(tmp_path, fake_krt, monkeypatch, end):
    krt, _seen = fake_krt
    monkeypatch.setattr(krt, "_run_krt_streamed", lambda *a, **k: KrtRun(
        stdout="", stderr="", seconds=0.0, **end))
    krt.pth_layers_normalized = 0
    out = tmp_path / "o" / "r.kicad_pcb"
    res = krt.route_pcb(_board(tmp_path / "in.kicad_pcb"), out, options={"guide_corridor": GUIDE})
    assert not res.ok
    assert "gr_line" not in out.read_text()


@pytest.mark.parametrize("layer", ["F.Cu", "In1.Cu", "Edge.Cuts", "F.SilkS"])
def test_a_guide_is_not_drawn_on_a_layer_the_board_is_made_from(tmp_path, fake_krt, layer):
    """KRT turns a line drawn on outer copper into silkscreen, where it stayed."""
    krt, seen = fake_krt
    out = tmp_path / "o" / "r.kicad_pcb"
    res = krt.route_pcb(_board(tmp_path / "in.kicad_pcb"), out, options={
        "guide_corridor": GUIDE, "guide_corridor_layer": layer})
    assert not res.ok and layer in res.reason
    assert seen == {} and not out.exists()


def test_no_guide_no_flag_no_stat(tmp_path, fake_krt):
    krt, seen = fake_krt
    res = krt.route_pcb(_board(tmp_path / "in.kicad_pcb"), tmp_path / "o" / "r.kicad_pcb")
    assert not any(c.startswith("--guide") for c in seen["cmd"])
    assert "guide_corridor" not in res.stats


def test_the_authors_own_lines_on_that_layer_stay(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _board(pcb)
    add_guide_corridor(pcb, [(1, 1), (2, 2)])                  # the author's drawing
    before = pcb.read_text()
    add_guide_corridor(pcb, GUIDE)
    assert erase_guide_corridor(pcb, GUIDE) == 2
    assert pcb.read_text() == before
    # and one identical to a guide segment is not taken with it
    add_guide_corridor(pcb, GUIDE[:2])
    before = pcb.read_text()
    add_guide_corridor(pcb, GUIDE)
    assert erase_guide_corridor(pcb, GUIDE) == 2
    assert pcb.read_text() == before


@pytest.mark.parametrize(("points", "speaks", "why"), [
    (GUIDE, False, "--guide-corridor"), ([(1.0, 1.0)], True, "at least 2")])
def test_a_guide_that_cannot_be_served_is_refused_by_name(
        tmp_path, fake_krt, monkeypatch, points, speaks, why):
    krt, seen = fake_krt
    monkeypatch.setattr(krt, "_script_speaks", lambda script, token: speaks)
    out = tmp_path / "o" / "r.kicad_pcb"
    res = krt.route_pcb(_board(tmp_path / "in.kicad_pcb"), out,
                        options={"guide_corridor": points})
    assert not res.ok and why in res.reason
    assert seen == {} and not out.exists()                    # nothing run, nothing written
    assert krt.capabilities().guide_corridor is speaks


def _krt_ready() -> bool:
    return bool(KiCadRoutingToolsBackend().available()[0])


@pytest.mark.skipif(not _krt_ready(), reason="KRT is not provisioned")
def test_a_real_krt_route_follows_the_guide(tmp_path):
    """Straight, the track stays at y = 10; the guide's peak is at y = 4."""
    pcb = _board(tmp_path / "in.kicad_pcb")
    top = {}
    for name, opts in (("straight", {}), ("guided", {"guide_corridor": GUIDE})):
        out = tmp_path / name / "r.kicad_pcb"
        res = KiCadRoutingToolsBackend().route_pcb(
            pcb, out, nets=["A"], timeout_s=120,
            options={"clearance": 0.2, "track_width": 0.25, "grid_step": 0.1, **opts})
        assert res.ok and res.stats["failed_single"] == [], res.reason
        ys = [float(y) for seg in re.findall(r"\(segment.*?\(net", out.read_text(), re.DOTALL)
              for y in re.findall(r"\((?:start|end)\s+\S+\s+([\d.]+)\)", seg)]
        assert ys, "KRT laid no track"
        top[name] = min(ys)
        assert "gr_line" not in out.read_text()
    assert top["straight"] > 9.0
    assert top["guided"] < 5.0


# --- the timeout reserve ------------------------------------------------------

def test_krt_env_keeps_the_reserve_and_the_fallback_keeps_the_knobs(tmp_path):
    fake = _FakeKrt(["timeout_no_board", "ok"])
    mine = {"KICAD_X": "1", "KICAD_NET_RESCUE": "3"}
    res = _route_krt(tmp_path, fake, timeout_s=600.0, krt_options={"krt_env": mine})
    assert [c["timeout_s"] for c in fake.calls] == [420.0, 180.0]
    assert fake.calls[0]["env"] == mine
    want = {"KICAD_X": "1", **engines.KRT_FALLBACK_ENV}       # rescue off wins
    assert fake.calls[1]["env"] == want
    assert res["ok"] and res["timeout_fallback"]["env"] == want
