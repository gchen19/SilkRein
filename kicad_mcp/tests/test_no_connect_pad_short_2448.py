"""SR-2448 — a no-connect pad touching another part's pad is labelled what KiCad
DRC reports on the board that ships.

``placement_collisions`` called that touch ``pads_clearance`` (KiCad:
``clearance``). That is KiCad's verdict only while the pad stays on net 0 — a
``build_pcb`` / ``place_board`` board. A ``build_project`` board names each
no-connect pad ``unconnected-(REF-PIN-PadN)`` in the SR-1797 / SR-1969 parity sync,
AFTER the placement verdict is taken, and KiCad treats that name as a net: the
same touch is ``shorting_items``. ``build_project`` now hands the predicted names
(:func:`spec_schematic_identity.identity_from_spec`) to the verdict, so the label
is ``pads_short`` there — and, like any short of movable parts inside a requested
outline (SR-1914), it fails the build.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

import kicad_mcp.tools.authoring as tools_authoring
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.outline_fit import placement_collisions, with_no_connect_nets
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from tests._pads_only_footprint import PADS_ONLY_0603_KEY, pads_only_library_0603

# SR-2085: a ``pads_clearance`` verdict needs a footprint KiCad cannot compare a
# courtyard on — the catalog ``"0603"`` carries one now, and the same touch is a
# ``courtyards_overlap`` there. A library pass-through with the 0603 lands and
# no courtyard keeps the SR-2448 label tests on the path they are about.
_PAD_ONLY = PADS_ONLY_0603_KEY

_SHIFTED = {"C1": (10.0, 10.0), "C2": (8.4, 10.0)}     # C2 pad 2 lands on C1 pad 1
_C2_PAD2_NC = [{"name": "A", "nodes": [["C1", "1"], ["C2", "1"]]},
               {"name": "B", "nodes": [["C1", "2"]]}]
_SIX = [f"C{i}" for i in range(1, 7)]


@pytest.fixture(scope="module", autouse=True)
def _pads_only_footprint(tmp_path_factory):
    with pads_only_library_0603(tmp_path_factory.mktemp("pads_only_2448")):
        yield


def _fn(tool):
    return tool.fn if hasattr(tool, "fn") else tool


def _spec(poses, nets, size=(20, 30), footprint="0603") -> dict:
    return {"board": {"layers": 2, "size_mm": list(size)},
            "parts": [{"ref": r, "value": "100n", "footprint": footprint} for r in poses],
            "nets": nets}


def _locked(out_dir, name, poses) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{name}.constraints.json").write_text(json.dumps({"version": 1, "fixed": [
        {"ref": r, "x_mm": x, "y_mm": y, "lock": True} for r, (x, y) in poses.items()]}))


def _kicad(board_score, key) -> dict:
    return {"/".join(v["refs"]): v.get("kicad")
            for v in board_score["violations"][key] if "overlap" in v["kind"]}


def _drc_errors(pcb) -> set:
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    out = pcb.with_suffix(".drc.json")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], capture_output=True, check=False)
    return {v["type"] for v in json.loads(out.read_text()).get("violations", [])
            if v["severity"] == "error"}


def _build_project(spec, out_dir, **kw) -> dict:
    return _fn(tools_authoring.build_project)(spec, str(out_dir), "p", place_board=True, **kw)


# ── the helper ───────────────────────────────────────────────────────────────

def test_no_names_leave_the_nets_as_given():
    nets = parse_spec(_spec(_SHIFTED, _C2_PAD2_NC)).nets
    assert with_no_connect_nets(nets, None) == list(nets)
    assert with_no_connect_nets(nets, {}) == list(nets)


def test_each_named_pad_on_no_net_becomes_a_net_of_its_own():
    nets = parse_spec(_spec(_SHIFTED, _C2_PAD2_NC)).nets
    got = with_no_connect_nets(nets, {("C2", "2"): "unconnected-(C2-Pad2)",
                                      ("C1", "1"): "would-rename-a-netted-pad"})
    extra = got[len(nets):]
    assert [(n.name, n.nodes) for n in extra] == [("unconnected-(C2-Pad2)", [("C2", "2")])]


def test_the_label_follows_the_nets_the_board_will_carry():
    c = parse_spec(_spec(_SHIFTED, _C2_PAD2_NC, footprint=_PAD_ONLY))
    for p in c.parts:
        p.pcb_at_mm = _SHIFTED[p.ref]
    bare = placement_collisions(c.parts, c.nets, [["C1", "C2"]])
    named = placement_collisions(
        c.parts, with_no_connect_nets(c.nets, {("C2", "2"): "unconnected-(C2-Pad2)"}),
        [["C1", "C2"]])
    assert [(h["kind"], h["pads"]) for h in bare] == [("pads_clearance", [["1", "2"]])]
    assert [(h["kind"], h["pads"]) for h in named] == [("pads_short", [["1", "2"]])]


# ── the label is KiCad's, on each board ──────────────────────────────────────

@pytest.mark.parametrize("schematic", [False, True], ids=["board_only", "full"])
def test_build_project_labels_the_touch_as_the_short_kicad_reports(tmp_path, schematic):
    out = tmp_path / "p"
    _locked(out, "p", _SHIFTED)
    res = _build_project(_spec(_SHIFTED, _C2_PAD2_NC), out, schematic=schematic)
    p = res["placement"]
    assert p["legal"] is False
    assert p["locked_collisions"] == [
        {"refs": ["C1", "C2"], "kind": "pads_short", "pads": [["1", "2"]]}]
    assert _kicad(p["board_score"], "constraint_violations") == {"C1/C2": "pads_short"}
    # the pad really is renamed on the board that ships …
    assert '"unconnected-(C2-Pad2)"' in (out / "p.kicad_pcb").read_text()
    # … and KiCad calls the touch a short, not a clearance error.
    errors = _drc_errors(out / "p.kicad_pcb")
    assert "shorting_items" in errors and "clearance" not in errors


def test_build_pcb_still_labels_it_clearance_as_kicad_reports_there(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _locked(tmp_path, "b", _SHIFTED)
    res = build_pcb(_spec(_SHIFTED, _C2_PAD2_NC, footprint=_PAD_ONLY), pcb, place_board=True)
    assert [h["kind"] for h in res["placement"]["locked_collisions"]] == ["pads_clearance"]
    errors = _drc_errors(pcb)
    assert "clearance" in errors and "shorting_items" not in errors


def test_build_pcb_with_the_catalog_family_is_a_courtyard_overlap(tmp_path):
    """SR-2085: the same board with the catalog ``"0603"``. KiCad reports the
    unconnected pad as ``clearance`` as before — and the two courtyards."""
    pcb = tmp_path / "b.kicad_pcb"
    _locked(tmp_path, "b", _SHIFTED)
    res = build_pcb(_spec(_SHIFTED, _C2_PAD2_NC), pcb, place_board=True)
    assert [h["kind"] for h in res["placement"]["locked_collisions"]] == ["courtyards_overlap"]
    errors = _drc_errors(pcb)
    assert {"clearance", "courtyards_overlap"} <= errors and "shorting_items" not in errors


# ── the user-visible change: a movable pair of this kind fails the build ─────

def _six_stacked(size=(5, 3), footprint="0603") -> dict:
    """Six 0603s in a 5 x 3 mm outline: the legalizer stacks them. Pad 1
    of each is on net A, pad 2 on none — every overlap is pad 2 on pad 2."""
    return {"board": {"layers": 2, "size_mm": list(size)},
            "parts": [{"ref": r, "value": "100n", "footprint": footprint} for r in _SIX],
            "nets": [{"name": "A", "nodes": [[r, "1"] for r in _SIX]}]}


def test_movable_no_connect_pads_stacked_in_the_outline_fail_build_project(tmp_path):
    res = _build_project(_six_stacked(), tmp_path / "p", schematic=False)
    hits = res["outline_fit"]["placement_collisions"]
    assert hits and {h["kind"] for h in hits} == {"pads_short"}
    assert res["outline_fit"]["severity"] == "error" and res["ok"] is False
    labels = set(_kicad(res["placement"]["board_score"], "courtyard_overlaps").values())
    assert "pads_clearance" not in labels and "pads_short" in labels


def test_the_same_stack_from_build_pcb_stays_a_warning(tmp_path):
    """Courtyard-less footprints: an unconnected pad on a pad is KiCad's
    ``clearance`` on a ``build_pcb`` board, which does not fail a build."""
    res = build_pcb(_six_stacked(footprint=_PAD_ONLY), tmp_path / "b.kicad_pcb",
                    place_board=True)
    assert res["outline_fit"]["placement_collisions"] == []
    assert res["outline_fit"]["severity"] == "warning"
    labels = set(_kicad(res["placement"]["board_score"], "courtyard_overlaps").values())
    assert "pads_short" not in labels


def test_the_same_stack_of_catalog_parts_fails_build_pcb_on_its_courtyards(tmp_path):
    """SR-2085: six catalog 0603s stacked in a 5 x 3 mm outline overlap their
    courtyards — a build-fatal kind, on ``build_pcb`` as on ``build_project``."""
    res = build_pcb(_six_stacked(), tmp_path / "b.kicad_pcb", place_board=True)
    hits = res["outline_fit"]["placement_collisions"]
    assert hits and {h["kind"] for h in hits} == {"courtyards_overlap"}
    assert res["outline_fit"]["severity"] == "error" and res["ok"] is False
    assert "courtyards_overlap" in _drc_errors(tmp_path / "b.kicad_pcb")
