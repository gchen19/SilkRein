"""Enclosure model + check_enclosure_fit (issue SR-90, session 2).

Fixture board (emitted by ``build_pcb``, offline): 30×20 mm outline at
(95, 45)–(125, 65), thickness 1.6 mm, three 0603 parts (heuristic height
0.55 mm):

* U1 top at board (100, 50)
* J1 top at board (124, 55), rot 90 — the "connector" at the east edge
* C2 bottom at board (110, 60)

With the board centered in a 40×30 cavity (offset (5, 5)) the cavity
positions are U1 (10, 20), J1 (34, 15), C2 (20, 10) — cavity y flips
board y (KiCad y-down → cavity y-up). Every violation class from the
issue is exercised with hand-computed margins.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.enclosure import (
    board_outline_bbox,
    board_thickness_mm,
    check_enclosure_fit,
    enclosure_to_board_outline,
    parse_enclosure_spec,
)

@pytest.fixture(autouse=True)
def _no_3d_models(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin heights to the deterministic heuristic table.

    SR-318: ``build_pcb`` boards now carry ``(model …)`` refs, so on a machine
    with KiCad's 3dmodels installed the height resolver would measure the
    real STEP bodies (machine-dependent) instead of the 0.55 mm heuristic the
    hand-computed margins below assume. Pointing the path variable at a
    nonexistent dir makes resolution fall back to the heuristic everywhere.
    """
    monkeypatch.setenv("KICAD10_3DMODEL_DIR", "/nonexistent-3dmodels-i318")
    monkeypatch.setenv("KICAD_3DMODEL_DIR", "/nonexistent-3dmodels-i318")


_SPEC = {
    "parts": [
        {"ref": "U1", "value": "R", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "J1", "value": "CONN", "footprint": "0603",
         "at_mm": [124, 55], "rotation_deg": 90},
        {"ref": "C2", "value": "C", "footprint": "0603",
         "at_mm": [110, 60], "layer": "B.Cu"},
    ],
    "nets": [
        {"name": "SIG", "nodes": [["U1", "1"], ["J1", "1"], ["C2", "1"]]},
        {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"], ["C2", "2"]]},
    ],
    "board": {"size_mm": [30, 20], "origin_mm": [95, 45]},
}


@pytest.fixture(scope="module")
def board(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("enc") / "board.kicad_pcb"
    build_pcb(_SPEC, out)
    return out


@pytest.fixture(scope="module")
def mystery_board(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Same board with U1's footprint renamed to something no heuristic
    knows — the unknown-height part."""
    out = tmp_path_factory.mktemp("enc_unknown") / "board.kicad_pcb"
    build_pcb(_SPEC, out)
    out.write_text(out.read_text().replace(
        '(footprint "kicad_mcp:R_0603"', '(footprint "Foo:MYSTERY"', 1))
    return out


def _base_enclosure(**over) -> dict:
    enc = {
        "internal_size_mm": [40, 30, 10],
        "standoff_height_mm": 3.0,
        "board_xy_clearance_mm": 0.5,
        "top_clearance_mm": 0.5,
        "bottom_clearance_mm": 0.5,
    }
    enc.update(over)
    return enc


def _findings(result: dict, kind: str) -> list[dict]:
    return [f for f in result["findings"] if f["kind"] == kind]


# ---------------------------------------------------------------------------
# Board geometry readers
# ---------------------------------------------------------------------------


def test_outline_and_thickness(board: Path):
    assert board_outline_bbox(board) == pytest.approx((95.0, 45.0, 125.0, 65.0))
    th, warn = board_thickness_mm(board)
    assert th == pytest.approx(1.6)
    assert warn is None


# ---------------------------------------------------------------------------
# All-clear
# ---------------------------------------------------------------------------


def test_all_clear(board: Path):
    r = check_enclosure_fit(board, _base_enclosure())
    assert r["fits"] is True
    assert r["all_verified"] is True
    assert r["error_count"] == 0
    assert r["findings"] == []
    b = r["board"]
    # Z stack: board bottom 3.0, + 1.6 thickness → top 4.6, 5.4 mm of air
    # below the 10 mm ceiling.
    assert b["board_bottom_z_mm"] == pytest.approx(3.0)
    assert b["board_top_z_mm"] == pytest.approx(4.6)
    assert b["space_above_board_mm"] == pytest.approx(5.4)
    assert b["space_below_board_mm"] == pytest.approx(3.0)
    # Centered 30x20 board in 40x30 → 5 mm to each wall, minus 0.5 clearance.
    assert b["offset_in_cavity_mm"] == pytest.approx([5.0, 5.0])
    for margin in b["edge_margins_mm"].values():
        assert margin == pytest.approx(4.5)


# ---------------------------------------------------------------------------
# Violation class: too-tall part in a low zone
# ---------------------------------------------------------------------------


def test_zone_ceiling_violation(board: Path):
    enc = _base_enclosure(zones=[{
        "name": "under_display",
        "rect_mm": [5, 15, 20, 25],       # cavity frame; contains U1 (10, 20)
        "max_height_mm": 0.3,
        "side": "top",
    }])
    r = check_enclosure_fit(board, enc)
    assert r["fits"] is False
    hits = _findings(r, "part_zone_ceiling")
    assert [f["ref"] for f in hits] == ["U1"]
    f = hits[0]
    # 0.55 mm part under a 0.3 mm ceiling → over by 0.25.
    assert f["margin_mm"] == pytest.approx(-0.25)
    assert f["numbers"]["height_mm"] == pytest.approx(0.55)
    assert f["numbers"]["height_source"] == "heuristic"
    assert f["numbers"]["zone_max_height_mm"] == pytest.approx(0.3)


def test_zone_wrong_side_does_not_trip(board: Path):
    enc = _base_enclosure(zones=[{
        "name": "under_display",
        "rect_mm": [5, 15, 20, 25],
        "max_height_mm": 0.3,
        "side": "bottom",                  # U1 is a top part
    }])
    r = check_enclosure_fit(board, enc)
    assert r["fits"] is True


# ---------------------------------------------------------------------------
# Violation class: part inside a keep-out volume
# ---------------------------------------------------------------------------


def test_keepout_violation(board: Path):
    enc = _base_enclosure(keepouts=[{
        "name": "boss",
        "rect_mm": [19, 9, 21, 11],       # contains C2 (20, 10), bottom side
        "z_mm": [0, 10],
    }])
    r = check_enclosure_fit(board, enc)
    assert r["fits"] is False
    hits = _findings(r, "part_keepout")
    assert [f["ref"] for f in hits] == ["C2"]
    nums = hits[0]["numbers"]
    # Bottom part: chip-cap height 0.9 → z interval [3.0 - 0.9, 3.0] = [2.1, 3.0].
    assert nums["part_z_mm"] == pytest.approx([2.1, 3.0])
    assert nums["z_overlap_mm"] == pytest.approx(0.9)


def test_keepout_z_disjoint_does_not_trip(board: Path):
    enc = _base_enclosure(keepouts=[{
        "name": "lid_rib",
        "rect_mm": [19, 9, 21, 11],
        "z_mm": [8, 10],                   # above C2's [2.1, 3.0] interval
    }])
    r = check_enclosure_fit(board, enc)
    assert r["fits"] is True


# ---------------------------------------------------------------------------
# Violation class: board too big for the envelope
# ---------------------------------------------------------------------------


def test_board_too_big(board: Path):
    enc = _base_enclosure(internal_size_mm=[28, 30, 10])   # board is 30 wide
    r = check_enclosure_fit(board, enc)
    assert r["fits"] is False
    hits = _findings(r, "board_outline")
    walls = {f["name"]: f["margin_mm"] for f in hits}
    # Centered: offset x = (28-30)/2 = -1 → west margin -1 - 0.5 = -1.5,
    # east margin 28 - (-1 + 30) - 0.5 = -1.5.
    assert walls["west"] == pytest.approx(-1.5)
    assert walls["east"] == pytest.approx(-1.5)
    assert "south" not in walls and "north" not in walls


def test_cavity_too_shallow_for_bare_board(board: Path):
    enc = _base_enclosure(internal_size_mm=[40, 30, 4.5])   # 3 + 1.6 = 4.6
    r = check_enclosure_fit(board, enc)
    assert r["fits"] is False
    zf = _findings(r, "board_zstack")
    assert len(zf) == 1
    assert zf[0]["margin_mm"] == pytest.approx(-0.1)
    # And every top part now also fails its envelope check.
    env = _findings(r, "part_height_envelope")
    assert {f["ref"] for f in env} == {"U1", "J1"}


def test_top_part_hits_lid(board: Path):
    # 5.05 mm cavity: board top at 4.6, air above = 0.45 < 0.55 + 0.5.
    enc = _base_enclosure(internal_size_mm=[40, 30, 5.05])
    r = check_enclosure_fit(board, enc)
    env = {f["ref"]: f for f in _findings(r, "part_height_envelope")}
    assert set(env) == {"U1", "J1"}
    # margin = 0.45 - 0.5 - 0.55 = -0.6
    assert env["U1"]["margin_mm"] == pytest.approx(-0.6)
    assert env["U1"]["numbers"]["space_above_board_mm"] == pytest.approx(0.45)


def test_bottom_part_hits_floor(board: Path):
    # Standoffs of 0.8 mm: bottom gap 0.8 < 0.9 (chip-cap height) + 0.5 clearance.
    enc = _base_enclosure(standoff_height_mm=0.8)
    r = check_enclosure_fit(board, enc)
    env = {f["ref"]: f for f in _findings(r, "part_height_envelope")}
    assert set(env) == {"C2"}
    assert env["C2"]["margin_mm"] == pytest.approx(0.8 - 0.5 - 0.9)
    assert env["C2"]["numbers"]["side"] == "bottom"


# ---------------------------------------------------------------------------
# Violation class: connector vs port window
# ---------------------------------------------------------------------------


def test_port_window_setback_violation(board: Path):
    # Board centered → J1's outer face ~5.5 mm inside the east wall.
    enc = _base_enclosure(port_windows=[{
        "ref": "J1", "wall": "east", "center_mm": 15.0, "width_mm": 6.0,
    }])
    r = check_enclosure_fit(board, enc)
    hits = _findings(r, "port_window")
    assert len(hits) == 1 and hits[0]["severity"] == "error"
    assert hits[0]["numbers"]["setback_mm"] > 2.0


def test_port_window_aligned_passes(board: Path):
    # Push the board east: offset (9.5, 5) → J1 spans cavity y [14, 16],
    # outer face 1.0 mm from the wall (J1 pads reach board x 124.5 → cavity
    # x 39). Window y [12, 18] covers it.
    enc = _base_enclosure(
        board_offset_mm=[9.5, 5.0],
        board_xy_clearance_mm=0.25,
        port_windows=[{
            "ref": "J1", "wall": "east", "center_mm": 15.0, "width_mm": 6.0,
            "max_setback_mm": 1.5,
        }])
    r = check_enclosure_fit(board, enc)
    assert _findings(r, "port_window") == []
    assert r["fits"] is True


def test_port_window_span_misaligned(board: Path):
    enc = _base_enclosure(
        board_offset_mm=[9.5, 5.0],
        board_xy_clearance_mm=0.25,
        port_windows=[{
            "ref": "J1", "wall": "east", "center_mm": 25.0, "width_mm": 2.0,
            "max_setback_mm": 1.5,
        }])
    r = check_enclosure_fit(board, enc)
    hits = _findings(r, "port_window")
    assert len(hits) == 1
    # SR-2085: J1 carries a courtyard now (pad union 2.55 mm + 0.25 mm a side =
    # 3.05 mm), and the fit reads a courtyard before pads — as it always has
    # for a library footprint: cavity y [13.475, 16.525] (rot 90, board y 55
    # → cavity y 15 center); window [24, 26] → low margin 13.475-24 = -10.525.
    assert hits[0]["numbers"]["part_span_mm"] == pytest.approx([13.475, 16.525])
    assert hits[0]["numbers"]["window_span_mm"] == pytest.approx([24.0, 26.0])
    assert hits[0]["margin_mm"] == pytest.approx(-10.525)


def test_port_window_z_misaligned(board: Path):
    # Window z [8, 9] but J1 occupies [4.6, 5.15].
    enc = _base_enclosure(
        board_offset_mm=[9.5, 5.0],
        board_xy_clearance_mm=0.25,
        port_windows=[{
            "ref": "J1", "wall": "east", "center_mm": 15.0, "width_mm": 6.0,
            "max_setback_mm": 1.5, "z_mm": [8, 9],
        }])
    r = check_enclosure_fit(board, enc)
    hits = _findings(r, "port_window")
    assert len(hits) == 1
    assert hits[0]["numbers"]["part_z_mm"] == pytest.approx([4.6, 5.15])
    assert hits[0]["numbers"]["z_margins_mm"][0] == pytest.approx(4.6 - 8.0)


def test_port_window_missing_ref(board: Path):
    enc = _base_enclosure(port_windows=[{
        "ref": "J9", "wall": "west", "center_mm": 15.0, "width_mm": 6.0,
    }])
    r = check_enclosure_fit(board, enc)
    hits = _findings(r, "port_window")
    assert len(hits) == 1
    assert "no such part" in hits[0]["message"]
    assert r["fits"] is False


# ---------------------------------------------------------------------------
# Violation class: unknown-height part → unverifiable, never silently passed
# ---------------------------------------------------------------------------


def test_unknown_height_is_unverifiable(mystery_board: Path):
    r = check_enclosure_fit(mystery_board, _base_enclosure())
    assert r["error_count"] == 0
    assert r["fits"] is True                 # no *known* violation …
    assert r["all_verified"] is False        # … but not a verified fit
    assert r["unverified_refs"] == ["U1"]
    hits = _findings(r, "unknown_height")
    assert len(hits) == 1 and hits[0]["severity"] == "unverifiable"
    assert hits[0]["ref"] == "U1"


def test_height_override_makes_unknown_verifiable(mystery_board: Path):
    r = check_enclosure_fit(
        mystery_board, _base_enclosure(), height_overrides={"U1": 4.0})
    assert r["unverified_refs"] == []
    assert r["all_verified"] is True
    assert r["fits"] is True

    # An override that busts the lid: 4.0 → needs 4.5 above board, 5.4 exists;
    # 5.5 → needs 6.0, over by 0.6.
    r = check_enclosure_fit(
        mystery_board, _base_enclosure(), height_overrides={"U1": 5.5})
    env = _findings(r, "part_height_envelope")
    assert [f["ref"] for f in env] == ["U1"]
    assert env[0]["margin_mm"] == pytest.approx(-0.6)
    assert env[0]["numbers"]["height_source"] == "override"


# ---------------------------------------------------------------------------
# Spec parsing
# ---------------------------------------------------------------------------


def test_parse_rejects_bad_specs():
    with pytest.raises(ValueError, match="internal_size_mm"):
        parse_enclosure_spec({})
    with pytest.raises(ValueError, match="wall"):
        parse_enclosure_spec({
            "internal_size_mm": [10, 10, 10],
            "port_windows": [{"ref": "J1", "wall": "up",
                              "center_mm": 1, "width_mm": 1}],
        })
    with pytest.raises(ValueError, match="side"):
        parse_enclosure_spec({
            "internal_size_mm": [10, 10, 10],
            "zones": [{"rect_mm": [0, 0, 1, 1], "max_height_mm": 1,
                       "side": "middle"}],
        })
    with pytest.raises(ValueError, match="rect_mm"):
        parse_enclosure_spec({
            "internal_size_mm": [10, 10, 10],
            "keepouts": [{"rect_mm": [5, 0, 1, 1], "z_mm": [0, 1]}],
        })


def test_parse_defaults():
    enc = parse_enclosure_spec({"internal_size_mm": [10, 20, 30]})
    assert enc.internal_size_mm == (10.0, 20.0, 30.0)
    assert enc.standoff_height_mm == 3.0
    assert enc.board_offset_mm is None
    assert enc.zones == [] and enc.keepouts == [] and enc.port_windows == []
    assert enc.boss_positions == []


# ---------------------------------------------------------------------------
# Slice 1: derive a board outline (+ mounting holes) FROM an enclosure (SR-90)
# ---------------------------------------------------------------------------


def _outline_spec(size_mm, origin_mm) -> dict:
    """A minimal 3-part board sized to a derived outline."""
    ox, oy = origin_mm
    sx, sy = size_mm
    return {
        "parts": [
            {"ref": "U1", "value": "R", "footprint": "0603",
             "at_mm": [ox + sx / 2, oy + sy / 2]},
            {"ref": "C1", "value": "C", "footprint": "0603",
             "at_mm": [ox + 3, oy + 3]},
            {"ref": "C2", "value": "C", "footprint": "0603",
             "at_mm": [ox + sx - 3, oy + sy - 3], "layer": "B.Cu"},
        ],
        "nets": [
            {"name": "SIG", "nodes": [["U1", "1"], ["C1", "1"], ["C2", "1"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["C1", "2"], ["C2", "2"]]},
        ],
        "board": {"size_mm": list(size_mm), "origin_mm": list(origin_mm)},
    }


def test_enclosure_to_board_outline_geometry():
    enc = _base_enclosure(
        internal_size_mm=[40, 30, 10],
        boss_positions=[
            {"name": "nw", "at_mm": [5, 5], "hole_diameter_mm": 2.7},
            {"name": "se", "at_mm": [35, 25]},
            {"name": "off", "at_mm": [39.5, 5]},   # inside the clearance band
        ])
    out = enclosure_to_board_outline(enc, fit_margin_mm=0.5)
    # 40 - 2*(0.5 clearance + 0.5 fit) = 38; 30 - 2 = 28.
    assert out["size_mm"] == pytest.approx([38.0, 28.0])
    # Centred: (40-38)/2 = 1.0, (30-28)/2 = 1.0.
    assert out["origin_mm"] == pytest.approx([1.0, 1.0])
    holes = {h["name"]: h for h in out["mounting_holes"]}
    assert holes["nw"]["at_mm"] == pytest.approx([4.0, 4.0])       # (5,5)-(1,1)
    assert holes["nw"]["diameter_mm"] == pytest.approx(2.7)
    assert holes["nw"]["keepout_diameter_mm"] == pytest.approx(2.7)
    assert holes["nw"]["in_bounds"] is True
    assert holes["se"]["at_mm"] == pytest.approx([34.0, 24.0])
    assert holes["se"]["in_bounds"] is True
    # (39.5,5) → board-local (38.5, 4): x past the 38 mm board edge.
    assert holes["off"]["in_bounds"] is False


def test_enclosure_to_board_outline_feeds_fit(tmp_path: Path):
    """Derive an outline, emit that board, and it fits with positive margins."""
    enc = _base_enclosure(internal_size_mm=[40, 30, 10])
    out = enclosure_to_board_outline(enc, fit_margin_mm=0.5)
    pcb = tmp_path / "derived.kicad_pcb"
    build_pcb(_outline_spec(out["size_mm"], out["origin_mm"]), pcb)
    assert board_outline_bbox(pcb) == pytest.approx(
        (1.0, 1.0, 39.0, 29.0))
    r = check_enclosure_fit(pcb, enc)
    assert r["fits"] is True
    # Positive edge margins on every wall (fit_margin buys the headroom).
    for wall, margin in r["board"]["edge_margins_mm"].items():
        assert margin > 0.0, (wall, margin)
        assert margin == pytest.approx(0.5)


def test_enclosure_to_board_outline_rejects_tiny_cavity():
    with pytest.raises(ValueError, match="too small"):
        enclosure_to_board_outline(
            _base_enclosure(internal_size_mm=[1.5, 30, 10]), fit_margin_mm=0.5)


# ---------------------------------------------------------------------------
# Slice 2: height-aware placement — flip a too-tall top part to the bottom (SR-90)
# ---------------------------------------------------------------------------


def _place_spec() -> dict:
    return {
        "parts": [
            {"ref": "U1", "value": "R", "footprint": "0603", "symbol": "Device:R"},
            {"ref": "C1", "value": "C", "footprint": "0603", "symbol": "Device:C"},
            {"ref": "C2", "value": "C", "footprint": "0603", "symbol": "Device:C"},
        ],
        "nets": [
            {"name": "SIG", "nodes": [["U1", "1"], ["C1", "1"], ["C2", "1"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["C1", "2"], ["C2", "2"]]},
        ],
        "board": {"size_mm": [30, 20], "origin_mm": [0, 0]},
    }


def test_placer_enclosure_none_is_noop():
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.pcb.board_placer import place_board

    circuit = parse_spec(_place_spec(), strict=False)
    pl = place_board(circuit)
    assert pl.backside_refs == frozenset()
    assert "enclosure" not in pl.report


def test_placer_flips_tall_part_to_bottom(tmp_path: Path):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.pcb.board_placer import place_board

    circuit = parse_spec(_place_spec(), strict=False)
    # Cavity Z 6.0: board_top 3.0 + 1.6 = 4.6, top budget 6 - 4.6 - 0.5 = 0.9.
    # bottom budget 3.0 - 0.5 = 2.5. A 2.0 mm U1 busts the top, fits below.
    enc = _base_enclosure(internal_size_mm=[40, 30, 6.0])
    pl = place_board(circuit, enclosure=enc, part_heights={"U1": 2.0})
    assert "U1" in pl.backside_refs
    assert pl.report["enclosure"]["flipped_to_bottom"] == ["U1"]
    assert pl.report["enclosure"]["unresolved"] == []

    # Emit the resolved board and confirm the checker now passes.
    placed = pl.apply_to(circuit)
    pcb = tmp_path / "placed.kicad_pcb"
    build_pcb(placed, pcb)
    r = check_enclosure_fit(pcb, enc, height_overrides={"U1": 2.0})
    assert r["fits"] is True
    # U1 really landed on the bottom copper.
    from kicad_mcp.threed.heights import part_heights
    sides = {p.ref: p.side for p in part_heights(pcb)}
    assert sides["U1"] == "bottom"


def test_placer_unresolvable_tall_part_is_penalty():
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.pcb.board_placer import place_board

    circuit = parse_spec(_place_spec(), strict=False)
    enc = _base_enclosure(internal_size_mm=[40, 30, 6.0])
    # 3.0 mm busts top (0.9) AND bottom (2.5) budgets → cannot be resolved.
    pl = place_board(circuit, enclosure=enc, part_heights={"U1": 3.0})
    assert "U1" not in pl.backside_refs
    enc_rep = pl.report["enclosure"]
    assert [u["ref"] for u in enc_rep["unresolved"]] == ["U1"]
    assert enc_rep["penalty_mm"] > 0.0
