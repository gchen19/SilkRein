"""SR-3245 — wires first: a crossing is repaired with wires before a net becomes
labels, the placement levers fire on their own geometry, and a label that was
the last resort is recorded as one.

Three levels, one rule (user, 2026-12-08, on SR-3165): *optimise the wires first;
a label replaces a wire only after wire routing has been tried and failed.*

* ``layer1_geometry/crossing_wire_first`` — what the L3 crossing actor tries
  before it converts a net (reroute, lane shift), and the record it leaves.
* ``lever_wire_first`` — ``connector_ic_compact`` fires on a companion flung
  behind the body, ``comb_planner`` on a last-resort label; neither needs the
  incumbent frame to score a defect.
* ``registry_select`` — the rescue prefers a closure with fewer nets on labels
  when the sheet it ships is no worse.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch_gd import lever_wire_first as lw
from silkroute.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from silkroute.schematic.authoring.sch_gd.layer1_geometry import crossing_wire_first as wf


@pytest.fixture(autouse=True)
def _in_stage_repair_on(monkeypatch, request):
    """The in-stage redrawing ships OFF (``wf.IN_STAGE_REPAIR``); the tests of
    the repairs turn it on. The corpus tests at the bottom run as shipped."""
    if not request.node.name.startswith("test_the_recorded_pick_keeps_its_wires"):
        monkeypatch.setattr(wf, "IN_STAGE_REPAIR", True)


def _ctx(geo, pins, tips, outward=None, movable=("A", "B")):
    return wf.WireFirstCtx(ref_bboxes={}, net_pins=pins, pin_tips=tips,
                           pin_outward=outward or {}, movable=frozenset(movable))


def _gate(geo):
    """A stand-in for the L3 serialized gate: (lex, crossings, shorts)."""
    def score():
        return ((0, 0, 0, 0), wf.net_crossings(geo, "A"), 0)

    def accepted(pre, post):
        return post[1] < pre[1] and post[2] <= pre[2] and post[0][:3] <= pre[0][:3]
    return score, accepted


def _z_sheet():
    """Net A: a Z from U1.1 (0, 0) to U2.1 (20, 10) whose middle segment runs
    up x = 10. Net B: a short stub (8, 5) -> (12, 5) across it. A's ends are
    pinned by long end segments; B is a rail, so only A may move."""
    geo = Geometry(wires=[WireSeg(a=(0.0, 0.0), b=(10.16, 0.0), net="A"),
                          WireSeg(a=(10.16, 0.0), b=(10.16, 10.16), net="A"),
                          WireSeg(a=(10.16, 10.16), b=(20.32, 10.16), net="A"),
                          WireSeg(a=(8.89, 5.08), b=(12.7, 5.08), net="B")])
    tips = {("U1", "1"): (0.0, 0.0), ("U2", "1"): (20.32, 10.16),
            ("U3", "1"): (8.89, 5.08), ("U4", "1"): (12.7, 5.08)}
    pins = {"A": {("U1", "1"), ("U2", "1")}, "B": {("U3", "1"), ("U4", "1")}}
    return geo, pins, tips


def test_lane_shift_combs_a_run_past_the_wire_it_crossed():
    geo, pins, tips = _z_sheet()
    ctx = _ctx(geo, pins, tips, movable=("A",))
    assert wf.net_crossings(geo, "A") == 1
    wires = wf._improve(geo, "A", ctx, wf._lane_shapes)
    assert wires is not None
    geo.wires[:] = wires
    assert wf.net_crossings(geo, "A") == 0
    xs = {w.a[0] for w in geo.wires if w.net == "A" and abs(w.a[0] - w.b[0]) < 1e-6}
    assert xs and all(x < 8.89 or x > 12.7 for x in xs), xs     # the riser left B's span
    ends = {p for w in geo.wires if w.net == "A" for p in (w.a, w.b)}
    assert (0.0, 0.0) in ends and (20.32, 10.16) in ends          # the pins did not move


def test_repair_keeps_the_wires_and_reports_which_repair_did_it():
    geo, pins, tips = _z_sheet()
    score, accepted = _gate(geo)
    out, wires = wf.before_conversion(geo, "A", _ctx(geo, pins, tips, movable=("A",)),
                                      score, accepted, diag=None)
    assert wires is None                    # nothing left to convert
    assert out.cleared and out.before == 1 and out.after == 0
    assert out.kept and set(out.kept) <= set(wf.REPAIRS)
    assert geo.label_last_resort == {}


def test_a_label_on_the_segment_pins_it():
    """The slid segment carries the net's label: moving it would leave the label
    on nothing, so that lane shift is not a repair."""
    geo, pins, tips = _z_sheet()
    geo.labels.append(LabelGlyph(at=(10.16, 2.54), net="A"))
    wires = wf._improve(geo, "A", _ctx(geo, pins, tips, movable=("A",)), wf._lane_shapes)
    assert wires is None


def test_a_corner_on_the_foreign_wire_is_not_a_repair():
    """SR-3165's shape: the candidate that turns exactly on B's wire scores no
    strict-interior crossing. It is refused as a contact, and the count is taken
    on the drawn line."""
    geo, _pins, _tips = _z_sheet()
    runs = wf._all_runs(geo.wires)
    on_b = [(0.0, 0.0), (10.16, 0.0), (10.16, 5.08), (20.32, 5.08), (20.32, 10.16)]
    assert wf._touches_foreign(on_b, runs, "A", geo)
    split = [WireSeg(a=(10.16, 0.0), b=(10.16, 5.08), net="A"),
             WireSeg(a=(10.16, 5.08), b=(10.16, 10.16), net="A")]
    geo.wires[1:2] = split
    assert wf.net_crossings(geo, "A") == 1


def test_a_refused_repair_leaves_the_wires_and_the_label_is_recorded_as_last_resort():
    """No lane is free (B spans every lane the riser could reach), so the wires
    come back untouched; when L3 then keeps its conversion the record says which
    repairs were tried first."""
    geo, pins, tips = _z_sheet()
    geo.wires[-1] = WireSeg(a=(-40.0, 5.08), b=(60.0, 5.08), net="B")
    tips[("U3", "1")], tips[("U4", "1")] = (-40.0, 5.08), (60.0, 5.08)
    before = [(w.a, w.b, w.net) for w in geo.wires]
    score, accepted = _gate(geo)
    out, wires = wf.before_conversion(geo, "A", _ctx(geo, pins, tips, movable=("A",)),
                                      score, accepted, diag=None)
    assert wires is not None and not out.cleared
    assert [(w.a, w.b, w.net) for w in geo.wires] == before
    assert out.tried == wf.REPAIRS
    wf.record_last_resort(geo, out, pins=2, diag=None)
    rec = geo.label_last_resort["A"]
    assert rec["wire_repairs_tried"] == list(wf.REPAIRS)
    assert rec["not_tried"] == ["part_shift"] and rec["crossings_left"] == 1


def test_the_switch_restores_the_old_actor(monkeypatch):
    geo, pins, tips = _z_sheet()
    monkeypatch.setattr(wf, "WIRE_FIRST", False)
    score, accepted = _gate(geo)
    out, wires = wf.before_conversion(geo, "A", _ctx(geo, pins, tips), score, accepted, None)
    assert out is None and [(w.a, w.b) for w in wires] == [(w.a, w.b) for w in geo.wires]
    wf.record_last_resort(geo, out, pins=2, diag=None)
    assert geo.label_last_resort == {}


# --- the levers ---------------------------------------------------------------

def _build(labels=(), last_resort=(), render=None, lex=(0, 0, 0, 0)):
    geo = Geometry(labels=[LabelGlyph(at=(float(i), 0.0), net=n) for i, n in enumerate(labels)])
    geo.label_last_resort = {n: {} for n in last_resort}
    res = SimpleNamespace(geometry=geo, net_render=render or {})
    return ({}, res, 0.0, lex, 0, 0, 0)


def test_label_joined_counts_connections_by_name_not_port_names():
    b = _build(labels=["EN", "VIN", "VIN", "VIN", "+3V3", "+3V3"],
               render={"+3V3": "power", "VIN": "wire", "EN": "wire"})
    assert lw.label_joined_nets(b) == {"VIN"}    # EN is a port name, +3V3 a rail


def test_the_rescue_is_armed_by_a_last_resort_label_only():
    assert not lw.rescue_armed(_build(labels=["A", "A"]))
    assert lw.rescue_armed(_build(labels=["A", "A"], last_resort=["A"]))
    assert lw.seeds_fewer_labels(_build(), _build(last_resort=["A"]))
    assert not lw.seeds_fewer_labels(_build(last_resort=["B"]), _build(last_resort=["A"]))


def test_comb_beats_a_label_only_on_a_better_shipped_sheet(monkeypatch):
    from silkroute.schematic.authoring.sch_gd import ship_guard as sg
    ctx = SimpleNamespace(spec={}, circuit=None)
    chosen = _build(last_resort=["A", "B"])
    cand = ({"comb_planner": True}, *_build(last_resort=["A", "C"])[1:])
    from silkroute.schematic.authoring.sch_gd import registry_frames
    lex = {(): (0, 2, 0, 4), (("comb_planner", True),): (0, 1, 0, 4)}
    shorts = {(): (0, 0, 0, 0), (("comb_planner", True),): (0, 0, 0, 0)}
    for name in ("shipped_diag_lex", "shipped_ink_lex", "shipped_prod_lex"):
        monkeypatch.setattr(sg, name,
                            lambda spec, combo, res=None: lex[tuple(sorted(combo.items()))])
    monkeypatch.setattr(registry_frames, "_final_frame_shorts",
                        lambda spec, combo: shorts[tuple(sorted(combo.items()))])
    assert lw.comb_beats_label(ctx, cand, chosen)
    lex[(("comb_planner", True),)] = (0, 3, 0, 0)            # worse HARD when shipped
    assert not lw.comb_beats_label(ctx, cand, chosen)
    lex[(("comb_planner", True),)] = (0, 1, 0, 4)
    more = ({"comb_planner": True}, *_build(last_resort=["A", "C", "D"])[1:])
    assert not lw.comb_beats_label(ctx, more, chosen)        # more last-resort labels
    assert not lw.comb_beats_label(ctx, cand, _build())      # nothing to beat
    shorts[(("comb_planner", True),)] = (0, 3, 0, 0)         # max38641: ships overlay shorts
    assert not lw.comb_beats_label(ctx, cand, chosen)


def _closure_world(monkeypatch, shipped, wire_on=None, shorts=None):
    """Stub what ``closure_keeps_wires`` measures: the three shipped lenses (one
    table), the netlist floor (held) and the wire-on family (per combo key)."""
    from silkroute.schematic.authoring.sch_gd import registry_frames, scoring
    from silkroute.schematic.authoring.sch_gd import ship_guard as sg
    key = lambda combo: tuple(sorted(combo))                              # noqa: E731
    for name in ("shipped_diag_lex", "shipped_ink_lex", "shipped_prod_lex"):
        monkeypatch.setattr(sg, name, lambda spec, combo, res=None: shipped[key(combo)])
    monkeypatch.setattr(registry_frames, "_netlist_preserved_or_unknown", lambda res, spec: True)
    monkeypatch.setattr(registry_frames, "_final_frame_shorts",
                        lambda spec, combo: (shorts or {}).get(key(combo), (0, 0, 0, 0)))
    monkeypatch.setattr(lw, "keeps_names_and_floor", lambda ctx, alt, chosen: True)
    monkeypatch.setattr(scoring, "_orient_override_metrics",
                        lambda res, circuit: (0, (wire_on or {}).get(res.tag, 0), 0, 0, 0))
    return SimpleNamespace(spec={}, circuit=None)


def _tagged(tag, labels, last_resort=()):
    b = _build(labels=labels, last_resort=last_resort)
    b[1].tag = tag
    return ({tag: True}, *b[1:])


def test_the_rescue_takes_a_closure_that_only_takes_nets_off_labels(monkeypatch):
    """tps56a37's shape. The pick names BOOT, MODE and PG; ``wired`` names BOOT
    alone and ships no worse: taken. ``traded`` wires MODE and PG but puts SW on
    labels — fewer nets by count, yet a wire became a label: refused."""
    pick = _tagged("pick", ["BOOT", "BOOT", "MODE", "MODE", "PG", "PG"], ["BOOT", "MODE", "PG"])
    wired = _tagged("wired", ["BOOT", "BOOT"], ["BOOT"])
    traded = _tagged("traded", ["BOOT", "BOOT", "SW", "SW"])
    shipped = {("pick",): (0, 2, 7, 8), ("wired",): (0, 1, 1, 11), ("traded",): (0, 0, 0, 5)}
    ctx = _closure_world(monkeypatch, shipped)
    assert lw.closure_keeps_wires(ctx, wired, pick)
    assert not lw.closure_keeps_wires(ctx, traded, pick)
    assert lw.wired_fold_candidate(ctx, pick, [traded, pick, wired]) is wired
    # a pick with no last-resort label is not the rescue's business
    assert not lw.closure_keeps_wires(ctx, wired, _tagged("pick", ["MODE", "MODE"]))


def test_the_rescue_refuses_a_closure_that_ships_worse_or_wires_through_a_body(monkeypatch):
    pick = _tagged("pick", ["A", "A", "B", "B"], ["A", "B"])
    wired = _tagged("wired", ["A", "A"], ["A"])
    ctx = _closure_world(monkeypatch, {("pick",): (0, 1, 0, 0), ("wired",): (0, 2, 0, 0)})
    assert not lw.closure_keeps_wires(ctx, wired, pick)          # a HARD more when shipped
    # lm2662 {connection_aware_orient}: the "wire" runs through U1 — the shipped
    # lenses exempt a wire through its own part, the wire-on family does not
    ctx = _closure_world(monkeypatch, {("pick",): (0, 1, 0, 0), ("wired",): (0, 0, 0, 0)},
                         wire_on={"wired": 4})
    assert not lw.closure_keeps_wires(ctx, wired, pick)
    ctx = _closure_world(monkeypatch, {("pick",): (0, 1, 0, 0), ("wired",): (0, 0, 0, 0)},
                         shorts={("wired",): (0, 1, 0, 0)})
    assert not lw.closure_keeps_wires(ctx, wired, pick)          # ships an overlay short
    ctx = _closure_world(monkeypatch, {("pick",): (0, 1, 2, 0), ("wired",): (0, 1, 5, 9)})
    assert not lw.closure_keeps_wires(ctx, wired, pick)          # max38641: soft 2 -> 5
    ctx = _closure_world(monkeypatch, {("pick",): (0, 1, 0, 0), ("wired",): (0, 0, 0, 0)})
    assert lw.closure_keeps_wires(ctx, wired, pick)


def test_the_wire_first_rescue_seeds_and_takes_the_wired_closure(monkeypatch):
    """Armed by the pick's last-resort label; seeds the base candidate with fewer
    of them, the orient seed and pin_anchor on the pick and on the base pick;
    takes the closure that only takes nets off labels. Unarmed: no build at all."""
    from silkroute.schematic.authoring.sch_gd import registry_frames
    pick = _tagged("pick", ["A", "A", "B", "B"], ["A", "B"])
    base = _tagged("base", ["A", "A", "B", "B"], ["A", "B"])
    lean = _tagged("lean", ["A", "A", "B", "B"], ["A"])
    wired = _tagged("wired", ["A", "A"], ["A"])
    ctx = _closure_world(monkeypatch, {("pick",): (0, 1, 0, 0), ("wired",): (0, 1, 0, 0)})
    monkeypatch.setattr(registry_frames, "_family", lambda ctx, b: (0, 0, 0))
    asked, built = [], []

    def build(combo):
        asked.append(tuple(sorted(combo)))
        t = _tagged("+".join(sorted(combo)), ["A", "A", "B", "B"], ["A", "B"])
        return (dict(combo), *t[1:])

    def fold(seed, seen):
        return wired if seed[0] == {"base": True, "pin_anchor": True} else seed

    out = lw.rescue(ctx, pick, runs=[base, lean], cheap_best=base, pool=[], built=built,
                    build=build, fold=fold, stop=lambda: False)
    assert out is wired and built == [wired]      # refused seeds never reach the floors
    assert asked == [("lean",), ("connection_aware_orient",), ("pick", "pin_anchor"),
                     ("base", "pin_anchor")]
    asked.clear()
    unarmed = _tagged("pick", ["A", "A"])
    assert lw.rescue(ctx, unarmed, runs=[base, lean], cheap_best=base, pool=[], built=[],
                     build=build, fold=fold, stop=lambda: False) is unarmed and not asked


# --- the two sheets of SR-3245 --------------------------------------------------

def _candidate(fixture, flags):
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch_gd.registry_levers import _Ctx
    from silkroute.schematic.authoring.sch_gd.selection import _build_candidate
    from silkroute.schematic.authoring.sch_gd.verification import golden
    spec = golden.load_spec(fixture)
    circuit = parse_spec(spec, strict=False)
    ctx = _Ctx(spec, circuit, {p.ref: p for p in circuit.parts})
    return ctx, _build_candidate(spec, circuit, dict.fromkeys(flags, True))


def test_tlv70033_compact_fires_on_the_flung_pull_up():
    """R1 (EN pull-up) lands behind U1 in the default pose. The trigger fires on
    that, whatever the frame scores, and the compact pose un-flings it."""
    from silkroute.schematic.authoring.sch_gd import registry_levers as rl
    ctx, flung = _candidate("tlv70033", ["port_labels"])
    assert lw.flung_companions(flung, ctx.circuit) == 1
    assert rl._connector_ic_trigger(ctx, flung)
    _, compact = _candidate("tlv70033", ["port_labels", "connector_ic_compact"])
    assert lw.flung_companions(compact, ctx.circuit) == 0
    clean = (flung[0], flung[1], flung[2], (0, 0, 0, 0), *flung[4:])
    assert rl._connector_ic_trigger(ctx, clean)              # no dirt needed
    assert rl._connector_ic_improves(ctx, compact, (compact[0], flung[1], flung[2],
                                                    compact[3], *flung[4:]))


def test_ams1117_is_not_flung_and_stays_untriggered():
    from silkroute.schematic.authoring.sch_gd import registry_levers as rl
    ctx, base = _candidate("ams1117", [])
    assert lw.flung_companions(base, ctx.circuit) == 0
    if base[3][0] + base[3][1] == 0:
        assert not rl._connector_ic_trigger(ctx, base)


@pytest.mark.parametrize("fixture,wired", [
    ("tlv70033", {"EN", "VIN", "VOUT"}),
    # SR-3292: N_CAPP's wire struck text; the trunk pass labels it (last resort)
    ("lm2662", {"VOUT"}),
])
def test_the_recorded_pick_keeps_its_wires(fixture, wired):
    """The nets main drew as wires on these two sheets are wires at the recorded
    combo (the selection goldens hold the combo), and every net the sheet does
    connect by name is on the last-resort record with the repairs tried."""
    import json

    from silkroute.schematic.authoring.sch_gd.verification import golden
    from silkroute.schematic.authoring.sch_gd.verification.emit_cache import cached_run_once
    spec = golden.load_spec(fixture)
    combo = json.loads((golden.GOLDEN_DIR / f"{fixture}.combo.json").read_text())["combo"]
    res = golden.shipped_build(spec, cached_run_once(spec, combo), combo)
    geo = res.geometry
    has_wire = {w.net for w in geo.wires}
    by_name = {n for n in {lb.net for lb in geo.labels}
               if sum(lb.net == n for lb in geo.labels) >= 2}
    assert wired <= has_wire and not (wired & by_name), (has_wire, by_name)
    assert by_name <= set(geo.label_last_resort), (by_name, geo.label_last_resort)
    # SR-3166: a recorded combo that carries ``open_lanes`` had lanes tried for it.
    lanes = [wf.LANE_OPEN] if combo.get("open_lanes") is not None else []
    for rec in geo.label_last_resort.values():
        assert rec["wire_repairs_tried"] == lanes                    # as shipped
        assert rec["not_tried"] == [*wf.REPAIRS, *([] if lanes else ["part_shift"])]


def test_off_the_stage_moves_no_wire_and_still_records(monkeypatch):
    monkeypatch.setattr(wf, "IN_STAGE_REPAIR", False)
    geo, pins, tips = _z_sheet()
    before = [(w.a, w.b, w.net) for w in geo.wires]
    score, accepted = _gate(geo)
    out, wires = wf.before_conversion(geo, "A", _ctx(geo, pins, tips, movable=("A",)),
                                      score, accepted, diag=None)
    assert wires is not None and out.tried == () and not out.cleared
    assert [(w.a, w.b, w.net) for w in geo.wires] == before
    wf.record_last_resort(geo, out, pins=2, diag=None)
    assert geo.label_last_resort["A"]["not_tried"] == [*wf.REPAIRS, "part_shift"]


# --- SR-3378: wires win over port names ------------------------------------------

def _names_world(monkeypatch, dropped, floor=None, shipped=None, ships=None):
    """``_closure_world`` with the real name guard: the dropped-port detector is
    stubbed per build tag, the legibility floor per combo key (held unless
    ``floor`` says otherwise), and the sheet a combo SHIPS is the candidate
    build itself unless ``ships`` names another for its tag."""
    from silkroute.schematic.authoring.sch_gd import registry_select
    from silkroute.schematic.authoring.sch_gd.layer3_judgment import detectors
    real = lw.keeps_names_and_floor
    ctx = _closure_world(monkeypatch, shipped or {})
    monkeypatch.setattr(lw, "keeps_names_and_floor", real)
    monkeypatch.setattr(detectors, "_dropped_port_nets",
                        lambda res, circuit: set(dropped.get(res.tag, ())))
    asked = []
    monkeypatch.setattr(
        registry_select, "_legibility_not_worse",
        lambda spec, a, c: asked.append(tuple(sorted(a))) or (floor or {}).get(
            tuple(sorted(a)), True))
    world = {}
    monkeypatch.setattr(lw, "_shipped", lambda spec, combo: (ships or {}).get(
        tuple(sorted(combo)), world.get(tuple(sorted(combo)))))
    return ctx, asked, world


def _known(world, *builds):
    for b in builds:
        world[tuple(sorted(b[0]))] = b
    return builds


def test_a_name_that_only_a_last_resort_label_gave_is_not_owed(monkeypatch):
    """tps56a37's MODE: the pick names it only through the labels that replaced
    its wire. The closure that wires it does not owe the name."""
    pick = _tagged("pick", ["BOOT", "BOOT", "MODE", "MODE", "PG", "PG"], ["BOOT", "MODE", "PG"])
    wired = _tagged("wired", ["BOOT", "BOOT"], ["BOOT"])
    ctx, asked, world = _names_world(monkeypatch, {"wired": {"MODE", "PG"}})
    _known(world, pick, wired)
    assert lw.rewired_names(wired, pick) == {"MODE", "PG"}
    assert lw.names_owed(ctx, wired, pick) == frozenset()
    assert lw.admitted(ctx, wired, pick) is wired and asked == [("wired",)]
    # the strict guard, which the rescue and the lane search still use, refuses it
    assert not lw.keeps_names_and_floor(ctx, wired, pick)
    # a net the closure leaves on labels is not rewired: a name dropped with it is owed
    half = _tagged("half", ["BOOT", "BOOT", "PG", "PG"], ["BOOT", "PG"])
    ctx, _, world = _names_world(monkeypatch, {"half": {"MODE", "EN"}})
    _known(world, pick, half)
    assert lw.names_owed(ctx, half, pick) == {"EN"}
    assert lw.admitted(ctx, half, pick) is None
    # a label the pick chose (no last-resort record) is a name it owes
    planned = _tagged("pick", ["BOOT", "BOOT", "MODE", "MODE"], ["BOOT"])
    ctx, _, world = _names_world(monkeypatch, {"wired": {"MODE"}})
    assert lw.names_owed(ctx, wired, planned) == {"MODE"}


def test_a_port_name_is_given_up_only_where_keeping_it_costs_a_wire(monkeypatch):
    """tps56a37's SS: a name ``port_labels`` adds, on a net that was never
    converted. The closure that drops it is weighed against its named twin —
    the same closure with ``port_labels`` on."""
    pick = _tagged("pick", ["BOOT", "BOOT", "MODE", "MODE"], ["BOOT", "MODE"])
    wired = _tagged("wired", ["BOOT", "BOOT"], ["BOOT"])
    twin = _tagged("twin", ["BOOT", "BOOT", "SS"], ["BOOT"])
    lex = {("pick",): (0, 1, 0, 0), ("wired",): (0, 1, 0, 0), ("twin",): (0, 1, 0, 0)}
    dropped = {"wired": {"MODE", "SS"}}
    built = []

    def named_twin(alt):
        built.append(alt[0])
        return twin

    def world_of(**kw):
        ctx, _, world = _names_world(monkeypatch, dropped, **kw)
        _known(world, pick, wired, twin)
        return ctx, world

    # the twin has the wires and the names: it is taken in the closure's place
    ctx, _ = world_of(shipped=lex)
    assert lw.names_owed(ctx, wired, pick) == {"SS"}
    assert lw.admitted(ctx, wired, pick, named_twin) is twin and built == [{"wired": True}]
    # the twin ships a HARD more (tps56a37: three struck port labels): no sheet
    # has both, the wire wins and SS is given up
    ctx, _ = world_of(shipped={**lex, ("twin",): (0, 2, 0, 0)})
    assert lw.admitted(ctx, wired, pick, named_twin) is wired
    # the twin keeps the name by putting MODE back on labels: same
    relabel = _tagged("twin", ["BOOT", "BOOT", "MODE", "MODE", "SS"], ["BOOT", "MODE"])
    ctx, world = world_of(shipped=lex)
    _known(world, relabel)
    assert lw.admitted(ctx, wired, pick, lambda alt: relabel) is wired
    # the twin breaks the floor: same
    ctx, _ = world_of(shipped=lex, floor={("twin",): False})
    assert lw.admitted(ctx, wired, pick, named_twin) is wired
    # nothing measured what keeping the name costs: it is owed
    ctx, _ = world_of(shipped=lex)
    assert lw.admitted(ctx, wired, pick, lambda alt: None) is None
    assert lw.admitted(ctx, wired, pick) is None


def test_a_wire_that_does_not_ship_buys_no_name(monkeypatch):
    """lt3045's shape: in the candidate frame the closure only takes PG off
    labels; the sheet it ships has ILIM on labels, which the pick's sheet wires.
    Not a proper subset where the user sees it: refused, names or no names."""
    pick = _tagged("pick", ["PG", "PG", "VIN", "VIN"], ["PG"])
    wired = _tagged("wired", ["VIN", "VIN"])
    ships = {("wired",): _tagged("wired", ["VIN", "VIN", "ILIM", "ILIM"], ["ILIM"])}
    lex = {("pick",): (0, 1, 0, 0), ("wired",): (0, 1, 0, 0)}
    ctx, asked, world = _names_world(monkeypatch, {"wired": {"PG"}}, shipped=lex, ships=ships)
    _known(world, pick)
    assert lw.closure_keeps_wires(ctx, wired, pick) and not lw.names_owed(ctx, wired, pick)
    assert not lw.ships_fewer_labels(ctx, wired, pick)
    assert lw.admitted(ctx, wired, pick) is None and not asked
    # a sheet that cannot be built is not measured: declined
    ctx, _, world = _names_world(monkeypatch, {"wired": {"PG"}}, shipped=lex)
    _known(world, pick)
    assert lw.admitted(ctx, wired, pick) is None


def test_a_wire_is_not_bought_with_a_port_name(monkeypatch):
    """tps546c25's shape: the closure that wires BOOT is the pick without
    ``port_labels``. GOSNS and PMB_ADDR were never on a last-resort label, so
    they are owed: the rescue's own guard refuses the closure on the names and
    the floor is not even asked. In the wires-win pass the twin of that closure
    IS the pick, which does not wire BOOT, so the names no longer refuse it —
    and the legibility floor (HARD 0 -> 1 on the real sheet) does."""
    pick = _tagged("pick", ["BOOT", "BOOT", "GOSNS", "PMB_ADDR"], ["BOOT"])
    bare = _tagged("bare", [])
    kept = _tagged("kept", ["GOSNS", "PMB_ADDR"])
    lex = {("pick",): (0, 0, 0, 0), ("bare",): (0, 0, 0, 0), ("kept",): (0, 0, 0, 0)}
    dropped = {"bare": {"GOSNS", "PMB_ADDR"}}
    ctx, asked, world = _names_world(monkeypatch, dropped, shipped=lex,
                                     floor={("bare",): False})
    _known(world, pick, bare, kept)
    assert lw.names_owed(ctx, bare, pick) == {"GOSNS", "PMB_ADDR"}
    assert not lw.keeps_names_and_floor(ctx, bare, pick) and not asked
    assert lw.keeps_names_and_floor(ctx, kept, pick) and asked == [("kept",)]
    asked.clear()
    assert lw.admitted(ctx, bare, pick, lambda alt: pick) is None      # the floor refuses
    assert asked == [("bare",)]
    # were the floor held, the wire would win: BOOT is drawn and the names go
    ctx, _, world = _names_world(monkeypatch, dropped, shipped=lex)
    _known(world, pick, bare)
    assert lw.admitted(ctx, bare, pick, lambda alt: pick) is bare


def test_the_wires_win_pass_weighs_the_rescues_candidates_again(monkeypatch):
    """The rescue hands over what it weighed; the pass runs on a pick that still
    has a last-resort label, builds one named twin per closure, and takes the
    closure, the twin, or nothing."""
    from silkroute.schematic.authoring.sch_gd import registry_frames
    pick = _tagged("pick", ["A", "A", "B", "B"], ["A", "B"])
    wired = _tagged("wired", ["A", "A"], ["A"])
    twin = ({"wired": True, "port_labels": True},
            *_tagged("twin", ["A", "A", "SS"], ["A"])[1:])
    lex = {("pick",): (0, 1, 0, 0), ("wired",): (0, 1, 0, 0),
           ("port_labels", "wired"): (0, 1, 0, 0)}
    dropped = {"wired": {"SS"}}
    monkeypatch.setattr(registry_frames, "_family", lambda ctx, b: (0, 0, 0))
    asked = []

    def build(combo):
        asked.append(tuple(sorted(combo)))
        if combo == twin[0]:
            return twin
        t = _tagged("+".join(sorted(combo)), ["A", "A", "B", "B"], ["A", "B"])
        return (dict(combo), *t[1:])

    def fold(seed, seen):
        return wired if seed[0] == {"pick": True, "pin_anchor": True} else seed

    def world_of():
        ctx, _, world = _names_world(monkeypatch, dropped, shipped=lex)
        _known(world, pick, wired, twin)
        return ctx

    # the rescue itself is as strict as before: the closure drops SS, the pick stays
    ctx, weighed, built = world_of(), [], []
    out = lw.rescue(ctx, pick, runs=[], cheap_best=pick, pool=[], built=built,
                    build=build, fold=fold, stop=lambda: False, weighed=weighed)
    assert out is pick and built == [] and wired in weighed
    assert ("port_labels", "wired") not in asked
    # the pass takes the twin when it has the wire and the name ...
    out = lw.wires_win(ctx, pick, pool=weighed, built=built, build=build, stop=lambda: False)
    assert out is twin and built == [twin] and asked.count(("port_labels", "wired")) == 1
    # ... the closure when the twin ships worse ...
    lex[("port_labels", "wired")] = (0, 2, 0, 0)
    ctx, built = world_of(), []
    out = lw.wires_win(ctx, pick, pool=weighed, built=built, build=build, stop=lambda: False)
    assert out is wired and built == [wired]
    # ... and nothing when it is switched off, unarmed or out of budget
    monkeypatch.setattr(lw, "NAMES_YIELD_TO_WIRES", False)
    assert lw.wires_win(ctx, pick, pool=weighed, built=[], build=build,
                        stop=lambda: False) is pick
    monkeypatch.setattr(lw, "NAMES_YIELD_TO_WIRES", True)
    unarmed = _tagged("pick", ["A", "A", "B", "B"])
    assert lw.wires_win(ctx, unarmed, pool=weighed, built=[], build=build,
                        stop=lambda: False) is unarmed
    assert lw.wires_win(ctx, pick, pool=weighed, built=[], build=build,
                        stop=lambda: True) is pick


def test_the_wires_win_pass_runs_after_the_lane_search():
    """lt3045, measured with the honest crossing count on: given up inside the
    wire-first rescue, PG's name buys ``{lane_arbiter}`` ahead of the side comb
    and the sheet ends with ILIM and SET on labels; the comb wires all three
    and keeps the names. So the selector calls the pass after ``open_lanes``."""
    import inspect

    from silkroute.schematic.authoring.sch_gd import registry_select
    src = inspect.getsource(registry_select)
    order = [src.index(call) for call in ("_wire_first.rescue(", "_open_lanes.rescue(",
                                          "_wire_first.wires_win(")]
    assert order == sorted(order) and lw.NAMES_YIELD_TO_WIRES


# --- SR-3493: the family rescue is held to the wire-first order ------------------

@pytest.fixture()
def honest_count(monkeypatch):
    """The guard is armed by the honest crossing count (``family_guard_armed``)."""
    from silkroute.schematic.authoring.sch_gd.layer1_geometry import same_ink
    monkeypatch.setattr(same_ink, "COUNT_ON_DRAWN_LINE", True)
    return same_ink


def test_the_family_rescue_takes_no_closure_that_leaves_more_nets_on_labels(
        monkeypatch, honest_count):
    """tps61088 with the honest count on: the pick wires COMP and ILIM and has
    BOOT by name; the closure with the cleaner family has COMP and ILIM by name
    and BOOT wired — two wires given up for one. tps7h4012 is the other way
    round (VIN to labels, COMP and RT to wires) and is still taken."""
    pick = _build(labels=["BOOT", "BOOT", "FB", "FB", "COMP"])       # COMP: a port name
    trade = _build(labels=["COMP", "COMP", "ILIM", "ILIM", "FB", "FB"])
    fewer = _build(labels=["FB", "FB", "BOOT"])
    swap = _build(labels=["FB", "FB", "ILIM", "ILIM"])
    assert not lw.family_keeps_wires(trade, pick)
    assert lw.family_keeps_wires(fewer, pick)        # only takes nets off labels
    assert lw.family_keeps_wires(pick, pick)         # the same nets by name
    assert lw.family_keeps_wires(swap, pick)         # one for one: no net loss
    assert lw.family_keeps_wires(pick, trade)        # one on, two off
    monkeypatch.setattr(lw, "FAMILY_RESCUE_KEEPS_WIRES", False)
    assert lw.family_keeps_wires(trade, pick)        # the switch: as before SR-3493


def test_the_family_guard_is_armed_by_the_honest_count_only(monkeypatch, honest_count):
    """With the count off the wire-first rescue takes the wires back and the
    guard only gets in its way: measured always-on, tps61088 moves to a sheet
    the blind judge ranks below main's and timer_555_pwm ships HARD 0 -> 3."""
    pick = _build(labels=["BOOT", "BOOT"])
    trade = _build(labels=["COMP", "COMP", "ILIM", "ILIM"])
    assert lw.family_guard_armed() and not lw.family_keeps_wires(trade, pick)
    monkeypatch.setattr(honest_count, "COUNT_ON_DRAWN_LINE", False)
    assert not lw.family_guard_armed() and lw.family_keeps_wires(trade, pick)
    assert lw.FAMILY_RESCUE_KEEPS_WIRES              # ships on, waiting for the count


def test_the_cleanest_fold_candidate_is_the_cleanest_that_keeps_the_wires(
        monkeypatch, honest_count):
    from silkroute.schematic.authoring.sch_gd import registry_frames, registry_select
    fam = {"pick": (0, 0, 4), "trade": (0, 0, 1), "wired": (0, 0, 3)}
    monkeypatch.setattr(registry_select, "_family", lambda ctx, t: fam[t[1].tag])
    monkeypatch.setattr(registry_frames, "_netlist_preserved_or_unknown", lambda res, spec: True)
    monkeypatch.setattr(registry_select, "_legibility_not_worse", lambda spec, a, c: True)
    pick = _tagged("pick", ["BOOT", "BOOT"], last_resort=["BOOT"])
    trade = _tagged("trade", ["COMP", "COMP", "ILIM", "ILIM"])
    wired = _tagged("wired", ["BOOT", "BOOT"])
    pool = [trade, wired]
    assert registry_select._cleanest_fold_candidate(None, {}, pick, pool) is wired
    assert registry_select._cleanest_fold_candidate(None, {}, pick, [trade]) is None
    monkeypatch.setattr(honest_count, "COUNT_ON_DRAWN_LINE", False)
    assert registry_select._cleanest_fold_candidate(None, {}, pick, pool) is trade   # main's


def test_the_family_rescue_asks_the_wire_guard_before_every_take():
    """Both ways the family rescue replaces the pick — a seed's end closure and
    a candidate a lever declined — go through the guard."""
    import inspect

    from silkroute.schematic.authoring.sch_gd import registry_select
    seeds = inspect.getsource(registry_select.select_lever_combo_registry)
    loop = seeds[seeds.index("for seed in seeds:"):seeds.index("RESCUE_WEIGHS_FOLD_CANDIDATES")]
    assert loop.index("family_keeps_wires(alt, chosen)") < loop.index("chosen = alt")
    assert "family_keeps_wires(t, chosen)" in inspect.getsource(
        registry_select._cleanest_fold_candidate)


def test_tps61088_the_guard_refuses_the_closure_that_labels_comp_and_ilim(honest_count):
    """The measured carrier, on the two candidates themselves. The fold's pick
    wires COMP, FSW and ILIM; the closure ``lane_arbiter`` was declined on
    reads a cleaner family with all three by name and only BOOT taken off."""
    from silkroute.schematic.authoring.sch_gd import registry_select
    from silkroute.schematic.authoring.sch_gd.registry_frames import _family
    ctx, pick = _candidate("tps61088", ["decap_anchor", "port_labels"])
    _, closure = _candidate("tps61088", ["decap_anchor", "lane_arbiter", "port_labels"])
    onto_labels = lw.label_joined_nets(closure) - lw.label_joined_nets(pick)
    assert {"COMP", "ILIM"} <= onto_labels, onto_labels
    assert lw.label_joined_nets(pick) - lw.label_joined_nets(closure) == {"BOOT"}
    af, cf = _family(ctx, closure), _family(ctx, pick)
    assert af < cf and af[0] <= cf[0] and af[1] <= cf[1]     # what the rescue took it for
    assert not lw.family_keeps_wires(closure, pick)
    assert registry_select._cleanest_fold_candidate(ctx, ctx.spec, pick, [closure]) is None
