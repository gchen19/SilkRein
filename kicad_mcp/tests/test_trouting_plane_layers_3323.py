"""SR-3323 — Trouting is told the board's plane layers, and ``best`` vetoes an arm
that splits a plane.

Trouting's ``--plane-cost`` prices ITS plane layers: one per poured net, the
lowest layer within 10 % of the net's biggest pour. On solar_charger that is
``B.Cu`` (GND pours every layer), so ~950 mm of signal went into In1/In2 and
the bottom layer was the one priced. The adapter now launches Trouting through
``trouting_planes_shim.py``, which replaces that guess with
``detect_plane_layers``'s.

Hermetic: the "Trouting" here is a fake ``trouting`` package in ``tmp_path``
with the two names the shim touches (``board.Board.find_planes`` and
``cli.main``); the real runs are ``design/router_bench/2026-12-07-3323-*.md``.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from silkroute.route.autorouter import engines, external
from silkroute.route.autorouter import trouting_planes_shim as shim

BOARD_4L = """(kicad_pcb
\t(version 20241229)
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(4 "In1.Cu" power)
\t\t(6 "In2.Cu" signal)
\t\t(2 "B.Cu" signal)
\t)
\t(net 0 "")
\t(net 1 "GND")
)
"""
BOARD_2L = BOARD_4L.replace('\t\t(4 "In1.Cu" power)\n\t\t(6 "In2.Cu" signal)\n', "")

# A fake Trouting: find_planes picks B.Cu (what the real one did on solar_charger),
# and main() reports the plane layers a Board ends up with — in this process, in
# a forked child and in a spawned one — plus the argv it was handed.
FAKE_BOARD = '''
LAYERS = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]

class Board:
    def __init__(self):
        self.layers = list(LAYERS)
        self.li = {n: i for i, n in enumerate(self.layers)}
        self.find_planes()

    def find_planes(self):
        self.plane_layers = {3}

def planes():
    b = Board()
    return sorted(b.layers[l] for l in b.plane_layers)
'''
FAKE_CLI = '''
import json, multiprocessing as mp, os, sys
from trouting.board import planes

def main(argv=None):
    out = {"argv": argv, "here": planes()}
    if hasattr(os, "fork"):
        with mp.get_context("fork").Pool(1) as p:
            out["fork"] = p.apply(planes)
    if os.environ.get("FAKE_SPAWN"):
        with mp.get_context("spawn").Pool(1) as p:
            out["spawn"] = p.apply(planes)
    print("RESULT " + json.dumps(out), flush=True)
'''
FAKE_ENTRY = "import sys\nsys.exit('the shim must not run trouting.py itself')\n"


def _fake_trouting(tmp_path: Path, *, with_find_planes: bool = True) -> Path:
    pkg = tmp_path / "fake_trouting" / "trouting"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    board = FAKE_BOARD if with_find_planes else FAKE_BOARD.replace(
        "    def find_planes(self):", "    def other(self):").replace(
        "        self.find_planes()", "        self.plane_layers = {3}")
    (pkg / "board.py").write_text(board)
    (pkg / "cli.py").write_text(FAKE_CLI)
    entry = pkg.parent / "trouting.py"
    entry.write_text(FAKE_ENTRY)
    return entry


def _run_shim(entry: Path, *args: str, env: dict | None = None) -> tuple[int, str, dict | None]:
    import os
    p = subprocess.run([sys.executable, str(external.TROUTING_SHIM), str(entry), *args],
                       capture_output=True, text=True, timeout=120,
                       env={**os.environ, **(env or {})}, check=False)
    line = next((ln for ln in p.stdout.splitlines() if ln.startswith("RESULT ")), None)
    return p.returncode, p.stdout + p.stderr, json.loads(line[7:]) if line else None


# ------------------------------------------------------------------ the shim

def test_split_argv_takes_the_flag_and_its_value_out():
    assert shim.split_argv(["b.kicad_pcb", shim.FLAG, "In1.Cu,In2.Cu", "-o", "x"]) == (
        ["b.kicad_pcb", "-o", "x"], "In1.Cu,In2.Cu")
    assert shim.split_argv(["b.kicad_pcb", shim.FLAG, "", "-o", "x"]) == (
        ["b.kicad_pcb", "-o", "x"], "")
    assert shim.split_argv(["b.kicad_pcb"]) == (["b.kicad_pcb"], None)


def test_shim_prices_the_named_layers_not_trouting_s_guess(tmp_path):
    """solar_charger: Trouting's own plane layer was B.Cu; the shim makes it
    In1.Cu + In2.Cu, in the router's process and in a forked worker, and hands
    Trouting its argv without the shim's flag."""
    entry = _fake_trouting(tmp_path)
    rc, log, res = _run_shim(entry, shim.FLAG, "In1.Cu,In2.Cu", "b.kicad_pcb", "-o", "o")
    assert rc == 0, log
    assert res["argv"] == ["b.kicad_pcb", "-o", "o"]
    assert res["here"] == ["In1.Cu", "In2.Cu"]
    if "fork" in res:
        assert res["fork"] == ["In1.Cu", "In2.Cu"]
    assert "plane layers ['In1.Cu', 'In2.Cu'] (trouting's own: ['B.Cu'])" in log


def test_shim_reaches_a_spawned_worker(tmp_path):
    """macOS / Windows route their setups in spawned workers, which re-import
    ``__main__``: the shim stays ``__main__`` and re-applies from its env var."""
    entry = _fake_trouting(tmp_path)
    rc, log, res = _run_shim(entry, shim.FLAG, "In1.Cu", "b.kicad_pcb",
                             env={"FAKE_SPAWN": "1"})
    assert rc == 0, log
    assert res["spawn"] == ["In1.Cu"]


def test_an_empty_list_prices_no_layer(tmp_path):
    """A 2-layer board (or ``allow_plane_layer_routing``): no plane layer, so
    Trouting's B.Cu guess no longer takes the bottom routing layer away."""
    entry = _fake_trouting(tmp_path)
    rc, log, res = _run_shim(entry, shim.FLAG, "", "b.kicad_pcb")
    assert rc == 0, log
    assert res["here"] == []


def test_shim_refuses_a_trouting_it_cannot_steer(tmp_path):
    entry = _fake_trouting(tmp_path, with_find_planes=False)
    rc, log, res = _run_shim(entry, shim.FLAG, "In1.Cu", "b.kicad_pcb")
    assert rc == 3 and res is None
    assert "refusing to route" in log


# ------------------------------------------------------------- the adapter

def test_trouting_argv_runs_the_shim_with_the_board_s_plane_layers(tmp_path):
    spec = external.external_spec("trouting")
    assert spec.argv[:5] == ("{python}", "{shim}", "{exe}", shim.FLAG, "{plane_layers}")
    assert spec.argv[spec.argv.index("--plane-cost") + 1] == "1000"
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD_4L)
    got = spec.prepare(pcb, tmp_path, {})
    assert got == {"shim": str(external.TROUTING_SHIM), "plane_layers": "In1.Cu"}
    assert spec.prepare(pcb, tmp_path, {"allow_plane_layer_routing": True})["plane_layers"] == ""
    pcb.write_text(BOARD_2L)
    assert spec.prepare(pcb, tmp_path, {})["plane_layers"] == ""


def test_the_shim_ships_beside_the_adapter():
    assert external.TROUTING_SHIM.is_file()
    assert external.TROUTING_SHIM.parent == Path(external.__file__).parent


def test_a_priced_route_says_so_in_the_plane_report(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD_4L)
    priced = external._plane_report(pcb, pcb, {}, priced=True)
    assert "priced" in priced["unrestricted_reason"]
    assert "not steered" in external._plane_report(pcb, pcb, {})["unrestricted_reason"]


# ------------------------------------------------------------------- best

def _arm(unc, errs, vias, *, plane_sig=0, allow=False):
    return {"ok": True, "unconnected_after": unc, "vias": vias, "track_mm": 10.0,
            "drc_errors_by_type": {"clearance": errs} if errs else {},
            "plane_layers": {"signal_segments_on_plane_layers": plane_sig,
                             "allow_plane_layer_routing": allow}}


def test_best_vetoes_an_arm_that_splits_a_plane():
    """The SR-3297 solar_charger shape: Trouting 0u/0e with 413 signal segments
    in the planes must not beat a clean board, however many vias that has."""
    winner, census = engines.select_best({
        "trouting": _arm(0, 0, 300, plane_sig=413),
        "freerouting": _arm(0, 0, 900)})
    assert winner == "freerouting"
    assert census["trouting"]["plane_veto"] is True
    assert census["freerouting"]["plane_veto"] is False


def test_vetoed_arms_still_compete_on_the_m5_key():
    """Every arm vetoed (plane cut or DRC errors): the M5 order decides, as
    SR-1721 does when every arm has errors."""
    winner, _ = engines.select_best({
        "trouting": _arm(0, 0, 300, plane_sig=5),
        "krt": _arm(14, 81, 316),
        "freerouting": _arm(121, 16, 1)})
    assert winner == "trouting"


def test_opting_in_to_plane_routing_lifts_the_veto():
    winner, census = engines.select_best({
        "trouting": _arm(0, 0, 300, plane_sig=413, allow=True),
        "freerouting": _arm(0, 0, 900, allow=True)})
    assert winner == "trouting" and census["trouting"]["plane_veto"] is False


@pytest.mark.parametrize("plane_layers", [None, {}, {"signal_segments_on_plane_layers": None}])
def test_no_plane_report_is_no_veto(plane_layers):
    res = _arm(0, 0, 1)
    res["plane_layers"] = plane_layers
    assert engines.plane_veto(res) is False
    assert engines.selection_key((0, 0, 1, 1.0), res) == engines.fab_key((0, 0, 1, 1.0))
