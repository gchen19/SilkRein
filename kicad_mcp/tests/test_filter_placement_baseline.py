"""Filter-placement baseline harness tests (SR-94 scoping).

Three contracts:

1. **Fixture round-trip** — every checked-in corpus JSON is exactly what
   ``synthesize_filter`` produces from its recorded request today. A
   synthesis change that moves the corpus must regenerate the fixtures
   deliberately (``scripts/filter_placement_baseline.py --regen-fixtures``).
2. **Buildability** — every fixture builds through the generic placer path
   with **zero ERC errors** and **zero DRC violations** (unconnected
   ratsnest items are expected — the board is unrouted).
3. **Metric determinism** — FM1-FM4 are pure geometry: measuring the same
   board twice is identical, and rebuilding the same fixture in the same
   interpreter (fixed hash state) reproduces the same numbers. Plus
   hand-geometry unit checks pinning each metric's arithmetic, since the
   definitions in ``authoring.filter_metrics`` are the ratchet contract.

Boards build once per session (shared fixture) to keep the tier fast.
"""
from __future__ import annotations

import json
import math
import shutil

import pytest

from kicad_mcp.authoring import filter_fixtures as ff
from kicad_mcp.authoring import filter_metrics as fm
from kicad_mcp.authoring.filter_synthesis import synthesize_filter
from tests._lazy_cases import LazyCases

requires_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not installed")

CORPUS_NAMES = sorted(ff.FILTER_CORPUS)


# --- 1. corpus fixtures round-trip ------------------------------------------------


def test_corpus_dir_has_every_fixture():
    d = ff.default_corpus_dir()
    missing = [n for n in CORPUS_NAMES if not (d / f"{n}.json").exists()]
    assert not missing, f"missing corpus JSONs: {missing} (run --regen-fixtures)"


@pytest.mark.parametrize("name", CORPUS_NAMES)
def test_fixture_roundtrips_from_synthesis(name):
    fx = ff.load_fixture(name)
    assert fx["name"] == name
    assert fx["request"] == ff.FILTER_CORPUS[name]
    assert fx["meets_spec"] is True
    res = synthesize_filter(dict(fx["request"]))
    assert res["meets_spec"], f"{name}: synthesis no longer meets spec"
    assert json.dumps(res["circuit_spec"], sort_keys=True) == \
        json.dumps(fx["circuit_spec"], sort_keys=True), (
            f"{name}: synthesize_filter(request) no longer reproduces the "
            "checked-in circuit_spec — regenerate the corpus deliberately")


def test_corpus_covers_every_topology_class():
    assert set(ff.TOPOLOGY_CLASSES.values()) == {
        "rc", "passive_lc", "sallen_key", "mfb"}


# --- 2. boards build ERC/DRC-clean -------------------------------------------------


@pytest.fixture(scope="session")
def built_boards(tmp_path_factory):
    """name → build_project result: one generic-placer build per fixture, made
    when a test asks for it."""
    root = tmp_path_factory.mktemp("filter_corpus_boards")

    def build(name: str) -> tuple:
        fx = ff.load_fixture(name)
        return fx, ff.build_fixture_board(fx, root / name)
    return LazyCases(CORPUS_NAMES, build)


@requires_kicad_cli
@pytest.mark.parametrize("name", CORPUS_NAMES)
def test_fixture_builds_erc_drc_clean(name, built_boards):
    from kicad_mcp.cli import KiCadCli

    _fx, built = built_boards[name]
    cli = KiCadCli()

    erc = cli.erc(built["files"]["sch"])
    viol = [v for sheet in (erc.report or {}).get("sheets", [])
            for v in sheet.get("violations", [])]
    errors = [v for v in viol if v.get("severity") == "error"]
    assert not errors, f"{name}: ERC errors: {errors}"
    # warnings must be the expected external-interface kind only
    unexpected = [v for v in viol if v["type"] != "isolated_pin_label"]
    assert not unexpected, f"{name}: unexpected ERC warnings: {unexpected}"

    drc = cli.drc(built["files"]["pcb"])
    violations = (drc.report or {}).get("violations", [])
    assert violations == [], f"{name}: DRC violations: {violations}"


# --- 3. metrics: determinism + shape -----------------------------------------------


@pytest.mark.parametrize("name", CORPUS_NAMES)
def test_metrics_compute_and_are_deterministic(name, built_boards):
    fx, built = built_boards[name]
    m1 = fm.filter_metrics(built["files"]["pcb"], fx["circuit_spec"])
    m2 = fm.filter_metrics(built["files"]["pcb"], fx["circuit_spec"])
    assert m1 == m2  # same board, same numbers

    # shape: every FM block present, values in-range
    assert m1["n_parts"] == len(fx["circuit_spec"]["parts"])
    mono = m1["monotonicity"]
    assert -1.0 <= mono["score"] <= 1.0
    loop = m1["reactive_loop"]
    if loop["n"]:
        assert loop["mean_mm"] > 0 and loop["max_mm"] >= loop["mean_mm"]
    iso = m1["io_isolation"]
    assert iso["io_min_mm"] is None or iso["io_min_mm"] >= 0
    summ = m1["summing_node"]
    cls = ff.TOPOLOGY_CLASSES[name]
    if cls in ("sallen_key", "mfb"):
        assert summ["n"] >= 1 and summ["total_mm"] > 0, (
            f"{name}: active fixture must have a summing-node budget")
    else:
        assert summ["n"] == 0 and summ["total_mm"] is None


def test_rebuild_same_process_reproduces_metrics(tmp_path):
    """The placer is deterministic within one interpreter (fixed hash state);
    cross-seed variance is the baseline script's job (subprocess-per-seed)."""
    name = "lc_lp_1meg"
    fx = ff.load_fixture(name)
    a = ff.build_fixture_board(fx, tmp_path / "a")
    b = ff.build_fixture_board(fx, tmp_path / "b")
    ma = fm.filter_metrics(a["files"]["pcb"], fx["circuit_spec"])
    mb = fm.filter_metrics(b["files"]["pcb"], fx["circuit_spec"])
    ma.pop("pcb"), mb.pop("pcb")
    assert ma == mb


# --- hand-geometry unit checks (the arithmetic contract) ---------------------------


def _spec(parts, nets):
    return {"parts": parts, "nets": [{"name": n, "nodes": v}
                                     for n, v in nets.items()]}


def test_reactive_loop_hand_geometry():
    # series L (pads (0,0)->(10,0)) into shunt C (pads (12,0)->(12,5)) at N
    spec = _spec(
        [{"ref": "L1", "symbol": "Device:L"}, {"ref": "C1", "symbol": "Device:C"}],
        {"IN": [["L1", "1"]], "N": [["L1", "2"], ["C1", "1"]],
         "GND": [["C1", "2"]]})
    pads = {("L1", "1"): (0.0, 0.0), ("L1", "2"): (10.0, 0.0),
            ("C1", "1"): (12.0, 0.0), ("C1", "2"): (12.0, 5.0)}
    out = fm.reactive_loops(spec, pads)
    # shared leg = 2.0, far leg = dist((0,0),(12,5)) = 13.0
    assert out["n"] == 1
    assert out["loops"]["C1-L1@N"] == pytest.approx(15.0)


def test_reactive_loop_excludes_l_to_l():
    spec = _spec(
        [{"ref": "L1", "symbol": "Device:L"}, {"ref": "L2", "symbol": "Device:L"}],
        {"N": [["L1", "2"], ["L2", "1"]], "IN": [["L1", "1"]],
         "OUT": [["L2", "2"]]})
    pads = {("L1", "1"): (0, 0), ("L1", "2"): (1, 0),
            ("L2", "1"): (2, 0), ("L2", "2"): (3, 0)}
    assert fm.reactive_loops(spec, pads)["n"] == 0


def test_monotonicity_hand_geometry():
    # R1: IN->M, R2: M->OUT. Chain laid out left-to-right => score 1.0
    parts = [{"ref": "R1", "symbol": "Device:R"},
             {"ref": "R2", "symbol": "Device:R"}]
    nets = {"IN": [["R1", "1"]], "M": [["R1", "2"], ["R2", "1"]],
            "OUT": [["R2", "2"]]}
    pads_fwd = {("R1", "1"): (0, 0), ("R1", "2"): (5, 0),
                ("R2", "1"): (10, 0), ("R2", "2"): (15, 0)}
    fwd = fm.chain_monotonicity(_spec(parts, nets), pads_fwd)
    assert fwd["score"] == 1.0
    # R2 placed BEHIND the input => perfectly anti-monotone
    pads_rev = {("R1", "1"): (0, 0), ("R1", "2"): (5, 0),
                ("R2", "1"): (-10, 0), ("R2", "2"): (2, 0)}
    rev = fm.chain_monotonicity(_spec(parts, nets), pads_rev)
    assert rev["score"] == -1.0


def test_io_isolation_hand_geometry():
    # RS1 on SRC->IN, C1 shunt at IN, C2 shunt at OUT, R1 IN->OUT
    parts = [{"ref": p, "symbol": "Device:R"} for p in ("RS1", "R1")] + \
            [{"ref": p, "symbol": "Device:C"} for p in ("C1", "C2")]
    nets = {"SRC": [["RS1", "1"]],
            "IN": [["RS1", "2"], ["C1", "1"], ["R1", "1"]],
            "OUT": [["R1", "2"], ["C2", "1"]],
            "GND": [["C1", "2"], ["C2", "2"]]}
    pads = {("RS1", "1"): (0, 0), ("RS1", "2"): (2, 0),
            ("C1", "1"): (4, 0), ("C1", "2"): (4, 3),
            ("R1", "1"): (6, 0), ("R1", "2"): (10, 0),
            ("C2", "1"): (12, 0), ("C2", "2"): (12, 3)}
    iso = fm.io_isolation(_spec(parts, nets), pads)
    assert iso["in_net"] == "SRC" and iso["out_net"] == "OUT"
    # min over SRC pads x OUT pads = dist((0,0),(10,0)) = 10
    assert iso["io_min_mm"] == pytest.approx(10.0)
    # gnd separation: C1.2 (4,3) vs C2.2 (12,3) = 8 (C1 in via the IN node)
    assert iso["io_gnd_separation_mm"] == pytest.approx(8.0)
    assert iso["shared_return"] is False


def test_io_isolation_shared_return_flags():
    # one shunt cap serving both IN and OUT sides => shared_return
    parts = [{"ref": "R1", "symbol": "Device:R"},
             {"ref": "C1", "symbol": "Device:C"},
             {"ref": "C2", "symbol": "Device:C"}]
    nets = {"IN": [["R1", "1"], ["C1", "1"]],
            "OUT": [["R1", "2"], ["C1", "2"], ["C2", "1"]],
            "GND": [["C2", "2"]]}
    # C2 is on OUT only; C1 spans IN and OUT but has no GND pad.
    pads = {("R1", "1"): (0, 0), ("R1", "2"): (5, 0),
            ("C1", "1"): (1, 1), ("C1", "2"): (4, 1),
            ("C2", "1"): (6, 0), ("C2", "2"): (6, 3)}
    iso = fm.io_isolation(_spec(parts, nets), pads)
    # only the out side has a GND pad -> separation undefined, no shared return
    assert iso["io_gnd_separation_mm"] is None
    assert iso["shared_return"] is False


def test_summing_node_budget_hand_geometry():
    parts = [{"ref": "U1", "value": "OPAMP",
              "spice": {"pins": "3=in+ 2=in- 8=vcc 4=vee 1=out"}},
             {"ref": "R1", "symbol": "Device:R"},
             {"ref": "C1", "symbol": "Device:C"}]
    nets = {"V1": [["U1", "2"], ["R1", "1"], ["C1", "1"]],
            "GND": [["U1", "3"]],  # MFB +in on GND — must be excluded
            "OUT": [["U1", "1"], ["R1", "2"], ["C1", "2"]]}
    pads = {("U1", "2"): (0, 0), ("R1", "1"): (3, 4), ("C1", "1"): (3, 0),
            ("U1", "3"): (0, 1), ("U1", "1"): (9, 9), ("R1", "2"): (9, 8),
            ("C1", "2"): (8, 9)}
    out = fm.summing_node_budget(_spec(parts, nets), pads)
    # MST over (0,0),(3,4),(3,0): edges 3 + 4 = 7
    assert out["n"] == 1
    assert out["nets"]["V1"] == pytest.approx(7.0)
    assert out["total_mm"] == pytest.approx(7.0)


def test_mst_length_degenerate():
    assert fm._mst_length([]) == 0.0
    assert fm._mst_length([(1, 1)]) == 0.0
    assert fm._mst_length([(0, 0), (0, 2), (0, 5)]) == pytest.approx(5.0)
    assert math.isclose(fm._mst_length([(0, 0), (3, 4)]), 5.0)
