"""#897 with #895 — opening a keep-out zone is a write of the build, and is recorded as one.

The last step of a build rewrites the board to open the zones whose rule lets a net in.
A build stopped after that step must not read as a hand edit to the next one.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_stopped_build_not_an_edit_895 import _baks, _build, _said, _spec, _stop  # noqa: E402


def _opened(out: Path) -> bool:
    return "(tracks allowed)" in (out / "p.kicad_pcb").read_text()


def test_a_build_stopped_after_the_zone_opened_is_not_a_hand_edit(tmp_path):
    _build(tmp_path, _spec("ANT"))              # a finished build: there is a record
    spec = _spec("ANT", x=125)
    _stop(tmp_path, spec, "record")
    assert _opened(tmp_path)                    # the stopped build did open the zone

    # another spec: a rebuild that writes the same bytes again drops the entry anyway
    again = _build(tmp_path, _spec("ANT", x=120))
    assert _said(again) == []
    assert _baks(tmp_path) == []


def test_a_hand_edit_after_that_stop_is_still_found(tmp_path):
    _build(tmp_path, _spec("ANT"))
    spec = _spec("ANT", x=125)
    _stop(tmp_path, spec, "record")
    pcb = tmp_path / "p.kicad_pcb"
    pcb.write_text(pcb.read_text() + "\n")      # somebody's edit

    again = _build(tmp_path, _spec("ANT", x=120))
    assert len(_said(again)) == 1
    assert _baks(tmp_path) != []
