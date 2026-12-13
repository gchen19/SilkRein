"""SR-3516 / SR-3496 — a name drawn twice on one pin, and a rail's wire given up for a glyph.

* The de-rake conversion (``glue_stages_refine._stage_derake_convert``) runs
  after ``port_labels``. A wired net whose port name sits on a pin got that
  pin's label a second time when the net was converted: tps61088 BOOT at C4
  (honest count on), tps546c25 PHASE at C12 (the sheet main ships).
* ``open_lanes.step_refusal`` counts the nets joined by label, never the rails.
  tps546c25 with the honest count on: C11 one lane left wires VDRV and pushes
  C10 off U1's VCC pin, so VCC goes from a wire to two glyphs.
"""
from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest
from silkroute.parts.authoring.pcb.spec_parse import parse_spec
from silkroute.schematic.authoring.sch_gd import glue_stages_refine as refine
from silkroute.schematic.authoring.sch_gd import open_lanes
from silkroute.schematic.authoring.sch_gd.ir import LabelGlyph, PowerSym
from silkroute.schematic.authoring.sch_gd.layer1_geometry import same_ink
from silkroute.schematic.authoring.sch_gd.registry_frames import _netlist_preserved_or_unknown
from silkroute.schematic.authoring.sch_gd.verification import emit_cache, golden

#: What the selector ships for tps61088 with the honest count on (SR-3532).
_TPS61088 = {"decap_anchor": True, "derake_body_ride": True, "port_labels": True,
             "open_lanes": "R4:-38.1,-33.02"}


@pytest.fixture
def honest_count(monkeypatch):
    monkeypatch.setattr(same_ink, "COUNT_ON_DRAWN_LINE", True)
    emit_cache.clear()
    yield
    emit_cache.clear()


def _doubled(res) -> list:
    """``[(net, x, y)]`` — every point that carries two labels of one net."""
    seen = Counter((lb.net, f"{lb.at[0]:.4f}", f"{lb.at[1]:.4f}") for lb in res.geometry.labels)
    return sorted(k for k, n in seen.items() if n > 1)


def _build(fixture: str, combo: dict):
    spec = golden.load_spec(fixture)
    return spec, golden.shipped_build(spec, emit_cache.cached_run_once(spec, combo), combo)


def test_a_name_is_found_at_the_point_the_serializer_writes():
    labels = [LabelGlyph(at=(10.0, 20.00001), net="BOOT"), LabelGlyph(at=(10.0, 30.0), net="SW")]
    assert refine._named_at(labels, "BOOT", (10.000004, 20.0))
    assert not refine._named_at(labels, "SW", (10.0, 20.0))        # another net's name
    assert not refine._named_at(labels, "BOOT", (10.0, 20.01))     # one row off
    assert not refine._named_at([], "BOOT", (10.0, 20.0))


def test_boot_is_named_once_at_c4_and_still_connected(honest_count):
    spec, res = _build("tps61088", _TPS61088)
    assert _doubled(res) == []
    boot = [lb for lb in res.geometry.labels if lb.net == "BOOT"]
    assert len(boot) == 2 and sum(1 for lb in boot if lb.is_port) == 1
    assert not [w for w in res.geometry.wires if w.net == "BOOT"]
    assert _netlist_preserved_or_unknown(res, spec) is True


def test_the_switch_restores_the_second_name(honest_count, monkeypatch):
    monkeypatch.setattr(refine, "ONE_NAME_PER_PIN", False)
    _, res = _build("tps61088", _TPS61088)
    assert [k[0] for k in _doubled(res)] == ["BOOT"]


def test_rail_glyphs_leave_out_grounds_and_flags():
    syms = [PowerSym(at=(0.0, 0.0), net="VCC"), PowerSym(at=(5.0, 0.0), net="VCC"),
            PowerSym(at=(0.0, 5.0), net="GND"), PowerSym(at=(0.0, 9.0), net="AGND"),
            PowerSym(at=(9.0, 0.0), net="V+", lib="power:PWR_FLAG"),
            PowerSym(at=(9.0, 9.0), net="+3V3")]
    res = SimpleNamespace(geometry=SimpleNamespace(power_symbols=syms))
    assert open_lanes.rail_glyphs(res) == {"VCC": 2, "+3V3": 1}


def test_a_step_names_its_seeded_and_posed_parts():
    assert open_lanes.step_parts({"open_lanes": "C3:0,2.54;R5:5.08,0"},
                                 {"open_lanes": "C3:0,2.54"}) == {"R5"}
    assert open_lanes.step_parts({"open_lanes": "0", "pin_pose": "R1@U1.3=up5"},
                                 {"open_lanes": "0"}) == {"R1"}
    assert open_lanes.step_parts({"open_lanes": "0"}, {"open_lanes": "0"}) == frozenset()


def test_only_a_bystanders_rail_is_held():
    def res(n):
        return SimpleNamespace(geometry=SimpleNamespace(
            power_symbols=[PowerSym(at=(float(i), 0.0), net="VCC") for i in range(n)]))
    circuit = SimpleNamespace(nets=[
        SimpleNamespace(name="VCC", nodes=[("U1", "5"), ("C10", "1")]),
        SimpleNamespace(name="VDRV", nodes=[("U1", "6"), ("C11", "1")])])
    cur = ({"open_lanes": "0"}, res(1))
    # C11 is not on VCC: the second glyph is C10's wire, a bystander's
    held = open_lanes.splits_a_bystander_rail
    assert held(circuit, ({"open_lanes": "C11:-2.54,0"}, res(2)), cur)
    # C10 moved itself and carries its own glyph
    assert not held(circuit, ({"open_lanes": "C10:-2.54,0"}, res(2)), cur)
    assert not held(circuit, ({"open_lanes": "C11:-2.54,0"}, res(1)), cur)


@pytest.mark.slow
@pytest.mark.parametrize("seed,why", [
    ("C11:-2.54,0", "gives up another part's rail wire for a glyph"),
    ("C11:0,2.54", None),          # the move main ships keeps VCC on its wire
])
def test_c11_may_not_be_moved_at_the_cost_of_the_vcc_wire(honest_count, monkeypatch, seed, why):
    spec = golden.load_spec("tps546c25")
    ctx = SimpleNamespace(spec=spec, circuit=parse_spec(spec, strict=False))
    cur = {"port_labels": True}
    tri = {**cur, "open_lanes": seed}
    current, trial = (cur, open_lanes.shipped(spec, cur)), (tri, open_lanes.shipped(spec, tri))
    assert open_lanes._labels(trial[1]) < open_lanes._labels(current[1])     # VDRV is wired
    area = open_lanes.ink_area(current[1])
    assert open_lanes.step_refusal(ctx, trial, current, area) == why
    if why:
        assert open_lanes.rail_glyphs(current[1]) == {"VCC": 1}
        assert open_lanes.rail_glyphs(trial[1]) == {"VCC": 2}
        monkeypatch.setattr(open_lanes, "HOLD_RAIL_WIRES", False)
        assert open_lanes.step_refusal(ctx, trial, current, area) is None
