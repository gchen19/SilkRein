"""SR-2886 item 7 — readers that called ``parse_stackup`` go through
``resolve_board_stackup`` and say where their substrate came from.

Every reader is tested on a declared stackup, on none, and on a malformed one
(a declared dielectric with no ``epsilon_r``). No reader that skipped or
refused before may start returning a number from the assumed default.
"""
from __future__ import annotations

import pytest

from kicad_mcp.analysis.antenna_substrate import board_substrate
from kicad_mcp.analysis.board_stackup import (
    STACKUP_SOURCE_ASSUMED,
    STACKUP_SOURCE_NONE,
    resolve_board_stackup,
)
from kicad_mcp.analysis.ibis_eye import _resolve_eye_line, board_loss
from kicad_mcp.analysis.ibis_link import line_from_board
from kicad_mcp.analysis.impedance import microstrip_z0, parse_stackup
from kicad_mcp.analysis.rf_rules import check_rf_structure_layout, lambda_g_mm
from kicad_mcp.authoring.rf_fence import generate_rf_fence

_F = 10e9
_STACK = {
    "declared": ('(setup (stackup (layer "F.Cu" (type "copper") (thickness 0.07))'
                 ' (layer "dielectric 1" (type "core") (thickness 0.8)'
                 ' (epsilon_r 3.66) (loss_tangent 0.0092))'
                 ' (layer "B.Cu" (type "copper") (thickness 0.07))))\n'),
    "none": "",
    "malformed": ('(setup (stackup (layer "F.Cu" (type "copper") (thickness 0.07))'
                  ' (layer "dielectric 1" (type "core") (thickness 0.8))'
                  ' (layer "B.Cu" (type "copper") (thickness 0.07))))\n'),
}
_UNUSABLE = ("none", "malformed")
_Z0_DECLARED = microstrip_z0(1.0, 0.8, 0.07, 3.66)


@pytest.fixture
def board(tmp_path):
    def make(kind: str):
        p = tmp_path / f"{kind}.kicad_pcb"
        p.write_text(
            '(kicad_pcb (version 20241229) (generator "test")\n'
            '  (general (thickness 1.6))\n'
            '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
            + _STACK[kind] +
            '  (net 0 "") (net 1 "RF") (net 2 "GND")\n'
            '  (segment (start 10 10) (end 30 10) (width 1.0) (layer "F.Cu") (net 1))\n'
            '  (zone (net 2) (net_name "GND") (layer "B.Cu") '
            '(polygon (pts (xy 0 0) (xy 40 0) (xy 40 20) (xy 0 20))))\n'
            '  (via (at 10 30) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 2))\n'
            '  (gr_rect (start 0 0) (end 40 40) (layer "Edge.Cuts"))\n)\n')
        return p
    return make


# --- the accessor ----------------------------------------------------------

@pytest.mark.parametrize("kind", list(_STACK))
def test_declared_only_resolution_is_parse_stackup(board, kind):
    pcb = board(kind)
    st = resolve_board_stackup(pcb, allow_assumed=False)
    assert list(st.layers) == parse_stackup(pcb)
    assert st.source == ("board" if kind == "declared" else STACKUP_SOURCE_NONE)
    assert st.assumed is False
    assert bool(st.note) is (kind in _UNUSABLE)
    if kind in _UNUSABLE:       # the default path is untouched
        full = resolve_board_stackup(pcb)
        assert full.source == STACKUP_SOURCE_ASSUMED and full.assumed


# --- check_rf_structure_layout ---------------------------------------------

def _check(pcb, **kw):
    return check_rf_structure_layout(
        pcb, f_max_hz=_F, nets=["RF"],
        rules=("controlled_impedance_feed", "stitching_fence"), **kw)


def test_rf_rules_declared(board):
    res = _check(board("declared"))
    row = res["rules"]["controlled_impedance_feed"]["nets"][0]
    assert row["z0_ohm"] == round(_Z0_DECLARED, 2)
    assert row["stackup_source"] == "board"
    assert res["stackup_source"] == res["eps_r_source"] == "board"
    assert "stackup_note" not in res
    assert res["lambda_g_mm"] == round(lambda_g_mm(_F, 3.66), 3)


@pytest.mark.parametrize("kind", _UNUSABLE)
def test_rf_rules_without_a_usable_stackup_still_skip(board, kind):
    res = _check(board(kind))
    assert {r["status"] for r in res["rules"].values()} == {"skipped"}
    assert res["eps_r_for_lambda"] is None and res["lambda_g_mm"] is None
    assert res["stackup_source"] == res["eps_r_source"] == "none"
    assert "no default was substituted" in res["stackup_note"]


@pytest.mark.parametrize("kind", _UNUSABLE)
def test_rf_rules_overrides_are_reported_as_arguments(board, kind):
    res = _check(board(kind), dielectric_height_mm=0.2, dielectric_eps_r=4.4)
    row = res["rules"]["controlled_impedance_feed"]["nets"][0]
    assert row["z0_ohm"] == round(microstrip_z0(1.0, 0.2, 0.035, 4.4), 2)
    assert row["stackup_source"] == "argument"
    assert res["stackup_source"] == res["eps_r_source"] == "argument"
    # εr alone sizes λ_g but resolves no Z0 geometry
    res = _check(board(kind), dielectric_eps_r=4.4)
    assert res["stackup_source"] == "none" and res["eps_r_source"] == "argument"
    assert res["rules"]["controlled_impedance_feed"]["status"] == "skipped"


def test_rf_rules_override_on_a_declared_board(board):
    """Z0 keeps the declared stack; λ_g takes the explicit εr. Each says so."""
    res = _check(board("declared"), dielectric_height_mm=0.2, dielectric_eps_r=4.4)
    row = res["rules"]["controlled_impedance_feed"]["nets"][0]
    assert row["z0_ohm"] == round(_Z0_DECLARED, 2)
    assert row["stackup_source"] == res["stackup_source"] == "board"
    assert res["eps_r_source"] == "argument" and res["eps_r_for_lambda"] == 4.4


# --- generate_rf_fence -----------------------------------------------------

def _fence(pcb, **kw):
    return generate_rf_fence(pcb, f_max_hz=_F, region=(10, 10, 20, 20),
                             verify=False, **kw)


def test_fence_declared(board):
    out = _fence(board("declared"))
    assert out["ok"] and out["stackup_source"] == "board" and out["eps_r"] == 3.66
    assert out["lambda_g_mm"] == round(lambda_g_mm(_F, 3.66), 3)


@pytest.mark.parametrize("kind", _UNUSABLE)
def test_fence_without_a_usable_stackup_still_refuses(board, kind):
    pcb = board(kind)
    out = _fence(pcb)
    assert out["ok"] is False and "dielectric_eps_r" in out["reason"]
    assert out["stackup_source"] == "none"
    assert not pcb.with_name(f"{kind}.fenced.kicad_pcb").exists()


@pytest.mark.parametrize("kind", list(_STACK))
def test_fence_explicit_eps_is_an_argument(board, kind):
    out = _fence(board(kind), dielectric_eps_r=4.4)
    assert out["ok"] and out["stackup_source"] == "argument" and out["eps_r"] == 4.4
    assert "stackup_note" not in out


# --- the antenna board substrate -------------------------------------------

@pytest.mark.parametrize("kind, want", [
    ("declared", ("board", 0.94, 0.8, 3.66)),
    ("none", ("none", None, None, None)),
    # the declared thicknesses are still the board's own; εr stays unknown
    ("malformed", ("none", 0.94, 0.8, None)),
])
def test_board_substrate_never_substitutes(board, kind, want):
    b = board_substrate(board(kind))
    assert (b["stackup_source"], b["board_mm"], b["dielectric_mm"], b["eps_r"]) == want


# --- the IBIS line ---------------------------------------------------------

def test_ibis_line_declared(board):
    pcb = board("declared")
    line = line_from_board(str(pcb), "RF")
    assert line["z0_ohm"] == round(_Z0_DECLARED, 2)
    assert line["stackup_source"] == "board (stackup)" and line["warnings"] == []
    assert board_loss(str(pcb), "F.Cu") == {
        "copper_thickness_mm": 0.07, "tan_d": pytest.approx(0.0092),
        "stackup_source": "board"}
    eye = _resolve_eye_line({"pcb_path": str(pcb), "net": "RF"})
    assert eye["ok"] and eye["copper_thickness_mm"] == 0.07
    assert eye["loss_sources"]["copper_thickness_mm"] == "board (stackup)"
    assert eye["loss_sources"]["tan_d"] == "board (stackup)"


@pytest.mark.parametrize("kind", _UNUSABLE)
def test_ibis_line_on_an_assumed_stack_says_so(board, kind):
    """Before: labelled "caller (dielectric_height_mm / eps_r)" with no warning,
    though the caller gave neither."""
    pcb = board(kind)
    line = line_from_board(str(pcb), "RF")
    assert line["z0_ohm"] == round(microstrip_z0(1.0, 1.53, 0.035, 4.5), 2)
    assert line["stackup_source"] == "assumed_default"
    assert any("declares no (stackup)" in w for w in line["warnings"])
    given = line_from_board(str(pcb), "RF", dielectric_height_mm=0.2,
                            dielectric_eps_r=4.4)
    assert given["stackup_source"] == "caller (dielectric_height_mm / eps_r)"
    assert given["warnings"] == []


@pytest.mark.parametrize("kind", _UNUSABLE)
def test_eye_never_takes_an_assumed_loss_tangent(board, kind):
    pcb = str(board(kind))
    assert board_loss(pcb, "F.Cu")["tan_d"] is None
    refused = _resolve_eye_line({"pcb_path": pcb, "net": "RF"})
    assert refused["ok"] is False and "tan_d" in refused["error"]
    got = _resolve_eye_line({"pcb_path": pcb, "net": "RF", "tan_d": 0.02})
    assert got["ok"] and got["copper_thickness_mm"] == 0.035
    assert got["loss_sources"] == {
        "width_mm": "board (routed width)", "tan_d": "caller",
        "copper_thickness_mm": "assumed_default"}
