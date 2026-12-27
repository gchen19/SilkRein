"""#969 — a controlled-impedance build says so when the solved track is far wider
than the board's default. A message only: the evidence for where the line falls is
in ``silkrein.core.authoring.wide_track``.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from silkrein.core.authoring import wide_track
from silkrein.core.authoring.board_spec_fabs import FAB_PROFILES
from silkrein.core.authoring.board_spec_parse import parse_board_spec
from silkrein.core.authoring.impedance_width import solve_impedance_widths
from silkrein.core.authoring.wide_track import far_wider_than_mm

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)
from kicad_mcp.authoring.project_builder import build_project

MARK = "the solved track is"


def _wide(warnings) -> list[str]:
    return [w for w in warnings if MARK in w]


def _board(target: dict | list, profile: str = "jlcpcb_2layer", layers: int = 2, **extra) -> dict:
    targets = target if isinstance(target, list) else [target]
    return {"layers": layers, "fab_profile": profile, "controlled_impedance": True,
            "impedance_targets": targets, **extra}


def _solve(*args, **kw) -> dict:
    return solve_impedance_widths(parse_board_spec(_board(*args, **kw), validate_fab=False))


def _spec(board: dict, nets=("RF",)) -> dict:
    refs = [f"R{i + 1}" for i in range(2 * len(nets))]
    return {
        "parts": [{"ref": r, "value": "1k", "footprint": "0603",
                   "pcb_at_mm": [20 + 8 * (i % 2), 20 + 6 * (i // 2)]}
                  for i, r in enumerate(refs)],
        "nets": [*({"name": n, "nodes": [[refs[2 * i], "1"], [refs[2 * i + 1], "1"]]}
                   for i, n in enumerate(nets)),
                 {"name": "GND", "nodes": [[r, "2"] for r in refs]}],
        "board": board}


def _build(tmp_path: Path, board: dict, nets=("RF",)) -> dict:
    return build_project(_spec(board, nets), tmp_path, project_name="w", schematic=False)


def test_the_two_layer_build_says_why_and_what_would_help(tmp_path):
    res = _build(tmp_path, _board({"net": "RF", "z0": 50}))
    (line,) = _wide(res["warnings"])                       # once in the one list
    width = res["controlled_impedance"]["targets"][0]["width_mm"]
    assert width == pytest.approx(2.802, abs=0.01)
    for part in ("'RF'", "50 ohm on F.Cu", f"{width:g} mm wide", "0.2 mm default",
                 "1.53 mm from F.Cu", "2-layer", "more layers", "a thinner board",
                 "a coplanar line", f"width_mm: {width:g}"):
        assert part in line, part


@pytest.mark.parametrize("asked", [2.802, 0.9, 0.3])
def test_a_stated_width_is_silent(asked):
    rep = _solve({"net": "RF", "z0": 50, "width_mm": asked})
    assert rep["targets"][0]["width_mm"] > 2
    assert not _wide(rep["warnings"])


def test_the_way_to_accept_it_in_the_message_leaves_no_warning_about_the_width():
    width = _solve({"net": "RF", "z0": 50})["targets"][0]["width_mm"]
    rep = _solve({"net": "RF", "z0": 50, "width_mm": width})
    assert not [w for w in rep["warnings"] if "width_mm" in w or MARK in w]


def test_nets_with_one_solve_share_a_line_and_each_is_named_once():
    rep = _solve([{"net": n, "z0": 50} for n in ("RF_A", "RF_B")] + [{"net": "LO", "z0": 40}])
    lines = _wide(rep["warnings"])
    assert len(lines) == 2
    assert sorted(sum(f"'{n}'" in w for w in lines) for n in ("RF_A", "RF_B", "LO")) == [1, 1, 1]
    assert lines[0].startswith("impedance targets 'RF_A', 'RF_B' (50 ohm on F.Cu)")


def test_an_ordinary_50_ohm_line_is_silent_on_every_offered_stackup_with_a_plane():
    seen = []
    for key, prof in FAB_PROFILES.items():
        for layers in (n for n in prof.supported_layers if 4 <= n <= 8):
            for name in prof.offered_stackups.get(layers) or (None,):
                extra = {"fab_stackup": name} if name else {}
                for layer in ("F.Cu", "In1.Cu"):
                    rep = _solve({"net": "RF", "z0": 50, "layer": layer}, key, layers, **extra)
                    assert not _wide(rep["warnings"]), (key, layers, name, layer)
                    seen.append(rep["targets"][0]["width_mm"])
    assert len(seen) > 20 and max(w for w in seen if w) > 0.35      # the widest was looked at


@pytest.mark.parametrize("default", [0.1, 0.2, 0.5, 1.0])
def test_the_board_default_moves_the_line_but_not_past_either_case(default):
    rules = {"design_rules": {"default_track_width_mm": default}}
    assert _wide(_solve({"net": "RF", "z0": 50}, **rules)["warnings"])
    rep = _solve({"net": "RF", "z0": 50}, "jlcpcb_4layer", 4,
                 fab_stackup="JLC04161H-7628", **rules)
    assert rep["targets"][0]["width_mm"] == pytest.approx(0.348, abs=0.01)
    assert not _wide(rep["warnings"])


def test_the_line_itself():
    assert [far_wider_than_mm(d) for d in (0.1, 0.2, 0.25, 0.5, 1.0, 2.0)] == \
        [0.8, 0.8, 1.0, 1.5, 1.5, 2.0]


def test_a_low_impedance_on_four_layers_is_told_about_the_plane_not_more_layers():
    (line,) = _wide(_solve({"net": "RF", "z0": 12}, "jlcpcb_4layer", 4)["warnings"])
    assert "a stackup with a plane closer to F.Cu" in line and "more layers" not in line


# --- differential pairs -------------------------------------------------------

PAIR = ("D_P", "D_N")


def _pair_build(tmp_path, entry: dict) -> tuple[dict, list[str]]:
    res = _build(tmp_path, _board({"pair": list(PAIR), "zdiff": 90, **entry}), PAIR)
    (rec,) = [r for r in res["diff_pair_impedance"] if r.get("netclass")]
    return rec, _wide(res["warnings"])


def test_a_pair_at_the_default_gap_is_silent(tmp_path):
    rec, lines = _pair_build(tmp_path, {})
    assert rec["width_mm"] == pytest.approx(0.477, abs=0.01) and not lines


def test_a_wide_pair_is_named_once_by_class_with_its_gap(tmp_path):
    rec, lines = _pair_build(tmp_path, {"gap_mm": 0.5})
    assert rec["width_mm"] > 1.5
    (line,) = lines
    for part in (f"net class {rec['netclass']!r}", "90 ohm differential", "0.5 mm gap",
                 "each track of the pair", "a smaller gap_mm",
                 f"width_mm: {rec['width_mm']:g} and gap_mm: 0.5"):
        assert part in line, part


def test_a_pair_that_states_its_width_is_silent(tmp_path):
    rec, lines = _pair_build(tmp_path, {"gap_mm": 0.5, "width_mm": 1.603})
    assert rec["width_mm"] > 1.5 and not lines


# --- a message only -----------------------------------------------------------

@pytest.mark.parametrize(("target", "nets"), [
    ({"net": "RF", "z0": 50}, ("RF",)),
    ({"pair": list(PAIR), "zdiff": 90, "gap_mm": 0.5}, PAIR)])
def test_no_emitted_file_depends_on_the_warning(tmp_path, monkeypatch, target, nets):
    def files(sub):
        res = _build(tmp_path / sub, _board(target), nets)
        return bool(_wide(res["warnings"])), {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (tmp_path / sub).glob("w.kicad_*") if p.suffix != ".json"}

    warned, with_it = files("a")
    monkeypatch.setattr(wide_track, "WIDE_MIN_MM", 1e6)
    monkeypatch.setattr(wide_track, "WIDE_MAX_MM", 1e6)
    silent, without = files("b")
    assert (warned, silent) == (True, False)
    assert {"w.kicad_pcb", "w.kicad_pro", "w.kicad_dru"} <= set(with_it)
    assert with_it == without
