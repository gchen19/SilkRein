"""SR-1556 — the ``draw`` ``place`` entry's two seams below the corpus:
``solve_layout(rigid=...)`` (a placed part is a rigid obstacle the solve fills
around) and ``user_place.parse_places`` (validation + leader-first order).
The end-to-end shapes live in ``tests/datasets/draw_corpus/place_*``."""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import PlaceNode, solve_layout


def _nodes():
    return {"A": PlaceNode(pos=(0.0, 0.0), half=(5.0, 5.0)),
            "B": PlaceNode(pos=(3.0, 1.0), half=(5.0, 5.0)),
            "C": PlaceNode(pos=(20.0, 2.0), half=(3.0, 3.0))}


def test_rigid_absent_is_byte_identical():
    edges = [("A", "B", 1.0), ("B", "C", 1.0)]
    assert solve_layout(_nodes(), edges, []) == solve_layout(_nodes(), edges, [], rigid=None) \
        == solve_layout(_nodes(), edges, [], rigid=[])


def test_rigid_body_does_not_drift():
    """The measured failure: with the follower PINNED, its spring reactions and
    the pushes it took were discarded, momentum was not conserved and the whole
    sonde_u sheet crept ~850 mm over the solve. A rigid body moved by the
    forces on all of it stays put about as well as the free solve does."""
    import random

    rng = random.Random(1556)
    refs = [f"N{i}" for i in range(12)]

    def nodes():
        return {r: PlaceNode(pos=(rng.uniform(0, 80), rng.uniform(0, 80)), half=(6.0, 4.0))
                for r in refs}

    seeds = nodes()
    edges = [(refs[i], refs[j], 1.0) for i in range(12) for j in range(i + 1, 12)
             if (i * 7 + j) % 4 == 0]
    rigid = [("N1", "N0", (25.4, 0.0)), ("N2", "N1", (0.0, 20.32))]
    fresh = {r: PlaceNode(pos=n.pos, half=n.half) for r, n in seeds.items()}
    out = solve_layout(fresh, edges, [], rigid=rigid)
    cx = sum(p[0] for p in out.values()) / len(out)
    cy = sum(p[1] for p in out.values()) / len(out)
    assert abs(cx - 40.0) < 40.0 and abs(cy - 40.0) < 40.0, (cx, cy)
    assert abs(out["N1"][0] - out["N0"][0] - 25.4) < 1e-9
    assert abs(out["N2"][1] - out["N1"][1] - 20.32) < 1e-9


def test_follower_rides_its_leader_exactly():
    """The follower ends at leader + offset even though the pair's keepouts
    overlap (the pair is exempt), and a third body that sat on the follower's
    spot was pushed off it."""
    nodes = _nodes()
    nodes["C"].pos = (12.0, 0.0)             # right where B is about to go
    out = solve_layout(nodes, [("A", "C", 1.0)], [], rigid=[("B", "A", (7.62, 0.0))])
    assert abs(out["B"][0] - out["A"][0] - 7.62) < 1e-9
    assert abs(out["B"][1] - out["A"][1]) < 1e-9
    dx, dy = abs(out["C"][0] - out["B"][0]), abs(out["C"][1] - out["B"][1])
    assert dx >= 5.0 + 3.0 + 2.54 - 1e-6 or dy >= 5.0 + 3.0 + 2.54 - 1e-6


def test_sheet_edge_follower_is_outboard_of_everything():
    nodes = _nodes()
    out = solve_layout(nodes, [("A", "B", 1.0), ("B", "C", 1.0)], [],
                       rigid=[("B", None, ("left", 5.0))])
    left_of_rest = min(out[r][0] - nodes[r].half[0] for r in ("A", "C"))
    assert out["B"][0] + nodes["B"].half[0] <= left_of_rest - 5.0 + 1e-6


def _catalog_and_parts():
    import json
    from pathlib import Path

    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import _catalog_for

    spec = json.loads((Path(__file__).parent / "datasets" / "draw_corpus"
                       / "place_right_of" / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    return _catalog_for(circuit, spec["_lib_symbols"]), {p.ref: p for p in circuit.parts}


def test_parse_orders_leader_first_and_declines_loudly():
    from kicad_mcp.authoring.sch_gd.user_place import parse_places

    catalog, parts = _catalog_and_parts()
    draw = [
        {"place": "J1", "relative_to": "U2", "side": "right"},          # 0: rides on 2
        {"anchor": "U1.3", "chain": [{"gap_mm": 5.08}]},                 # 1: a chain — ignored
        {"place": "U2", "relative_to": "U1", "side": "below",            # 2: the leader
         "align": "pin:U2.1=U1.3"},                                      #    either order
        {"place": "U2", "relative_to": "sheet", "side": "left"},         # 3: second place of U2
        {"place": "U1", "relative_to": "sheet", "side": "up"},           # 4: bad side
        {"place": "U1", "relative_to": "sheet", "side": "left",
         "align": "pin:U1.1=J1.1"},                                      # 5: align vs sheet
        {"place": "U1", "relative_to": "U1", "side": "left"},            # 6: self
        {"place": "U1", "relative_to": "U2", "side": "left", "rotation": 45},   # 7
    ]
    intents, declines = parse_places(draw, parts, catalog)
    assert [(it.index, it.ref) for it in intents] == [(2, "U2"), (0, "J1")]
    assert intents[0].align == (("U1", "3"), ("U2", "1"))
    why = dict(declines)
    assert sorted(why) == [3, 4, 5, 6, 7]
    assert "already placed by draw[2]" in why[3]
    assert "'side' must be" in why[4]
    assert "not the sheet" in why[5]
    assert "itself" in why[6]
    assert "'rotation'" in why[7]


def test_offset_is_rotation_aware_and_on_grid():
    from kicad_mcp.authoring.sch_gd.user_place import ink_box, offset, parse_places

    catalog, parts = _catalog_and_parts()
    (it,), _ = parse_places([{"place": "U2", "relative_to": "U1", "side": "right",
                              "gap_mm": 10.0}], parts, catalog)
    dx, dy = offset(it, parts, catalog)
    for v in (dx, dy):
        assert abs(v / 1.27 - round(v / 1.27)) < 1e-9
    L, F = ink_box(parts["U1"], catalog), ink_box(parts["U2"], catalog)
    got_gap = (F[0] + dx) - L[2]
    assert 10.0 <= got_gap < 10.0 + 1.27


def test_sonde_u_places_j1_and_u2():
    """The issue's acceptance carrier: the held-out sonde_u sheet with
    ``draw_place_example.json`` (the nine SR-693 legs + ``place`` J1 and U2).
    Both placements pose, ship at 0 drift where the entry said, and the
    netlist stays exact. The lex is ``draw_ab``'s to judge (measured
    (9,39,12,36) -> (0,23,2,27) on 2026-09-09) — deliberately not pinned here,
    where an unrelated ruler improvement would read as a failure."""
    import json
    from pathlib import Path

    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.user_place import ink_box
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL

    d = Path(__file__).parent / "datasets" / "held_out" / "sonde_u"
    spec = json.loads((d / "spec.json").read_text())
    spec["draw"] = json.loads((d / "draw_place_example.json").read_text())
    diag = Diagnostics()
    res = _run_once(spec, diag=diag)
    last = {r.subject: r for r in diag.records if r.component == "user_pose"}
    placed = {r.features["place"]["ref"]: r for r in last.values()
              if r.decision == "posed" and "place" in (r.features or {})}
    assert sorted(placed) == ["J1", "U2"], [(r.decision, r.rationale) for r in last.values()]
    for ref, r in placed.items():
        (x, y), _rot = r.features["placed"][ref]
        assert tuple(res.parts[ref].at_mm) == (x, y), ref
    assert res.parts["U2"].mirror == "y" and res.parts["J1"].mirror == "y"
    # U2 left of U1 with the Net-(U1A-O) pins on one row; J1 above U2
    u1, u2, j1 = (ink_box(res.parts[r], res.catalog, res.parts[r].at_mm)
                  for r in ("U1", "U2", "J1"))
    assert u2[2] + 25.4 <= u1[0] + 1e-6 and u1[0] - u2[2] < 25.4 + 1.27
    a = pin_world_position(res.parts["U1"], "3", res.catalog)
    b = pin_world_position(res.parts["U2"], "2", res.catalog)
    assert abs(a[1] - b[1]) < 1e-6, (a, b)
    assert j1[3] + 12.7 <= u2[1] + 1e-6
    ok, diff = NL.compare(NL.emitted_netlist_inprocess(res, spec), NL.spec_netlist(spec))
    assert ok, diff
