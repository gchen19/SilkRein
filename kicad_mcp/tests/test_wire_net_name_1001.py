"""SR-1001 — a WIRE-rendered net keeps the caller's name.

``classify_net`` draws a wire wherever a wire is the legible choice, and a wire
carries no name, so KiCad derives the node from topology: a net the caller
declared as ``VOUT`` exports as ``Net-_C1-Pad1_``. Every consumer that addresses
nodes by spec name then misses — ``spice_simulate`` loudest (SR-1001), but the
loss is general. Measured corpus-wide 2026-09-05: **156 of 654 declared names
(23.9 %) never reach the shipped sheet.**

These gate the fix, not the flip: the lever is opt-in, so the corpus floors are
untouched. What is asserted here is (a) OFF is byte-identical, (b) ON recovers
the name in the EXPORTED NETLIST — the thing the user actually consumes — and
(c) the placement refuses rather than overlapping.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import ClassVar

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_net_name import (
    _anchors,
    _as_boxes,
    name_wired_nets,
)

RC_LOWPASS = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "C1", "value": "100n", "footprint": "0603", "at_mm": [110, 50],
         "symbol": "Device:C"},
    ],
    "nets": [
        {"name": "VIN",  "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R1", "2"], ["C1", "1"]]},
        {"name": "GND",  "nodes": [["C1", "2"]]},
    ],
}

_LABEL_RE = re.compile(r'\((?:hierarchical_label|global_label|label)\s+"([^"]+)"')


def _kicad_cli() -> str | None:
    from kicad_mcp.cli import KiCadCli
    try:
        return KiCadCli().binary
    except Exception:
        return None


def _sch(res: dict, out_dir: Path) -> Path:
    """`build_project` reports `files`, not a `sch_path` key."""
    for f in res.get("files", ()):
        if str(f).endswith(".kicad_sch"):
            return Path(f)
    return next(Path(out_dir).glob("*.kicad_sch"))


def _labels(sch: Path) -> set[str]:
    return set(_LABEL_RE.findall(sch.read_text()))


def _spice_nodes(sch: Path, out_dir: Path) -> set[str]:
    """Node names ngspice will see — the surface SR-1001 is actually about."""
    from kicad_mcp.simulation import _spice_netlist_from_sch
    txt = _spice_netlist_from_sch(sch, out_dir).read_text()
    nodes: set[str] = set()
    for raw in txt.splitlines():
        line = raw.strip()
        if line[:1] in ("R", "C", "L", "V", "I") and len(line.split()) >= 3:
            nodes.update(line.split()[1:3])
    return nodes


# --- the placement rules, unit-level ---------------------------------------


def test_as_boxes_accepts_both_keepout_shapes():
    """`pin_text_zones_by_pad` hands back one box per pad, `annotation_zones_by_ref`
    a tuple of the Reference and Value boxes. Both must normalise, or the
    keepout silently compares a float against a tuple (it did, first cut)."""
    one = (0.0, 1.0, 2.0, 3.0)
    assert _as_boxes(one) == [one]
    assert _as_boxes((one, one)) == [one, one]
    assert _as_boxes([one]) == [one]
    assert _as_boxes(()) == []
    assert _as_boxes(None) == []


def test_anchors_refuse_a_segment_too_short_to_hold_a_label():
    """A label placed within one grid step of a segment end sits on the
    junction/pin it terminates at."""
    assert _anchors(((0.0, 0.0), (1.0, 0.0))) == []          # 1 mm < 2 × 1.27
    mid = _anchors(((0.0, 0.0), (20.0, 0.0)))
    assert mid and mid[0] == (10.0, 0.0)                     # midpoint first
    for x, _y in mid:
        assert 1.27 <= x <= 20.0 - 1.27


def test_name_wired_nets_is_a_no_op_without_wires():
    """No wire ⇒ nothing to hang a name on ⇒ zero placed, geometry untouched."""
    from kicad_mcp.authoring.sch_gd.ir import Geometry

    class _Net:
        name = "VOUT"

    class _Circuit:
        nets: ClassVar[list] = [_Net()]

    g = Geometry()
    assert name_wired_nets(g, _Circuit(), ref_bboxes={}) == 0
    assert g.labels == []


# --- the contract, end to end ----------------------------------------------


# SR-1797: a single-sheet build now gives every board-level net one global label, which names
# VOUT whether or not this lever is on. These tests are about the LEVER, so switch that off.
_LEVER_ONLY = {"single_sheet_global_labels": False}


def test_off_is_byte_identical(tmp_path: Path):
    """Default OFF must not move a single byte — the `port_labels` contract."""
    a = build_project(dict(RC_LOWPASS), tmp_path / "a", project_name="lpf",
                      engine="sch_gd")
    b = build_project(dict(RC_LOWPASS), tmp_path / "b", project_name="lpf",
                      engine="sch_gd", sch_gd_levers={})
    assert (_sch(a, tmp_path / "a").read_text()
            == _sch(b, tmp_path / "b").read_text())


def test_on_recovers_the_lost_name_in_the_schematic(tmp_path: Path):
    """VOUT is a 2-pin net, so it renders as a wire and its name is dropped."""
    off = build_project(dict(RC_LOWPASS), tmp_path / "off", project_name="lpf",
                        engine="sch_gd", **_LEVER_ONLY)
    on = build_project(dict(RC_LOWPASS), tmp_path / "on", project_name="lpf",
                       engine="sch_gd", **_LEVER_ONLY,
                       sch_gd_levers={"wire_net_names": True})
    off_sch, on_sch = _sch(off, tmp_path / "off"), _sch(on, tmp_path / "on")
    off_labels = _labels(off_sch)
    on_labels = _labels(on_sch)
    assert "VOUT" not in off_labels, off_labels
    assert "VOUT" in on_labels, on_labels
    # Exactly ONE label, not a conversion of the net to per-pin labels.
    assert len(_LABEL_RE.findall(on_sch.read_text())) == \
        len(_LABEL_RE.findall(off_sch.read_text())) + 1


@pytest.mark.skipif(_kicad_cli() is None, reason="kicad-cli not on PATH")
def test_on_recovers_the_node_name_in_the_exported_netlist(tmp_path: Path):
    """The assertion that matters. A label in the .kicad_sch is not the claim —
    the claim is that ngspice can address the node as VOUT, which is what
    SR-1001's `AssertionError: VOUT not in op data` was about.

    Measured 2026-09-05 on this spec:
        legacy                   /VIN  /VOUT  GND
        sch_gd (today)           /VIN  Net-_C1-Pad1_  GND
        sch_gd + wire_net_names  /VIN  /VOUT  GND
    """
    off = build_project(dict(RC_LOWPASS), tmp_path / "off", project_name="lpf",
                        engine="sch_gd", **_LEVER_ONLY)
    on = build_project(dict(RC_LOWPASS), tmp_path / "on", project_name="lpf",
                       engine="sch_gd", **_LEVER_ONLY,
                       sch_gd_levers={"wire_net_names": True})
    off_nodes = _spice_nodes(_sch(off, tmp_path / "off"), tmp_path / "noff")
    on_nodes = _spice_nodes(_sch(on, tmp_path / "on"), tmp_path / "non")

    def _bare(ns):
        return {n.lstrip("/").upper() for n in ns}

    assert "VOUT" not in _bare(off_nodes), off_nodes
    assert "VOUT" in _bare(on_nodes), on_nodes
    # The wire is what carries the connection; naming it must not change the
    # topology, only the node's NAME.
    assert len(off_nodes) == len(on_nodes), (off_nodes, on_nodes)


def test_the_flag_does_not_bypass_lever_selection():
    """`wire_net_names` is CONTEXT, not a lever.

    `run_on_spec` treats any non-CONTEXT kwarg as "the caller pinned the levers"
    and skips the combo sweep. If this flag counted as an override, asking for
    your own net names would silently drop a small design onto the single
    unselected pass — a worse layout for having asked. That is the failure SR-720
    called out for `pinned_refs` and SR-708 for `lever_budget_seconds`, so it gets
    the same guard rather than a comment.
    """
    from kicad_mcp.authoring.sch_gd.glue import CONTEXT_KWARGS
    assert "wire_net_names" in CONTEXT_KWARGS


def test_the_selector_forwards_the_flag_to_every_build():
    """`_auto_select_levers` forwards CONTEXT explicitly, kwarg by kwarg — it does
    not splat. A flag added to CONTEXT_KWARGS but not forwarded there reaches the
    big-design path and silently vanishes on the small-design path, which is the
    one that takes the selector. Assert the parameter exists rather than trusting
    the call site to have been updated."""
    import inspect

    from kicad_mcp.authoring.sch_gd.selection import _auto_select_levers
    params = inspect.signature(_auto_select_levers).parameters
    assert "wire_net_names" in params
    assert params["wire_net_names"].default is False


# --- SR-1419: the cluster-growth refusal -------------------------------------


def test_cluster_refusal_rejects_an_anchor_that_grows_into_a_neighbour():
    """A label's own bbox can miss every object and still cost a HARD.

    `_expanded_subsystem_boxes` unions each label glyph into its nearest part's
    subsystem box, so the thing that overlaps is the GROWN CLUSTER, not the
    label. That is why no per-object keepout could catch it (SR-1419), and why the
    check compares the union against the other clusters.
    """
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_net_name import (
        _would_collide_clusters,
    )
    clusters = {"a": (0.0, 0.0, 10.0, 10.0), "b": (20.0, 0.0, 30.0, 10.0)}
    near = lambda _pt: "a"  # noqa: E731 — one-line stub

    # Inside its own cluster: no growth, no collision.
    assert not _would_collide_clusters(clusters, near, (5.0, 5.0),
                                       (4.0, 4.0, 6.0, 6.0))
    # Reaches toward 'b' but stops 6 mm short of its content box — more than
    # the 2 × 2.54 mm margin the two DRAWN rectangles carry between them, so
    # the union still clears on the sheet.
    assert not _would_collide_clusters(clusters, near, (12.0, 5.0),
                                       (11.0, 4.0, 14.0, 6.0))
    # SR-1474: stops 4 mm short of 'b''s CONTENT box — the content boxes never
    # touch, but `emit_subsystem_box` pads each by 2.54 mm, so the rectangles
    # `_detect_cluster_bbox_overlap` reads overlap by 1.08 mm. The first cut
    # compared content boxes and called this clear; on signal_bus_crossing that
    # shipped a 4.25 mm cluster overlap off a label 0.12 mm "clear".
    assert _would_collide_clusters(clusters, near, (12.0, 5.0),
                                   (11.0, 4.0, 16.0, 6.0))
    # Crosses into 'b': the LABEL does not overlap cluster 'b'’s parts, but the
    # union of 'a' with it does overlap 'b'’s box. This is the SR-1419 case.
    assert _would_collide_clusters(clusters, near, (22.0, 5.0),
                                   (21.0, 4.0, 23.0, 6.0))


def test_drawn_rect_is_the_rectangle_the_serializer_emits():
    """The refusal's padding must be `emit_subsystem_box`'s, byte for byte —
    a margin constant restated here would drift the next time the emitter's
    moved. Read it back out of the emitted ``(rectangle …)``."""
    import re

    from kicad_mcp.authoring.sch.emit import emit_subsystem_box
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_net_name import (
        _drawn_rect,
    )
    box = (100.0, 50.0, 130.0, 80.0)
    rect, _title = emit_subsystem_box("mcu", box, seed="mcu")
    sx, sy = map(float, re.search(r"\(start ([\d.\-]+) ([\d.\-]+)\)", rect).groups())
    ex, ey = map(float, re.search(r"\(end ([\d.\-]+) ([\d.\-]+)\)", rect).groups())
    drawn = (min(sx, ex), min(sy, ey), max(sx, ex), max(sy, ey))
    assert drawn == pytest.approx(_drawn_rect(box), abs=1e-4)
    # And it is genuinely bigger than the content box — the whole point.
    assert _drawn_rect(box)[0] < box[0] and _drawn_rect(box)[1] < box[1]


# --- SR-1474: the refusal is judged on the boxes the serializer DRAWS ---------


def _ship(res, spec, **kw):
    """Serialize under the ship frame; return (BoundaryScore, sheet text)."""
    import tempfile

    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.verification.golden import SERIALIZE_KW
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "s.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out,
                          **{**SERIALIZE_KW, **kw},
                          driven_power_nets=getattr(res, "driven_power_nets",
                                                    frozenset()))
        return (score_schematic(out, spec=parse_spec(spec, strict=False)),
                out.read_text())


@pytest.fixture(scope="module")
def signal_bus_arms():
    """signal_bus_crossing at its RECORDED combo, names OFF and ON — the
    issue's own reproduction. Built once for the tests below (~3 s each)."""
    import copy
    import json

    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification import golden
    fx = "signal_bus_crossing"
    spec = golden.load_spec(fx)
    combo = json.loads(golden._combo_path(fx).read_text())["combo"]
    # The recorded combo carries connection_aware_orient; that lever's gate
    # used to drop the flag on the floor (SR-1474), so this fixture doubles as
    # the forwarding check.
    assert combo.get("connection_aware_orient") is True, combo
    off = _run_once(spec, **combo, wire_net_names=False)
    on = _run_once(spec, **combo, wire_net_names=True)
    return spec, combo, copy.deepcopy(off), copy.deepcopy(on)


def test_1474_names_on_ships_no_cluster_overlap(signal_bus_arms):
    """The issue's headline: OFF (0,0,0,·) → ON (0,1,0,·) `cluster_bbox_overlap`
    from ONE accepted label. With the refusal judged on the drawn rectangles,
    at the frame the serializer draws them, ON keeps lethal/HARD at OFF's
    (0, 0) and still names the nets."""
    spec, _combo, off, on = signal_bus_arms
    sc_off, _ = _ship(off, spec)
    sc_on, txt_on = _ship(on, spec)
    assert sc_off.lex_tuple()[:2] == (0, 0), sc_off.lex_tuple()
    assert sc_on.lex_tuple()[:2] == (0, 0), (sc_on.lex_tuple(),
                                             [v.kind.value for v in sc_on.hard])
    assert not [v for v in sc_on.hard if v.kind.value == "cluster_bbox_overlap"]
    # Fixing the refusal by refusing everything would also "pass" — it must
    # still recover names. Measured 2026-09-06: 8 of 8 wire-rendered nets.
    placed = on.wire_net_name_report.get("placed", [])
    assert placed, "the pass never ran — is the flag reaching it?"
    assert {p["net"] for p in placed} <= set(_LABEL_RE.findall(txt_on))


def test_1474_the_orient_gate_forwards_the_flag(signal_bus_arms):
    """At a combo carrying `connection_aware_orient`, `_run_once` dispatches
    to a gate with a hand-maintained kwarg list — and that list omitted
    `wire_net_names`, so ON built the OFF sheet and the SR-1001 pass never ran.
    The report is filled by the pass itself, so an empty one means the flag
    was dropped somewhere on the way."""
    _spec, _combo, off, on = signal_bus_arms
    assert on.wire_net_name_report.get("cluster_boxes_hook"), \
        "wire_net_names=True never reached name_wired_nets"
    assert off.wire_net_name_report == {}


def test_1474_the_refusal_sees_the_rectangles_the_serializer_draws(
        signal_bus_arms):
    """The mechanism, not just the symptom. The boxes the pass judged
    against, padded the way `emit_subsystem_box` pads them, must be the
    ``(rectangle …)`` set the serialized sheet carries — to the emitter's
    4-decimal rounding. Before SR-1474 they differed by up to 3.82 mm per edge
    (measured over the 7 multi-subsystem corpus fixtures) because the pass ran
    before glyph re-face / de-rake / L3-L4 conversion moved things."""
    from kicad_mcp.authoring.sch.obstacle_pool import Kind
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_net_name import (
        _drawn_rect,
    )
    spec, _combo, _off, on = signal_bus_arms
    believed = on.wire_net_name_report["cluster_boxes_after"]
    assert len(believed) >= 2, believed
    # Un-centred so the frame is the pipeline's own (centering is a rigid,
    # grid-snapped translate — the only thing it could add is a constant).
    _sc, txt = _ship(on, spec, center_on_page=False)
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "s.kicad_sch"
        p.write_text(txt)
        drawn = sorted(tuple(round(v, 3) for v in ob.bbox)
                       for ob in build_pool_from_sch(p).iter_kind(
                           Kind.SUBSYSTEM_REGION))
    expected = sorted(tuple(round(v, 3) for v in _drawn_rect(b))
                      for b in believed.values())
    assert drawn == expected, (drawn, expected)


def test_cluster_refusal_is_skipped_below_two_clusters():
    """`_detect_cluster_bbox_overlap` returns early with <2 regions, so refusing
    there would drop names to protect against a violation that cannot fire."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_net_name import (
        _would_collide_clusters,
    )
    near = lambda _pt: "a"  # noqa: E731
    assert not _would_collide_clusters(None, near, (22.0, 5.0),
                                       (21.0, 4.0, 23.0, 6.0))
    assert not _would_collide_clusters({"a": (0.0, 0.0, 10.0, 10.0)}, near,
                                       (22.0, 5.0), (21.0, 4.0, 23.0, 6.0))


def test_accepted_label_grows_the_running_cluster_box():
    """Successive names on one sheet must accumulate: the second net is judged
    against the box the first one left behind, or the pass under-refuses."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_net_name import (
        _grow_cluster,
    )
    clusters = {"a": (0.0, 0.0, 10.0, 10.0), "b": (20.0, 0.0, 30.0, 10.0)}
    near = lambda _pt: "a"  # noqa: E731
    _grow_cluster(clusters, near, (12.0, 5.0), (11.0, 4.0, 15.0, 6.0))
    assert clusters["a"] == (0.0, 0.0, 15.0, 10.0)
    assert clusters["b"] == (20.0, 0.0, 30.0, 10.0)


# --- #1166: no name lies along its own wire ----------------------------------


def _named(wires, *, flag=False):
    """The label ``name_wired_nets`` puts on the net SIG drawn as ``wires``."""
    from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
    g = Geometry(wires=[WireSeg(a, b, net) for a, b, net in wires])
    if flag:
        g.hex_label_nets = frozenset({"SIG"})
    circuit = type("C", (), {"nets": [type("N", (), {"name": "SIG"})()]})()
    name_wired_nets(g, circuit, ref_bboxes={})
    return [(lab.at, lab.rotation, lab.raised, lab.justify) for lab in g.labels]


_LEVEL = ((0.0, 50.8), (40.64, 50.8), "SIG")
_UPRIGHT = ((20.32, 0.0), (20.32, 40.64), "SIG")


def test_1166_a_name_on_a_level_wire_is_raised_above_it():
    assert _named([_LEVEL]) == [((20.32, 50.8), 0.0, True, "left")]


def test_1166_a_name_on_an_upright_wire_reads_level_from_it():
    assert _named([_UPRIGHT]) == [((20.32, 20.32), 0.0, False, "left")]


def test_1166_the_upright_wire_is_taken_before_a_longer_level_one():
    level = ((20.32, 40.64), (76.2, 40.64), "SIG")
    assert _named([level, _UPRIGHT]) == [((20.32, 20.32), 0.0, False, "left")]


def test_1166_a_flag_on_a_level_wire_stands_upright():
    """KiCad lifts a flag's text and leaves its outline on the wire, so it is not raised."""
    assert _named([_LEVEL], flag=True) == [((20.32, 50.8), 90.0, False, "left")]


def test_1166_a_place_with_no_wire_across_the_text_comes_first():
    """Another net's wire runs where the name would read from the middle of the wire."""
    beside = ((22.86, 0.0), (22.86, 40.64), "OTHER")
    assert _named([_UPRIGHT, beside]) == [((20.32, 20.32), 0.0, False, "right")]


_TWO_RESISTORS = {
    "parts": [
        {"ref": "J1", "value": "IN", "symbol": "Connector_Generic:Conn_01x02", "footprint": "0603"},
        {"ref": "R1", "value": "10k", "symbol": "Device:R", "footprint": "0603"},
        {"ref": "R2", "value": "10k", "symbol": "Device:R", "footprint": "0603"},
        {"ref": "C1", "value": "100nF", "symbol": "Device:C", "footprint": "0603"},
        {"ref": "J2", "value": "OUT", "symbol": "Connector_Generic:Conn_01x02",
         "footprint": "0603"}],
    "nets": [{"name": "SIG_IN", "nodes": [["J1", "1"], ["R1", "1"]]},
             {"name": "SIG_MID", "nodes": [["R1", "2"], ["R2", "1"], ["C1", "1"]]},
             {"name": "SIG_OUT", "nodes": [["R2", "2"], ["J2", "1"]]},
             {"name": "GND", "nodes": [["J1", "2"], ["C1", "2"], ["J2", "2"]]}]}


@pytest.mark.parametrize("flags", [True, False])
def test_1166_no_name_of_a_build_is_struck_by_its_own_wire(tmp_path: Path, flags: bool):
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    more = {} if flags else _LEVER_ONLY
    res = build_project(_TWO_RESISTORS, tmp_path, project_name="two", engine="sch_gd",
                        place_board=False, sch_gd_levers={"wire_net_names": True}, **more)
    sch = _sch(res, tmp_path)
    assert {"SIG_IN", "SIG_MID", "SIG_OUT"} <= _labels(sch)
    score = score_schematic(sch, detect_label_struck_by_own_wire=True)
    assert not [v.description for v in score.hard if v.kind.value == "label_struck_by_own_wire"]


# A default build turns one label per net into a flag after the solve (SR-1797), and the
# flag of a raised name lay on the wire again (Net-(D1-A) of b1_buck).


def _raised_name(at: tuple, name: str = "SIG") -> str:
    """A sheet with a level wire from x = 20.32 to 60.96 and ``name`` raised at ``at``."""
    from kicad_mcp.authoring.sch.emit import emit_label, emit_wire_segment
    uid = "00000000-0000-4000-8000-{:012d}".format
    label = emit_label(name, at, uid(2), justify="left", rotation_deg=0)
    assert "(justify left))" in label
    return "".join(["(kicad_sch\n", emit_wire_segment((20.32, 50.8), (60.96, 50.8), uid(1)), "\n",
                    label.replace("(justify left))", "(justify left bottom))"), "\n)\n"])


def _flag_poses(texts) -> list[tuple]:
    pose = re.compile(r"\(global_label .*?\(at ([-\d.]+) [-\d.]+ (\d+)\).*?\(justify (\w+)\)",
                      re.DOTALL)
    return [(float(m[1]), int(m[2]), m[3]) for m in map(pose.search, texts)]


def test_1166_the_flag_of_a_raised_name_stands_upright(tmp_path: Path, monkeypatch):
    from kicad_mcp.authoring.sch import one_global_label as ogl
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    monkeypatch.setattr(ogl, "_netlist", lambda _sch: None)
    sch = tmp_path / "s.kicad_sch"
    sch.write_text(_raised_name((35.56, 50.8)))
    got = ogl.promote_one_label_per_net(sch, {"SIG": "bidirectional"})
    assert got["promoted"] == ["SIG"] and got["costly"] == []
    assert _flag_poses([sch.read_text()]) == [(35.56, 90, "left")]
    score = score_schematic(sch, detect_label_struck_by_own_wire=True)
    assert not [v for v in score.hard if v.kind.value == "label_struck_by_own_wire"]


def test_1166_a_raised_label_on_the_end_of_a_wire_is_promoted_as_before():
    """A bus member's: no build without the lever changes."""
    from kicad_mcp.authoring.sch import one_global_label as ogl
    end = ogl._promotions(_raised_name((60.96, 50.8)), "SIG", "bidirectional")
    assert _flag_poses(end) == [(60.96, 0, "left")]


@pytest.mark.parametrize("raised", [True, False])
def test_1166_a_raised_name_with_no_room_for_its_flag_keeps_its_place(
        tmp_path: Path, monkeypatch, raised: bool):
    """The flag goes where it costs less, and an auto-named net gets one too: the name that
    stays is a plain label, and KiCad puts the sheet's path before it."""
    from kicad_mcp.authoring.sch import one_global_label as ogl
    name = "Net-(D1-A)"
    text = _raised_name((35.56, 50.8), name)
    if not raised:
        text = text.replace("left bottom", "left")
    monkeypatch.setattr(ogl, "_new_flag_variants", lambda *_a: ["elsewhere"])
    monkeypatch.setattr(ogl, "_lex", lambda *_a: (0, 0, 1, 0))
    best, cur = ((0, 1, 0, 0), "on the wire"), (0, 0, 0, 0)
    report = {"kept_labels": [], "unflagged_auto_named": []}
    got = ogl._new_flag_if_cheaper(best, text, name, "bidirectional", None, None, None, (0, 0),
                                   tmp_path / "x", (), cur, report)
    assert got == ((((0, 0, 1, 0), "elsewhere"), True) if raised else (best, False))
    if raised:
        assert not ogl._stands_alone(name, got[1], got[0], cur, True, report)
