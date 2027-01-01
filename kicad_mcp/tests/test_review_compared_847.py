"""#847 — what the DRC row of ``design_review`` compared, and which files a review is about.

kicad-cli compares a board only with ``<board>.kicad_sch``. With none, or one it cannot read,
it writes an empty parity list and exit code 0, and the row said ``parity: 0`` and ``pass``.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.server.tools import core

REPO = Path(__file__).resolve().parents[2]
BLINK = REPO / "evals" / "fixtures" / "planted_defects" / "mcu_blink_swd" / "project"
pytestmark = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


@pytest.fixture
def blink(tmp_path) -> Path:
    """The board of a copy of the clean ``mcu_blink`` project."""
    shutil.copytree(BLINK, tmp_path / "p")
    return tmp_path / "p" / "mcu_blink.kicad_pcb"


def _cross_two_nets(pcb: Path) -> None:
    """SWDIO and SWCLK exchanged over the whole board: DRC sees nothing but parity."""
    other = {"SWDIO": "SWCLK", "SWCLK": "SWDIO"}
    text, n = re.subn(r'\(net "(SWDIO|SWCLK)"\)', lambda m: f'(net "{other[m[1]]}")',
                      pcb.read_text())
    assert n
    pcb.write_text(text)


def test_the_clean_board_is_compared_and_passes(blink):
    got = core.design_review(str(blink.parent))
    row = got["checks"]["drc"]
    assert (row["status"], row["parity"], row["parity_warnings"]) == ("pass", 0, 0)
    assert got["reviewed"] == {
        kind: {"file": f"mcu_blink.kicad_{kind}",
               "sha256": hashlib.sha256(
                   blink.with_suffix(f".kicad_{kind}").read_bytes()).hexdigest()[:12]}
        for kind in ("sch", "pcb")}
    assert "other_boards" not in got


def test_two_crossed_nets_are_a_finding_of_the_review(blink):
    """Until the owner's decision of 2027-01-01 they were counted and the row passed."""
    _cross_two_nets(blink)
    got = core.design_review(str(blink))
    row = got["checks"]["drc"]
    assert (row["status"], got["verdict"]) == ("findings", "findings")
    assert row["parity"] == row["parity_findings"] == row["findings"] == 4
    assert row["parity_warnings"] == 0


def test_what_is_no_finding_is_counted_never_zero(blink):
    """One net renamed over the whole board."""
    blink.write_text(blink.read_text().replace('(net "SWDIO")', '(net "SWDIO_3V3")'))
    row = core.design_review(str(blink))["checks"]["drc"]
    assert (row["status"], row["parity_findings"]) == ("pass", 0)
    assert row["parity"] == row["parity_warnings"] == row["parity_renamed"] == 2


def test_with_no_schematic_the_row_is_partly_assessed_and_parity_is_null(blink):
    _cross_two_nets(blink)
    blink.with_suffix(".kicad_sch").unlink()
    got = core.design_review(str(blink.parent))
    row = got["checks"]["drc"]
    assert row["status"] == "partly_assessed" and row["parity"] is None
    assert "parity_warnings" not in row
    assert "not compared with a schematic" in row["reason"]
    assert "mcu_blink.kicad_sch" in row["reason"]
    assert row["unlock"] == {"file": "the project's .kicad_sch"}
    assert got["reviewed"]["sch"] is None


def test_a_schematic_kicad_cannot_read_is_no_comparison(blink):
    blink.with_suffix(".kicad_sch").write_text("not a schematic")
    row = core.design_review(str(blink))["checks"]["drc"]
    assert row["status"] == "partly_assessed" and row["parity"] is None
    assert "annotated schematic" in row["unlock"]["input"]


def test_a_bad_lock_file_in_the_shared_temp_folder_does_not_hide_that(blink, tmp_path, monkeypatch):
    """#1022: kicad-cli that meets one drops the message that nothing was compared."""
    version = subprocess.run(["kicad-cli", "version"], capture_output=True, text=True,
                             check=True, stdin=subprocess.DEVNULL).stdout
    major_minor = ".".join(version.split(".")[:2])
    lock = tmp_path / "t/org.kicad.kicad/instances" / f"kicad-cli-{major_minor}"
    lock.parent.mkdir(parents=True)
    lock.write_text("")
    lock.chmod(0o600)                                          # as KiCad's own, half-written
    for var in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(var, str(tmp_path / "t"))
    test_a_schematic_kicad_cannot_read_is_no_comparison(blink)


def test_an_error_stays_a_finding_when_nothing_was_compared(blink):
    blink.with_suffix(".kicad_sch").unlink()
    text = blink.read_text()
    blink.write_text(re.sub(r"(?ms)^\t\(segment\n.*?^\t\)\n", "", text))
    row = core.design_review(str(blink))["checks"]["drc"]
    assert row["status"] == "findings" and row["unconnected"] > 0
    assert row["parity"] is None and "not compared" in row["reason"]


def test_a_routed_board_is_compared_with_the_sheet_it_came_from(blink):
    routed = blink.with_name("mcu_blink.routed.kicad_pcb")
    shutil.copy(blink, routed)
    shutil.copy(blink.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
    _cross_two_nets(routed)
    before = {p.name for p in blink.parent.glob("*.kicad_sch")}
    got = core.design_review(str(routed))
    assert got["checks"]["drc"]["parity"] > 0
    assert {p.name for p in blink.parent.glob("*.kicad_sch")} == before
    assert got["reviewed"]["sch"]["file"] == "mcu_blink.kicad_sch"
    assert got["reviewed"]["pcb"]["file"] == routed.name
    assert got["other_boards"] == [blink.name]


def test_a_second_board_in_the_folder_is_named(blink):
    shutil.copy(blink, blink.with_name("mcu_blink.routed.kicad_pcb"))
    got = core.design_review(str(blink.parent))
    assert got["reviewed"]["pcb"]["file"] == blink.name
    assert got["other_boards"] == ["mcu_blink.routed.kicad_pcb"]
