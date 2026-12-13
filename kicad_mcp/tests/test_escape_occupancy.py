"""SR-308 — pin-ring escape-corridor occupancy signal
(``routability_oracle.score_placement_escape_occupancy``).

Hermetic geometry tests on tiny synthetic ``.kicad_pcb`` text: the ray/obstacle
algebra (open vs blocked corridor, same-net non-blocking, layer separation,
``!NET`` exclusion, interior-pad skip, determinism) plus the arbiter-mode
dispatch in ``place_best``. The ground-truth discrimination measurement (the
SR-297 arm pairs) is the scratch experiment recorded on issue SR-308 — not a unit
test — and FR ×3 validation of the full selection loop is still pending, which
is why the mode ships opt-in/research-grade.
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.authoring.pcb.routability_oracle import (
    _excluded_nets, score_placement_escape_occupancy)
from kicad_mcp.authoring.recipes.place_best import _arbiter_mode


def _pad(num, x, y, w, h, net_id, layer='"F.Cu"'):
    return (f'(pad "{num}" smd rect (at {x} {y}) (size {w} {h}) '
            f'(layers {layer}) (net {net_id}))')


def _board(extra_footprints="", nets=('VIN', 'VOUT', 'FB', 'GND')):
    """A 6-pad SOIC-ish ring IC at the origin + ``extra_footprints`` text.

    U1 pads: left column x=-2 (pads 1-3), right column x=+2 (pads 4-6),
    y ∈ {-1.5, 0, 1.5}; pad size 1×0.6 mm. Escape rays go left/right.
    """
    net_decls = "\n".join(f'(net {i + 1} "{n}")' for i, n in enumerate(nets))
    u1_pads = "\n".join([
        _pad(1, -2, -1.5, 1, 0.6, 1), _pad(2, -2, 0, 1, 0.6, 2),
        _pad(3, -2, 1.5, 1, 0.6, 3), _pad(4, 2, -1.5, 1, 0.6, 4),
        _pad(5, 2, 0, 1, 0.6, 2), _pad(6, 2, 1.5, 1, 0.6, 1),
    ])
    return f"""(kicad_pcb (version 20241229) (generator test)
  {net_decls}
  (footprint "test:SOIC6" (at 100 100)
    (property "Reference" "U1" (at 0 0))
    {u1_pads})
  {extra_footprints})
"""


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "board.kicad_pcb"
    p.write_text(text)
    return p


def test_open_board_scores_low_and_contract_shape(tmp_path):
    r = score_placement_escape_occupancy(_write(tmp_path, _board()))
    assert r["ok"] and r["available"]
    # 6 perimeter pads, all with nets, nothing else on the board: every ray
    # runs the full reach, occupancy 0.
    assert r["n_pads"] == 6
    assert r["score"] == 0.0
    assert r["blocked_1mm"] == 0
    assert r["per_ref"]["U1"]["n"] == 6


def test_cross_net_blocker_raises_score(tmp_path):
    # An 0402-ish blocker on net FB in U1 pad 2's escape corridor: pad copper
    # edge at world x=97.5, blocker copper edge at x=96.5 + 0.25 inflate
    # ⇒ free run 0.75 mm (< 1 mm ⇒ blocked).
    blocker = ('(footprint "test:R" (at 96 100)\n'
               '  (property "Reference" "R9" (at 0 0))\n  '
               + _pad(1, 0, 0, 1, 0.5, 3) + ")")
    open_r = score_placement_escape_occupancy(_write(tmp_path, _board()))
    blocked = score_placement_escape_occupancy(
        _write(tmp_path, _board(extra_footprints=blocker)))
    assert blocked["score"] > open_r["score"]
    assert blocked["blocked_1mm"] == 1          # free run < 1 mm on pad 2's ray
    # only pad 2's ray is touched; the other five still run free
    assert blocked["n_pads"] == 6


def test_same_net_pad_does_not_block(tmp_path):
    # Same geometry, but the blocker sits on pad 2's OWN net (VOUT, id 2) —
    # routing toward it is the point, not an obstruction.
    companion = ('(footprint "test:R" (at 95.5 100)\n'
                 '  (property "Reference" "R9" (at 0 0))\n  '
                 + _pad(1, 0, 0, 1, 0.5, 2) + ")")
    r = score_placement_escape_occupancy(
        _write(tmp_path, _board(extra_footprints=companion)))
    assert r["score"] == 0.0
    assert r["blocked_1mm"] == 0


def test_other_layer_pad_does_not_block(tmp_path):
    blocker = ('(footprint "test:R" (at 95.5 100)\n'
               '  (property "Reference" "R9" (at 0 0))\n  '
               + _pad(1, 0, 0, 1, 0.5, 3, layer='"B.Cu"') + ")")
    r = score_placement_escape_occupancy(
        _write(tmp_path, _board(extra_footprints=blocker)))
    assert r["score"] == 0.0


def test_route_nets_exclusions_drop_demand_but_keep_obstacles(tmp_path):
    # Excluding GND must drop GND *rays* (here: none of U1's nets is GND, so
    # exclude VIN instead — pads 1 and 6) but an excluded-net pad elsewhere
    # still blocks as copper.
    assert _excluded_nets(["*", "!GND"]) == frozenset({"GND"})
    assert _excluded_nets(None) == frozenset()
    r_all = score_placement_escape_occupancy(_write(tmp_path, _board()))
    r_excl = score_placement_escape_occupancy(
        _write(tmp_path, _board()), route_nets=["*", "!VIN"])
    assert r_all["n_pads"] == 6 and r_excl["n_pads"] == 4
    # excluded-net copper still obstructs other rays: a VIN blocker in front
    # of pad 2 (net VOUT) raises the score even though VIN casts no rays.
    blocker = ('(footprint "test:C" (at 95.5 100)\n'
               '  (property "Reference" "C9" (at 0 0))\n  '
               + _pad(1, 0, 0, 1, 0.5, 1) + ")")
    r_blocked = score_placement_escape_occupancy(
        _write(tmp_path, _board(extra_footprints=blocker)),
        route_nets=["*", "!VIN"])
    assert r_blocked["score"] > r_excl["score"]


def test_small_footprints_cast_no_rays(tmp_path):
    # A 2-pad part (below ring_min_pads) contributes no demand of its own.
    two_pad = ('(footprint "test:R" (at 120 120)\n'
               '  (property "Reference" "R1" (at 0 0))\n  '
               + _pad(1, -0.5, 0, 0.5, 0.5, 3) + "\n  "
               + _pad(2, 0.5, 0, 0.5, 0.5, 4) + ")")
    r = score_placement_escape_occupancy(
        _write(tmp_path, _board(extra_footprints=two_pad)))
    assert set(r["per_ref"]) == {"U1"}
    assert r["n_pads"] == 6


def test_score_is_worst_ring_not_board_mean(tmp_path):
    # A second, far-away 6-pad ring with a blocker hard against one pad: the
    # board score must be the WORST ring's mean (undiluted by U1's open ring),
    # not the all-pads mean.
    u2_pads = "\n".join([
        _pad(1, -2, -1.5, 1, 0.6, 1), _pad(2, -2, 0, 1, 0.6, 2),
        _pad(3, -2, 1.5, 1, 0.6, 3), _pad(4, 2, -1.5, 1, 0.6, 4),
        _pad(5, 2, 0, 1, 0.6, 2), _pad(6, 2, 1.5, 1, 0.6, 1),
    ])
    extra = (f'(footprint "test:SOIC6" (at 150 150)\n'
             f'  (property "Reference" "U2" (at 0 0))\n  {u2_pads})\n'
             '(footprint "test:R" (at 146.7 150)\n'
             '  (property "Reference" "R9" (at 0 0))\n  '
             + _pad(1, 0, 0, 1, 0.5, 4) + ")")
    r = score_placement_escape_occupancy(_write(tmp_path, _board(extra_footprints=extra)))
    assert set(r["per_ref"]) == {"U1", "U2"}
    assert r["per_ref"]["U1"]["mean"] == 0.0
    assert r["per_ref"]["U2"]["mean"] > 0.0
    assert r["score"] == r["per_ref"]["U2"]["mean"]
    assert r["worst_ref_occupancy"] == r["score"]
    assert 0.0 < r["mean_occupancy"] < r["score"]


def test_deterministic(tmp_path):
    blocker = ('(footprint "test:R" (at 95.5 100)\n'
               '  (property "Reference" "R9" (at 0 0))\n  '
               + _pad(1, 0, 0, 1, 0.5, 3) + ")")
    p = _write(tmp_path, _board(extra_footprints=blocker))
    a = score_placement_escape_occupancy(p)
    b = score_placement_escape_occupancy(p)
    a.pop("elapsed_s"), b.pop("elapsed_s")
    assert a == b


def test_arbiter_mode_passthrough():
    # "occupancy" must survive _arbiter_mode normalization (opt-in mode).
    assert _arbiter_mode("occupancy") == "occupancy"
    assert _arbiter_mode(True) == "fr"
    assert _arbiter_mode(False) is None


def test_place_best_dispatches_occupancy(monkeypatch, tmp_path):
    # place_best._routability_sort must call the occupancy scorer (and only
    # it) when arbiter="occupancy"; FR/KRT scorers must not be touched.
    import kicad_mcp.authoring.pcb.routability_oracle as oracle_mod
    from kicad_mcp.authoring.recipes.place_best import _routability_sort

    calls = []
    monkeypatch.setattr(oracle_mod, "score_placement_escape_occupancy",
                        lambda pcb, **kw: calls.append((pcb, kw)) or
                        {"ok": True, "available": True, "score": 0.25})

    def boom(name):
        def _f(pcb, **kw):
            raise AssertionError(f"{name} called for occupancy arbiter")
        return _f
    monkeypatch.setattr(oracle_mod, "score_placement_fr_probe", boom("fr"))
    monkeypatch.setattr(oracle_mod, "score_placement_routability", boom("krt"))

    sort, r = _routability_sort(Path("x.kicad_pcb"),
                                {"route_nets": ["*", "!GND"]}, "occupancy")
    assert sort == -0.25 and r["ok"]
    assert calls == [(Path("x.kicad_pcb"), {"route_nets": ["*", "!GND"]})]
