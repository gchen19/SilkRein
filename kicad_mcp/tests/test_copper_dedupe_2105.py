"""SR-2105 — routing a board that already carries copper shipped tracks twice.

Freerouting hands the input's wiring back as overlapping polylines and
``pcbnew.ImportSpecctraSES`` lays each shared segment twice (rp2040: 828
items in, 1,174 after the import, 328 shapes twice). ``autoroute`` now keeps
one copy of each before DRC. Hermetic tests of the dedupe, plus the real
SES import of a session Freerouting wrote for a toy that already carried
copper (recorded, not routed live: a Freerouting re-route of a routed toy
sat to the timeout at both clearance margins on two of three tries).
"""
from __future__ import annotations

import collections
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.autorouter.copper_dedupe import _key, dedupe_copper, dedupe_copper_file
from kicad_mcp.autorouter.finish_adoption import _copper_spans, _net_names


def _seg(x1, y1, x2, y2, net, uid, *, width=0.2, layer="F.Cu", locked=False):
    lock = "\n\t\t(locked yes)" if locked else ""
    return (f"\t(segment\n\t\t(start {x1} {y1})\n\t\t(end {x2} {y2})\n\t\t(width {width})"
            f"{lock}\n\t\t(layer \"{layer}\")\n\t\t(net \"{net}\")\n\t\t(uuid \"{uid}\")\n\t)\n")


def _via(x, y, net, uid, *, size=0.6, drill=0.3):
    return (f"\t(via\n\t\t(at {x} {y})\n\t\t(size {size})\n\t\t(drill {drill})\n"
            f"\t\t(layers \"F.Cu\" \"B.Cu\")\n\t\t(net \"{net}\")\n\t\t(uuid \"{uid}\")\n\t)\n")


def _board(*items: str) -> str:
    return ("(kicad_pcb\n\t(version 20241229)\n"
            "\t(footprint \"R\" (at 1 1)\n"
            "\t\t(fp_line (start 0 0) (end 1 0) (layer \"F.SilkS\"))\n\t)\n"
            + "".join(items) + ")\n")


def _uuids(text: str) -> list[str]:
    return [re.search(r'\(uuid "([^"]+)"\)', text[a:b]).group(1) for a, b in _copper_spans(text)]


def test_a_repeated_track_and_via_go_once():
    text = _board(_seg(0, 0, 1, 0, "A", "s1"), _seg(1, 0, 0, 0, "A", "s2"),   # reversed ends
                  _seg(0, 0, 1.0004, 0, "A", "s3"),                           # 0.4 µm off
                  _via(2, 2, "A", "v1"), _via(2, 2, "A", "v2"))
    out, n = dedupe_copper(text)
    assert n == 3
    assert _uuids(out) == ["s1", "v1"]


def test_different_net_width_layer_or_points_are_not_duplicates():
    text = _board(_seg(0, 0, 1, 0, "A", "s1"),
                  _seg(0, 0, 1, 0, "B", "s2"),             # a short: DRC's to report
                  _seg(0, 0, 1, 0, "A", "s3", width=0.3),
                  _seg(0, 0, 1, 0, "A", "s4", layer="B.Cu"),
                  _seg(0, 0, 1, 0.01, "A", "s5"),
                  _via(2, 2, "A", "v1"), _via(2, 2, "A", "v2", drill=0.25))
    out, n = dedupe_copper(text)
    assert n == 0 and out == text


def test_the_locked_copy_is_the_one_kept():
    """KiCad keeps a locked track AND lays the session's copy of it."""
    text = _board(_seg(0, 0, 1, 0, "A", "router"), _seg(0, 0, 1, 0, "A", "user", locked=True))
    out, n = dedupe_copper(text)
    assert n == 1 and _uuids(out) == ["user"]
    assert "(locked yes)" in out


def test_the_rest_of_the_board_survives_byte_for_byte():
    keep = _seg(0, 0, 1, 0, "A", "s1")
    text = _board(keep, _seg(0, 0, 1, 0, "A", "s2"), _via(2, 2, "A", "v1"))
    out, n = dedupe_copper(text)
    assert n == 1
    assert out == _board(keep, _via(2, 2, "A", "v1"))


def test_dedupe_copper_file_writes_only_when_something_repeats(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    clean = _board(_seg(0, 0, 1, 0, "A", "s1"))
    pcb.write_text(clean)
    before = pcb.stat().st_mtime_ns
    assert dedupe_copper_file(pcb) == 0 and pcb.stat().st_mtime_ns == before
    pcb.write_text(_board(_seg(0, 0, 1, 0, "A", "s1"), _seg(0, 0, 1, 0, "A", "s2")))
    assert dedupe_copper_file(pcb) == 1 and pcb.read_text() == clean


def _dupes(text: str) -> int:
    names = _net_names(text)
    c = collections.Counter(_key(text[a:b], names) for a, b in _copper_spans(text))
    return sum(v - 1 for k, v in c.items() if k is not None and v > 1)


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "autoroute_2105"


def _kicad_python_or_skip():
    from kicad_mcp.autorouter.dsn import find_kicad_python
    try:
        find_kicad_python()
    except FileNotFoundError as e:
        pytest.skip(f"no KiCad python with pcbnew: {e}")


class _RecordedSession:
    """A backend that routes nothing and hands back the session Freerouting
    really wrote for the fixture board."""
    name = "recorded"

    def available(self):
        return True, None

    def route(self, dsn_path, out_dir, options=None, timeout_s=600.0):
        from kicad_mcp.autorouter.base import AutorouterResult
        ses = Path(out_dir) / (Path(dsn_path).stem + ".ses")
        shutil.copy(FIXTURE / "decap_ladder.rerouted.ses", ses)
        return AutorouterResult(ok=True, backend=self.name, ses_path=ses, log="", stats={})


def _fixture_board(tmp_path: Path) -> Path:
    for f in ("decap_ladder.kicad_pcb", "decap_ladder.kicad_pro"):
        shutil.copy(FIXTURE / f, tmp_path / f)
    return tmp_path / "decap_ladder.kicad_pcb"


def test_the_recorded_session_lays_copper_twice(tmp_path):
    """The fixture: the SR-1045 ``decap_ladder`` toy routed by Freerouting 2.2.4,
    net VIN ripped up again (a board that already carries copper), and the
    ``.ses`` Freerouting wrote routing THAT board (2026-10-29). Its wiring
    comes back as overlapping wires, and the import lays 4 of its 20 tracks
    twice. Guards the fixture: if this stops holding, the test below proves
    nothing."""
    _kicad_python_or_skip()
    from kicad_mcp.autorouter import dsn
    board = _fixture_board(tmp_path)
    out = tmp_path / "imported.kicad_pcb"
    assert dsn.import_ses(board, FIXTURE / "decap_ladder.rerouted.ses", out)["ok"]
    assert _dupes(out.read_text()) == 4


def test_autoroute_ships_the_recorded_session_once(tmp_path):
    """The whole Freerouting path (DSN export, SES import, stamps) on the
    recorded session: the board that ships carries every track once, and the
    result says how many went."""
    _kicad_python_or_skip()
    from kicad_mcp.autorouter import orchestrator
    board = _fixture_board(tmp_path)
    out = tmp_path / "routed" / "decap_ladder.kicad_pcb"
    r = orchestrator.autoroute(board, _RecordedSession(), out_pcb=out, verify=False)
    assert r.get("ok"), r.get("reason") or r.get("stage")
    text = out.read_text()
    assert _dupes(text) == 0
    assert r["duplicate_copper_removed"] == 4
    assert len(_copper_spans(text)) == 16
