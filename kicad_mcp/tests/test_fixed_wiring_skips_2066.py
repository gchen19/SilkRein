"""SR-2066 — ``stamp_fixed_wiring`` says which copper it did not stamp.

A wire or via whose net the board does not carry is skipped — copper cannot be
put on an unknown net. The skip was silent: the function returned the text (or
the file wrapper its ``changed`` bool) and nothing else, so ``build_project``
reported ``return_vias_stamped: 4`` for a board that got three, and
``autoroute(stamp_fixed=True)`` said nothing at all.

The return types are unchanged (twenty-odd callers read them). What is new:

* ``skipped=[]`` — an out-list on both functions, one record per skipped net;
* a log line on every skip, for the callers that pass nothing;
* ``collect_skipped_nets()`` — the same records for a block of calls, tagged
  with the file each stamped, which is how the build's recipe stamps report
  through ``layout_recipes["fixed_wiring_skipped"]`` + one warning;
* ``autoroute`` files ``fixed_wiring_skipped`` + a warning on its result.

Runs on SR-1905's fixture pair, so both net dialects are covered. No route.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring import recipes as recipes_pkg
from kicad_mcp.autorouter import dsn as dsn_mod
from kicad_mcp.autorouter import fixed_wiring, orchestrator
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.dsn_si import FixedVia
from tests import test_tps25810_genuine as tps25810
from tests.conftest import seeded_footprints

DATA = Path(__file__).parent / "datasets" / "net_dialects_1905"
EMITTED = DATA / "boxed_pad_routed.emitted.kicad_pcb"
KICAD10 = DATA / "boxed_pad_routed.kicad10.kicad_pcb"
PAIR = pytest.mark.parametrize("pcb", [EMITTED, KICAD10], ids=["emitted", "kicad10"])

WIRES = [
    {"net": "BOXED", "layer": "F.Cu", "width_mm": 0.25, "points": [(1, 14), (3, 14)]},
    {"net": "NOT_ON_BOARD", "layer": "F.Cu", "points": [(1, 15), (3, 15), (3, 16)]},
    {"net": "ALSO_ABSENT", "layer": "F.Cu", "points": [(5, 15), (6, 15)]},
]
VIAS = [{"net": "Z", "at_mm": (20, 14)}, {"net": "NOT_ON_BOARD", "at_mm": (21, 14)},
        {"net": None, "at_mm": (22, 14)}]
SKIPPED = [{"net": "NOT_ON_BOARD", "wires": 1, "vias": 1},
           {"net": "ALSO_ABSENT", "wires": 1, "vias": 0},
           {"net": None, "wires": 0, "vias": 1}]


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RVC0020A"):
        yield


@PAIR
def test_the_skipped_nets_come_back_in_the_out_list(pcb, caplog):
    text = pcb.read_text()
    skipped: list = []
    with caplog.at_level(logging.WARNING, logger=fixed_wiring.__name__):
        out = fixed_wiring.stamp_fixed_wiring(text, WIRES, VIAS, skipped=skipped)
    (line,) = [r.getMessage() for r in caplog.records]   # one line per call
    assert skipped == SKIPPED
    # what WAS stamped is exactly what it always was: one segment, one via
    assert out.count("(segment") - text.count("(segment") == 1
    assert out.count("(via") - text.count("(via") == 1
    assert out == fixed_wiring.stamp_fixed_wiring(text, WIRES, VIAS)
    assert "NOT_ON_BOARD (1 wire(s), 1 via(s))" in line and "<no net>" in line


@PAIR
def test_a_caller_that_passes_nothing_still_gets_the_log_line(pcb, caplog):
    with caplog.at_level(logging.WARNING, logger=fixed_wiring.__name__):
        fixed_wiring.stamp_fixed_wiring(pcb.read_text(), [], VIAS[1:2])
    assert ["NOT_ON_BOARD" in r.getMessage() for r in caplog.records] == [True]


@PAIR
def test_nothing_skipped_reports_nothing(pcb, caplog):
    skipped: list = []
    with caplog.at_level(logging.WARNING, logger=fixed_wiring.__name__):
        fixed_wiring.stamp_fixed_wiring(pcb.read_text(), WIRES[:1], VIAS[:1],
                                        skipped=skipped)
    assert skipped == [] and not caplog.records
    assert fixed_wiring.skipped_warning(skipped) is None


@PAIR
def test_the_file_wrapper_keeps_its_bool_and_fills_the_same_list(pcb, tmp_path):
    board = tmp_path / "b.kicad_pcb"
    shutil.copy(pcb, board)
    skipped: list = []
    assert fixed_wiring.stamp_fixed_wiring_file(board, WIRES, VIAS, skipped=skipped) is True
    assert skipped == SKIPPED
    # every item skipped ⇒ unchanged file, ``False`` — and now a reason for it
    before = board.read_text()
    skipped = []
    assert fixed_wiring.stamp_fixed_wiring_file(
        board, [], VIAS[1:2], skipped=skipped) is False
    assert board.read_text() == before
    assert skipped == [{"net": "NOT_ON_BOARD", "wires": 0, "vias": 1}]


@PAIR
def test_collect_skipped_nets_tags_each_record_with_its_board(pcb, tmp_path):
    board, probe = tmp_path / "b.kicad_pcb", tmp_path / "probe.kicad_pcb"
    shutil.copy(pcb, board), shutil.copy(pcb, probe)
    with fixed_wiring.collect_skipped_nets() as records:
        fixed_wiring.stamp_fixed_wiring_file(probe, [], VIAS[1:2])      # a DRC probe
        fixed_wiring.stamp_fixed_wiring_file(probe, [], VIAS[1:2])
        fixed_wiring.stamp_fixed_wiring_file(board, WIRES[1:2], [])
        fixed_wiring.stamp_fixed_wiring_file(board, [], VIAS[1:2])
        fixed_wiring.stamp_fixed_wiring_file(board, WIRES[:1], VIAS[:1])  # all stamped
    assert len(records) == 4 and {r["pcb"] for r in records} == {str(board), str(probe)}
    assert fixed_wiring.skipped_on(records, board) == [
        {"net": "NOT_ON_BOARD", "wires": 1, "vias": 1}]
    assert fixed_wiring.skipped_on(records, probe) == [
        {"net": "NOT_ON_BOARD", "wires": 0, "vias": 2}]
    # the block is closed: a later call files nothing into it
    fixed_wiring.stamp_fixed_wiring_file(board, [], VIAS[1:2])
    assert len(records) == 4


# --- build_project: the recipe stamps ----------------------------------------------

def _build(tmp_path):
    tps25810._register()
    return build_project(tps25810._spec(), tmp_path / "p", project_name="t",
                         place_board=True, layout_recipes=["tps25810"],
                         extra_lib_symbols=tps25810.LIB_SYMBOLS)


def test_a_build_that_skips_nothing_has_no_new_key_and_no_new_warning(tmp_path):
    res = _build(tmp_path)
    assert res["layout_recipes"]["return_vias_stamped"] == 3
    assert "fixed_wiring_skipped" not in res["layout_recipes"]
    assert not [w for w in res["warnings"] if "NOT stamped" in w]


def test_a_recipe_stamp_on_a_net_the_board_lacks_is_reported_by_the_build(
        tmp_path, monkeypatch):
    """One generated return via names a net the board does not carry. The count
    says four were stamped; the board gets three; the build now says so."""
    real = recipes_pkg.generate_return_vias

    def with_a_stray(bound, circuit, pcb_path, **kw):
        return [*real(bound, circuit, pcb_path, **kw),
                FixedVia(net="NOT_ON_BOARD", at_mm=(1.0, 1.0))]

    monkeypatch.setattr(recipes_pkg, "generate_return_vias", with_a_stray)
    res = _build(tmp_path)
    assert res["layout_recipes"]["return_vias_stamped"] == 4
    assert Path(res["files"]["pcb"]).read_text().count("(locked yes)") == 3
    assert res["layout_recipes"]["fixed_wiring_skipped"] == [
        {"net": "NOT_ON_BOARD", "wires": 0, "vias": 1}]
    (warn,) = [w for w in res["warnings"] if "NOT stamped" in w]
    assert warn.startswith("recipe stamp NOT stamped") and "NOT_ON_BOARD" in warn


# --- autoroute(stamp_fixed=True) ---------------------------------------------------

class _StubBackend:
    """Routes nothing — no Freerouting run."""
    name = "stub"

    def available(self):
        return True, None

    def route(self, dsn_path, out_dir, options=None, timeout_s=600.0):
        ses = Path(out_dir) / (Path(dsn_path).stem + ".ses")
        ses.write_text("(session stub)\n")
        return AutorouterResult(ok=True, backend=self.name, ses_path=ses, log="", stats={})


@pytest.fixture
def no_ses_import(monkeypatch):
    monkeypatch.setattr(dsn_mod, "import_ses",
                        lambda pcb_in, ses, pcb_out=None: {"ok": True})


def _autoroute(tmp_path, vias):
    board = tmp_path / "b.kicad_pcb"
    shutil.copy(EMITTED, board)
    return orchestrator.autoroute(board, _StubBackend(), verify=False,
                                  out_pcb=tmp_path / "out.kicad_pcb",
                                  fixed_vias=vias, stamp_fixed=True)


def test_autoroute_reports_fixed_copper_it_could_not_stamp(tmp_path, no_ses_import):
    r = _autoroute(tmp_path, [FixedVia(net="Z", at_mm=(20.0, 14.5)),
                              FixedVia(net="NOT_ON_BOARD", at_mm=(21.0, 14.5))])
    assert r["ok"] is True
    assert r["fixed_wiring_skipped"] == [{"net": "NOT_ON_BOARD", "wires": 0, "vias": 1}]
    assert [w for w in r["warnings"] if "NOT_ON_BOARD" in w and "NOT stamped" in w]


def test_autoroute_adds_nothing_when_every_fixed_item_lands(tmp_path, no_ses_import):
    r = _autoroute(tmp_path, [FixedVia(net="Z", at_mm=(20.0, 14.5))])
    assert r["ok"] is True and "fixed_wiring_skipped" not in r
    assert not [w for w in r.get("warnings", []) if "NOT stamped" in w]
