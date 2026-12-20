"""#264 — ``ipc_add_via`` says when KiCad holds the new via on another net.

A fake board (real kipy vias) whose text is a real ``.kicad_pcb``, checked by the
real kicad-cli. Only the connection, the commit and the DRC are faked; nothing here
has run against a live KiCad.
"""
from __future__ import annotations

import re
import shutil

import pytest

pytest.importorskip("kipy")

from silkroute.core import ipc
from silkroute.core.cli import KiCadCli

from tests.test_ipc_add_via_size_247 import FakeBoard
from tests.test_via_net_check_264 import GND_BACK, _board, _in_foreign_fill, _on_foreign_track, _via

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


class LiveBoard(FakeBoard):
    """A board whose ``get_as_string`` is the file at ``path``."""

    def __init__(self, path):
        super().__init__([], copper=("F_Cu", "B_Cu"))
        self.text = path.read_text()

    def get_as_string(self):
        return self.text

    def begin_commit(self):
        return object()

    def push_commit(self, commit, message=""):
        pass

    def drop_commit(self, commit):
        pass

    def remove_items(self, via):
        self.vias = [v for v in self.vias if v.id.value != via.id.value]


@pytest.fixture
def live(monkeypatch):
    def _open(path) -> LiveBoard:
        board = LiveBoard(path)
        monkeypatch.setattr(ipc, "_connect_board", lambda: (board, None))
        monkeypatch.setattr(ipc, "_snapshot_and_drc", lambda *a, **k: {"violations": []})
        return board

    yield _open
    ipc.rollback_batch()


def _add(x=10.0, y=10.0, **kw) -> dict:
    return ipc.add_via("GND", "F.Cu", "B.Cu", x, y, **kw)


def _relabelled(path):
    """What KiCad's text says once it has moved the via: OTHER, not GND."""
    text, n = re.subn(r"(\(via .*?)\(net 2\)", r"\1(net 3)", _in_foreign_fill(path).read_text())
    assert n == 1
    path.write_text(text)
    return path


@needs_cli
@pytest.mark.parametrize("make, found", [
    (_in_foreign_fill, "renetted"), (_relabelled, "renetted"), (_on_foreign_track, "contacts")])
def test_a_via_that_lands_on_another_net_is_an_error(live, tmp_path, make, found):
    live(make(tmp_path / "b.kicad_pcb"))
    res = _add()
    assert (res["ok"], res["error"]) == (False, "via_net_changed"), res
    assert [r["net"] for r in res["via_net_check"][found]] == ["GND"]
    assert res["created_count"] == 1, "the via is on the board: the result still says so"


@needs_cli
def test_a_via_kicad_leaves_alone_is_ok(live, tmp_path):
    live(_board(tmp_path / "b.kicad_pcb", [_via(10, 10, 2)], pours=GND_BACK))
    res = _add()
    assert res["ok"] and res["via_net_check"]["checked"] and "error" not in res, res


@needs_cli
def test_a_batch_is_checked_once_at_its_end(live, tmp_path):
    live(_in_foreign_fill(tmp_path / "b.kicad_pcb"))
    assert ipc.begin_batch()["ok"]
    staged = _add(batched=True)
    assert staged["ok"] and "via_net_check" not in staged
    res = ipc.end_batch()
    assert (res["ok"], res["error"]) == (False, "via_net_changed"), res
    assert res["operation_count"] == 1 and not ipc.batch_status()["active"]


def test_a_via_deleted_in_its_own_batch_is_not_missing(live, tmp_path):
    live(_board(tmp_path / "b.kicad_pcb", [], pours=GND_BACK))
    ipc.begin_batch()
    via_id = _add(batched=True)["created"][0]["id"]
    assert ipc.delete_via(via_id, batched=True)["ok"]
    res = ipc.end_batch()
    assert res["ok"] and "via_net_check" not in res, res


def test_run_drc_false_says_the_check_was_skipped(live, tmp_path):
    live(_in_foreign_fill(tmp_path / "b.kicad_pcb"))
    res = _add(run_drc=False)
    assert res["ok"] and res["via_net_check"]["skipped"] is True
    assert not any("not checked" in w for w in res.get("warnings", []))


def test_a_check_that_could_not_run_is_a_warning_not_a_pass(live, tmp_path, monkeypatch):
    live(_in_foreign_fill(tmp_path / "b.kicad_pcb"))

    def missing(self, pcb):
        msg = "kicad-cli"
        raise FileNotFoundError(msg)

    monkeypatch.setattr(KiCadCli, "resave_board", missing)
    res = _add()
    assert res["via_net_check"]["checked"] is False
    assert any("were not checked" in w for w in res["warnings"]), res
