"""SR-3424 — the default single return via is checked against the neighbouring pads.

``build_project(return_vias=True)`` puts one 0.6 mm GND via at the centre of each
``gnd_stitch`` companion's ground pad. For the default one-via-per-cap case the
stamp passed ``cli=None`` and ``generate_return_vias`` filtered only under
``if cli and vias:``, so that via was checked against nothing. On a small chip
package the cap's OTHER pad is close: an 0201 leaves 0.11 mm from the ring to it
(under the 0.127 mm board clearance) and an 01005 leaves 0.0 mm — copper contact
between GND and the rail the cap decouples.

The via now goes through ``_guard_candidate_vias`` like the wide-net and sense
vias (SR-3419): refused, never shrunk, and reported in
``layout_recipes["return_vias_declined"]`` plus a warning. Where every via has
room the emitted board is byte-identical.

The fixture is the TPS61235 boost of ``test_return_vias`` with three of its
ground-stitched caps swapped for smaller packages.
"""
from __future__ import annotations

import copy
import math
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.recipes import bind_recipe, generate_return_vias, library_recipe
from tests import test_return_vias as base
from tests.conftest import seeded_footprints
from tests.test_wide_net_via_ring_3419 import _pad_rects, _ring_gap, _vias

#: C1 0201 → ring 0.11 mm from C1.1; C2 01005 → 0.0 mm from C2.1; C3 0402 →
#: 0.49 mm (clear by a margin); C4 stays 0805 → 1.0 mm.
_SMALL = {"C1": "0201", "C2": "01005", "C3": "0402"}
_REFUSED = {"C1": ("C1.1", "VIN", 0.11), "C2": ("C2.1", "VOUT", 0.0)}
_KEPT = ("C3", "C4")


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A"):
        yield


def _spec(small: bool) -> dict:
    spec = copy.deepcopy(base._SPEC)
    if small:
        for part in spec["parts"]:
            part["footprint"] = _SMALL.get(part["ref"], part["footprint"])
    return spec


def _build(out: Path, *, small: bool, return_vias):
    base._register()
    spec = _spec(small)
    res = build_project(spec, out, project_name="rv", place_board=True,
                        layout_recipes=["tps61235"], return_vias=return_vias)
    circuit = pcb_writer.parse_spec(spec, strict=True)
    bound = bind_recipe(circuit, library_recipe("tps61235"))[0]
    return res, Path(res["files"]["pcb"]), circuit, bound


def _gnd_pad_centres(pcb: Path) -> dict[str, tuple[float, float]]:
    return {r[5].split(".")[0]: ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
            for r in _pad_rects(pcb) if r[5] in {f"C{i}.2" for i in range(1, 5)}}


def _nearest_other_net(pcb: Path, at) -> tuple[float, str]:
    return min((round(_ring_gap(r, at), 4) + 0.0, r[5])
               for r in _pad_rects(pcb) if r[4] != "GND")


def _check_declined(declined, centres):
    assert sorted(r["ref"] for r in declined) == sorted(_REFUSED)
    for rec in declined:
        pad, net, gap = _REFUSED[rec["ref"]]
        assert rec["net"] == "GND" and rec["reason"] == "pad_clearance"
        assert rec["via_size_mm"] == 0.6
        assert math.dist(rec["at_mm"], centres[rec["ref"]]) < 1e-3
        first = rec["conflicts"][0]                    # nearest pad first
        assert (first["pad"], first["net"]) == (pad, net)
        assert first["gap_mm"] == pytest.approx(gap, abs=1e-4)
        assert first["gap_mm"] < rec["clearance_mm"]


@pytest.fixture(scope="module")
def small_bare(tmp_path_factory):
    """The small-cap board with NO return vias on it — what the generator sees."""
    return _build(tmp_path_factory.mktemp("bare"), small=True, return_vias=False)


# -- the default build ---------------------------------------------------------
def test_default_build_refuses_the_vias_that_crowd_the_caps_other_pad(tmp_path):
    res, pcb, _circuit, _bound = _build(tmp_path, small=True, return_vias=True)
    report = res["layout_recipes"]
    centres = _gnd_pad_centres(pcb)
    on_pad = {ref for ref, c in centres.items()
              if any(math.dist(at, c) < 1e-3 for at, _net in _vias(pcb))}

    assert on_pad == set(_KEPT)
    assert report["return_vias_stamped"] == 2
    _check_declined(report["return_vias_declined"], centres)
    # nothing left on the board is closer to another net's pad than the rule
    for ref in _KEPT:
        gap, pad = _nearest_other_net(pcb, centres[ref])
        assert gap >= 0.4, (ref, pad, gap)

    warning = next(w for w in res["warnings"] if w.startswith("return vias:"))
    assert "2 via(s) not placed" in warning
    assert "C1.1" in warning and "C2.1" in warning


def test_board_is_byte_identical_where_every_via_has_room(tmp_path, monkeypatch):
    """The control: 0603 / 0805 caps leave 0.9-1.0 mm. The guarded build must be
    the unguarded one — same vias, same uuids, same file."""
    from silkroute.layout.authoring.recipes import hot_loop_return_vias as RV

    res, pcb, _c, _b = _build(tmp_path / "guarded", small=False, return_vias=True)
    assert res["layout_recipes"]["return_vias_stamped"] == 4
    assert "return_vias_declined" not in res["layout_recipes"]
    assert not [w for w in res["warnings"] if w.startswith("return vias:")]
    centres = _gnd_pad_centres(pcb)
    for ref, c in centres.items():
        gap, pad = _nearest_other_net(pcb, c)
        assert gap >= 0.9, (ref, pad, gap)

    monkeypatch.setattr(RV, "_guard_candidate_vias",
                        lambda _pcb, vias, _cli, **_kw: list(vias))
    _res, ref_pcb, _c, _b = _build(tmp_path / "unguarded", small=False, return_vias=True)
    assert pcb.read_text() == ref_pcb.read_text()


# -- the generator, no oracle and with one -------------------------------------
def test_no_oracle_generator_refuses_and_reports(small_bare):
    _res, pcb, circuit, bound = small_bare
    centres = _gnd_pad_centres(pcb)
    declined: list = []
    vias = generate_return_vias(bound, circuit, pcb, cli=None, declined=declined)

    assert [v.net for v in vias] == ["GND", "GND"]
    assert {ref for ref, c in centres.items()
            if any(math.dist(v.at_mm, c) < 1e-3 for v in vias)} == set(_KEPT)
    _check_declined(declined, centres)
    # the list is optional: the old call shape returns the same vias
    assert [v.at_mm for v in generate_return_vias(bound, circuit, pcb)] == [
        v.at_mm for v in vias]


def test_with_kicad_cli_the_same_vias_are_refused_and_reported(small_bare):
    """With the oracle the geometric half runs first, so the answer is the same
    one — and it is now reported instead of returned as a shorter list."""
    from kicad_mcp.cli import KiCadCli, find_kicad_cli
    if find_kicad_cli() is None:
        pytest.skip("kicad-cli not found — the DRC oracle is unavailable")
    _res, pcb, circuit, bound = small_bare
    centres = _gnd_pad_centres(pcb)
    declined: list = []
    vias = generate_return_vias(bound, circuit, pcb, cli=KiCadCli(), declined=declined)

    assert {ref for ref, c in centres.items()
            if any(math.dist(v.at_mm, c) < 1e-3 for v in vias)} == set(_KEPT)
    _check_declined([r for r in declined if r["reason"] == "pad_clearance"], centres)
    assert len(vias) + len(declined) == 4          # every cap is accounted for


# -- a refused via takes the next candidate the recipe has ---------------------
def test_a_refused_candidate_falls_through_to_the_next_one(monkeypatch):
    """A cap that asked for an array has more candidates than the pad centre.
    When the centre is refused the next clear one is taken; only candidates
    refused before the cap filled are reported."""
    from silkroute.layout.authoring.recipes import hot_loop_return_vias as RV

    refused_at = {(10.0, 10.0), (10.8, 10.0)}

    def guard(_pcb, vias, _cli, *, via_size_mm, declined=None, **_kw):
        for v in vias:
            if v.at_mm in refused_at and declined is not None:
                declined.append({"net": v.net, "at_mm": list(v.at_mm),
                                 "via_size_mm": via_size_mm, "reason": "pad_clearance"})
        return [v for v in vias if v.at_mm not in refused_at]
    monkeypatch.setattr(RV, "_guard_candidate_vias", guard)

    ring = [(10.0, 10.0), (10.8, 10.0), (9.2, 10.0), (10.0, 10.8), (10.0, 9.2)]
    ledger = [("C1", "GND", ring, 2), ("C2", "GND", [(20.0, 20.0)], 1)]
    declined: list = []
    vias = RV._guarded_return_vias(ledger, "unused.kicad_pcb", None, via_size_mm=0.6,
                                   via_drill_mm=0.3, wire_type="fix", declined=declined)
    assert [v.at_mm for v in vias] == [(9.2, 10.0), (10.0, 10.8), (20.0, 20.0)]
    assert [(r["ref"], r["at_mm"]) for r in declined] == [
        ("C1", [10.0, 10.0]), ("C1", [10.8, 10.0])]
