"""SR-3382 — hang a two-pin companion on the IC pin it serves, then draw the wire.

The placement springs join part centres, so the companion of an IC pin settles
on whichever side the solve leaves it; 21 of the 35 nets the routine corpus
ships as labels have theirs behind the pin (SR-3166). ``sch_gd/pin_pose`` writes
a spec ``draw`` chain for such a companion (the SR-693 grammar), the lane search
keeps it under the rule a lane shift is kept under, and the combo records it.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch_gd import open_lanes as ol
from silkroute.schematic.authoring.sch_gd import pin_pose as pp
from silkroute.schematic.authoring.sch_gd.verification import golden


@dataclass(frozen=True)
class _Part:
    ref: str
    at_mm: tuple
    rotation_deg: float = 0.0


# --- the option value --------------------------------------------------------

def test_value_round_trips_sorted_and_drops_junk():
    poses = {"R2": ("U1", "6", "down5"), "C5": ("U1", "7", "series")}
    assert pp.encode(poses) == "C5@U1.7=series;R2@U1.6=down5"
    assert pp.decode(pp.encode(poses)) == poses
    assert pp.encode({}) is None
    assert pp.decode(None) == {} and pp.decode("junk") == {} and pp.decode("R1@U1.2=sideways") == {}
    # a multi-unit alias keeps its dots: the pad is what follows the LAST one
    assert pp.decode("R1@U1#u2.3=up5") == {"R1": ("U1#u2", "3", "up5")}


def test_entries_are_draw_chains_in_the_693_grammar():
    from silkroute.schematic.authoring.sch_gd.draw_keys import chain_entry_keys_error
    got = pp.entries("R2@U1.6=down10;C5@U1.7=series")
    assert got == [{"anchor": "U1.7", "chain": [{"series": "C5"}]},
                   {"anchor": "U1.6", "chain": [{"gap_mm": 10.16}, {"shunt_down": "R2"}]}]
    for name, chain in pp.POSES.items():
        assert chain_entry_keys_error({"anchor": "U1.1", "chain": chain("R1")}) is None, name


def test_inject_appends_after_the_authors_entries_once():
    mine = {"anchor": "U1.1", "chain": [{"series": "R9"}]}
    spec = {"parts": [], "nets": [], "draw": [mine]}
    out = pp.inject(spec, "R2@U1.6=up5")
    assert out is not spec and spec["draw"] == [mine]            # a copy
    assert out["draw"][0] is mine and len(out["draw"]) == 2      # the author's index holds
    assert pp.inject(out, "R2@U1.6=up5") is out                  # a re-entered build
    assert pp.inject(spec, None) is spec and pp.inject(spec, "junk") is spec
    assert pp.inject({"parts": []}, "R2@U1.6=up5")["draw"] == pp.entries("R2@U1.6=up5")


# --- candidates --------------------------------------------------------------

def _sheet():
    """U1 (6 pins) with R1 to ground on SIG, R2 to a rail on STRAP, C1 between
    two of its pins, and R3 owned by a template."""
    nets = [SimpleNamespace(name="SIG", nodes=[("U1", "1"), ("R1", "1")]),
            SimpleNamespace(name="STRAP", nodes=[("U1", "2"), ("R2", "1")]),
            SimpleNamespace(name="BOOT", nodes=[("U1", "3"), ("C1", "1")]),
            SimpleNamespace(name="SW", nodes=[("U1", "4"), ("C1", "2")]),
            SimpleNamespace(name="FB", nodes=[("U1", "5"), ("R3", "1")]),
            SimpleNamespace(name="GND", nodes=[("U1", "6"), ("R1", "2"), ("R3", "2")]),
            SimpleNamespace(name="+3V3", nodes=[("R2", "2")])]
    parts = {r: _Part(r, (100.0, 100.0)) for r in ("U1", "R1", "R2", "R3", "C1")}
    res = SimpleNamespace(parts=parts, ref_bboxes=dict.fromkeys(parts, (0, 0, 1, 1)),
                          lane_owned=frozenset(), coupled_decaps=frozenset(), pinned_report={},
                          catalog=None,
                          layer2={"engaged": [{"template": "fb_divider", "owns_refs": ["R3"]}]})
    return res, SimpleNamespace(nets=nets)


def test_the_likeliest_pose_follows_where_the_other_pad_goes():
    _res, circuit = _sheet()
    assert pp.pose_order(circuit, "R1", "SIG")[0] == "down5"        # to ground: below the row
    assert pp.pose_order(circuit, "R2", "STRAP")[0] == "up5"        # to a rail: above it
    assert pp.pose_order(circuit, "C1", "BOOT")[0] == "series"      # to a signal: on the axis
    assert sorted(pp.pose_order(circuit, "C1", "BOOT")) == sorted(pp.POSES)
    # a ground glyph is never drawn above its part, nor a rail's below it
    assert not any(p.startswith("up") for p in pp.pose_order(circuit, "R1", "SIG"))
    assert not any(p.startswith("down") for p in pp.pose_order(circuit, "R2", "STRAP"))


def test_candidates_pose_the_nets_own_companion_on_its_side_pin(monkeypatch):
    from silkroute.schematic.authoring.sch import geometry as g
    res, circuit = _sheet()
    out = {"1": (-1.0, 0.0), "3": (1.0, 0.0), "5": (0.0, -1.0)}
    monkeypatch.setattr(g, "pin_outward_unit", lambda part, pad, cat: out.get(str(pad), (1.0, 0.0)))
    got = pp.candidates(res, circuit, "SIG", {})
    assert got == [{"R1": ("U1", "1", pose)} for pose in pp._TO_GROUND]
    # a pose already kept rides along, and its part is not posed twice
    held = {"R1": ("U1", "1", "down5")}
    assert pp.candidates(res, circuit, "SIG", held) == []
    assert all(c["R1"] == held["R1"] for c in pp.candidates(res, circuit, "BOOT", held))
    # a template's part, and a pin that leaves its part upward, make none
    assert pp.candidates(res, circuit, "FB", {}) == []
    monkeypatch.setattr(g, "pin_outward_unit", lambda part, pad, cat: (0.0, -1.0))
    assert pp.candidates(res, circuit, "SIG", {}) == []


# --- the search --------------------------------------------------------------

def _res(labels_on: set):
    from silkroute.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph
    res, _circuit = _sheet()
    geo = Geometry()
    geo.labels = [LabelGlyph(net=n, at=(0.0, float(i)), rotation=0)
                  for n in sorted(labels_on) for i in range(2)]
    geo.label_last_resort = {n: {"crossings_before": 1, "crossed": []} for n in labels_on}
    res.geometry = geo
    res.net_render = dict.fromkeys(labels_on, "wire")
    return res


def _fake(monkeypatch, wires, refuses=lambda trial: None):
    """A pipeline where ``wires(combo)`` says which nets a combo takes off labels."""
    from silkroute.schematic.authoring.sch import geometry as g
    monkeypatch.setattr(g, "pin_outward_unit", lambda part, pad, cat: (1.0, 0.0))
    monkeypatch.setattr(ol, "shipped",
                        lambda spec, combo: _res({"SIG", "STRAP"} - set(wires(combo))))
    monkeypatch.setattr(ol, "step_refusal",
                        lambda ctx, trial, current, base_area: refuses(trial))
    monkeypatch.setattr(pp, "TRACE", [])
    monkeypatch.setattr(pp, "ENABLED", True)
    _res0, circuit = _sheet()
    return SimpleNamespace(spec={}, circuit=circuit)


def test_search_keeps_the_first_pose_that_wires_a_net_and_goes_on(monkeypatch):
    def wires(combo):
        poses = pp.decode(combo.get("pin_pose"))
        return {n for n, ref, pose in (("SIG", "R1", "series"), ("STRAP", "R2", "up10"))
                if poses.get(ref, ("", "", ""))[2] == pose}
    ctx = _fake(monkeypatch, wires)
    out = pp.search(ctx, {"open_lanes": "0"}, 1.0)
    assert out == {"open_lanes": "0", "pin_pose": "R1@U1.1=series;R2@U1.2=up10"}
    assert [t["outcome"] for t in pp.TRACE].count("kept") == 2
    assert len(pp.TRACE) <= pp.MAX_TRIALS


def test_search_keeps_nothing_it_is_refused_and_stays_inside_its_budget(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: {"SIG"} if combo.get("pin_pose") else set(),
                refuses=lambda trial: "draws a wire crossing")
    combo = {"open_lanes": "0"}
    assert pp.search(ctx, combo, 1.0) is combo
    per_net = {n: sum(1 for t in pp.TRACE if t["net"] == n) for n in ("SIG", "STRAP")}
    assert len(pp.TRACE) <= pp.MAX_TRIALS and max(per_net.values()) <= pp.MAX_TRIALS_PER_NET
    assert {t["outcome"] for t in pp.TRACE} <= {"draws a wire crossing", "no net comes off labels"}


def test_a_pose_that_puts_another_net_on_labels_is_not_kept(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: set())
    monkeypatch.setattr(ol, "shipped", lambda spec, combo: _res(
        {"STRAP", "BOOT"} if combo.get("pin_pose") else {"SIG", "STRAP"}))
    combo = {"open_lanes": "0"}
    assert pp.search(ctx, combo, 1.0) is combo
    assert {t["outcome"] for t in pp.TRACE} == {"puts another net on labels"}


def test_a_pose_refused_for_a_port_name_is_offered_once_with_port_labels(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: {"SIG"} if combo.get("pin_pose") else set(),
                refuses=lambda trial: None if trial[0].get("port_labels")
                else "drops a port name or the legibility floor")
    out = pp.search(ctx, {"open_lanes": "0"}, 1.0)
    assert out["port_labels"] is True and pp.decode(out["pin_pose"]).keys() == {"R1"}
    assert [(t["port_labels"], t["outcome"]) for t in pp.TRACE[:2]] == [
        (False, "drops a port name or the legibility floor"), (True, "kept")]


def test_search_is_off_by_switch_and_for_a_combo_that_already_carries_poses(monkeypatch):
    ctx = _fake(monkeypatch, lambda combo: {"SIG"})
    carried = {"open_lanes": "0", "pin_pose": "R1@U1.1=series"}
    assert pp.search(ctx, carried, 1.0) is carried
    monkeypatch.setattr(pp, "ENABLED", False)
    combo = {"open_lanes": "0"}
    assert pp.search(ctx, combo, 1.0) is combo and pp.TRACE == []


# --- on the corpus -----------------------------------------------------------

def _recorded(fixture: str) -> dict:
    return json.loads(golden._combo_path(fixture).read_text())["combo"]


def _posed_fixtures() -> list:
    # single poses only: a side comb's chain items (SR-3437) are the same option
    return [fx for fx in golden.list_fixtures() if pp.decode(_recorded(fx).get("pin_pose"))]


def test_a_pose_on_a_part_with_no_symbol_in_the_spec_is_drawn():
    """A corpus resistor names no ``symbol``; the chain walker read
    ``part.symbol`` and declined it as "not a placed 2-pin part"."""
    from silkroute.schematic.authoring.sch_gd.glue import _run_once
    spec = golden.load_spec("max38641")
    assert not next(p for p in spec["parts"] if p["ref"] == "R2").get("symbol")
    res = _run_once(copy.deepcopy(spec), pin_pose="R2@U1.6=series")
    said = [r for r in res.diag.records if r.component == "user_pose"]
    assert any(r.decision == "posed" for r in said), [r.rationale for r in said]
    assert not any("not a placed 2-pin part" in r.rationale for r in said)


def test_no_pose_is_the_same_build_and_the_authors_draw_report_lists_none():
    from silkroute.schematic.authoring.sch_gd.draw_report import build_draw_report
    from silkroute.schematic.authoring.sch_gd.glue import _run_once
    spec = golden.load_spec("max38641")
    a = _run_once(copy.deepcopy(spec))
    b = _run_once(copy.deepcopy(spec), pin_pose=None)
    assert golden._serialize(a) == golden._serialize(b)
    posed = _run_once(copy.deepcopy(spec), pin_pose="R2@U1.6=series")
    assert "draw" not in spec and build_draw_report(spec, posed.diag) is None


def test_the_selector_does_not_search_for_poses_by_default():
    """The blind judge preferred the unposed sheet on all four the search
    moved (see ``pin_pose.ENABLED``); no routine golden carries a pose."""
    assert pp.ENABLED is False
    assert _posed_fixtures() == []


@pytest.mark.parametrize("fixture", _posed_fixtures())
def test_a_recorded_pose_wires_a_net_and_puts_none_on_labels(fixture):
    """The sheet the recorded combo ships connects strictly fewer nets by name
    than the same combo without its poses (and without the ``port_labels`` the
    search may have added with them)."""
    spec, combo = golden.load_spec(fixture), _recorded(fixture)
    posed = ol._labels(ol.shipped(spec, combo))
    bare = {k: v for k, v in combo.items() if k != "pin_pose"}
    plain = ol._labels(ol.shipped(spec, bare))
    if not posed < plain:
        plain = ol._labels(ol.shipped(spec, {k: v for k, v in bare.items() if k != "port_labels"}))
    assert posed < plain, (sorted(posed), sorted(plain))
