"""SR-3512 — a library footprint with multi-line text made a board KiCad cannot
load, and ``build_project`` said ``ok``.

Two things are pinned, each against KiCad itself and not our own reader:

* **the emitter** — a library string holding a line break is written back
  escaped, and ``kicad-cli`` loads the board (a hand-written footprint with
  two ``fp_text_box`` texts, and the three stock footprints that have one);
* **the build** — ``build_project`` asks KiCad to load the board it wrote and
  puts the answer on the result as ``board_load``; a refused board is
  ``ok: False`` with a reason and a warning. The refusal is produced here by
  putting the old string writer back, so it is the real pipeline that fails.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from silkrein.authoring.authoring import board_load_check
from silkrein.core.cli import find_kicad_cli

from kicad_mcp import sexpr
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring import library_footprint as lf

MULTILINE = "Load3512:TextBox"
# Every stock KiCad 10 footprint whose file holds a string with a line break.
STOCK_MULTILINE = (
    "Sensor_Pressure:Honeywell_ABPDAN",
    "RF_Module:ESP-07",
    "Potentiometer_SMD:Potentiometer_Bourns_TC33X_Vertical",
)

_MOD = r'''(footprint "TextBox"
	(version 20241229)
	(generator "pcbnew")
	(generator_version "9.0")
	(layer "F.Cu")
	(property "Reference" "REF**"
		(at 0 -3 0)
		(layer "F.SilkS")
		(uuid "0b4f5c5e-5a3e-4d53-9f0e-6b1f3a3f3501")
		(effects (font (size 1 1) (thickness 0.15)))
	)
	(property "Value" "TextBox"
		(at 0 3 0)
		(layer "F.Fab")
		(uuid "0b4f5c5e-5a3e-4d53-9f0e-6b1f3a3f3502")
		(effects (font (size 1 1) (thickness 0.15)))
	)
	(attr smd)
	(fp_text_box "Main\nport"
		(start -2 -2)
		(end 2 0)
		(margins 0.1 0.1 0.1 0.1)
		(layer "Cmts.User")
		(uuid "0b4f5c5e-5a3e-4d53-9f0e-6b1f3a3f3503")
		(effects (font (size 0.4 0.4) (thickness 0.1)))
		(border no)
		(stroke (width 0) (type solid))
	)
	(fp_text_box "A \"quoted\" back\\slash\nthree\nlines"
		(start -2 0)
		(end 2 2)
		(margins 0.1 0.1 0.1 0.1)
		(layer "Cmts.User")
		(uuid "0b4f5c5e-5a3e-4d53-9f0e-6b1f3a3f3504")
		(effects (font (size 0.4 0.4) (thickness 0.1)))
		(border no)
		(stroke (width 0) (type solid))
	)
	(pad "1" smd rect (at -1 0) (size 0.8 0.8) (layers "F.Cu" "F.Mask" "F.Paste")
		(uuid "0b4f5c5e-5a3e-4d53-9f0e-6b1f3a3f3505"))
	(pad "2" smd rect (at 1 0) (size 0.8 0.8) (layers "F.Cu" "F.Mask" "F.Paste")
		(uuid "0b4f5c5e-5a3e-4d53-9f0e-6b1f3a3f3506"))
)
'''
_TEXTS = ["Main\nport", 'A "quoted" back\\slash\nthree\nlines']


def _have_kicad_cli() -> bool:
    try:
        find_kicad_cli()
    except FileNotFoundError:
        return False
    return True


needs_kicad = pytest.mark.skipif(not _have_kicad_cli(), reason="kicad-cli not installed")


@pytest.fixture(autouse=True)
def _own_library(tmp_path, monkeypatch):
    pretty = tmp_path / "lib" / "Load3512.pretty"
    pretty.mkdir(parents=True)
    (pretty / "TextBox.kicad_mod").write_text(_MOD)
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path / "lib"))
    monkeypatch.setattr(board_load_check, "_SEEN", {})


def _old_quote(s: str) -> str:
    """The string writer before SR-3512: a line break goes out raw."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _build(tmp_path, footprints=(MULTILINE,), name="b") -> dict:
    parts = [{"ref": f"U{i + 1}", "value": "X", "footprint": fp,
              "layer": "B.Cu" if i % 2 else "F.Cu",
              "at_mm": [50 + 40 * i, 50], "rotation_deg": 90 * i}
             for i, fp in enumerate(footprints)]
    return build_project({"parts": parts, "nets": []}, tmp_path / name, project_name="c",
                         schematic=False, place_board=False, strict_footprints=False)


def _strings_of(node, tag: str) -> list[str]:
    out = []
    if isinstance(node, list):
        if sexpr.tag_of(node) == tag:
            out.append(node[1])
        for child in node:
            out.extend(_strings_of(child, tag))
    return out


def _kicad_loads(pcb: Path, tmp_path: Path) -> tuple[bool, str]:
    """KiCad's DRC on the board: it runs only on a board KiCad loaded."""
    p = subprocess.run(
        [find_kicad_cli(), "pcb", "drc", "--format", "json",
         "-o", str(tmp_path / "drc.json"), str(pcb)],
        capture_output=True, text=True, timeout=300, check=False, stdin=subprocess.DEVNULL)
    return p.returncode == 0 and (tmp_path / "drc.json").is_file(), p.stdout + p.stderr


# --- the emitter -------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "plain", "two\nlines", "cr\r\nlf", 'a "quote"', "back\\slash", "\\n is not a break",
    "tab\there", "",
])
def test_a_string_is_written_on_one_line_and_reads_back(text):
    quoted = lf._quote(text)
    assert "\n" not in quoted and "\r" not in quoted
    assert sexpr.loads(f"(x {quoted})")[1] == text


def test_multiline_library_text_is_emitted_escaped(tmp_path):
    result = _build(tmp_path)
    text = Path(result["files"]["pcb"]).read_text()
    assert r'(fp_text_box "Main\nport"' in text
    # No quoted string in the file spans a line.
    assert all(line.count('"') % 2 == 0 for line in text.replace('\\"', "").splitlines())
    assert _strings_of(sexpr.loads(text), "fp_text_box") == _TEXTS


@needs_kicad
def test_kicad_loads_a_board_with_multiline_library_text(tmp_path):
    result = _build(tmp_path, (MULTILINE, MULTILINE))        # front, and back at 90°
    assert result["ok"] is True
    assert result["board_load"] == {"checked": True, "ok": True,
                                    "tool": "kicad-cli pcb export pos"}
    loaded, said = _kicad_loads(Path(result["files"]["pcb"]), tmp_path)
    assert loaded, said


@needs_kicad
def test_kicad_loads_the_stock_footprints_with_multiline_text(tmp_path, monkeypatch):
    monkeypatch.delenv("KICAD_FOOTPRINT_DIR")
    have = [fp for fp in STOCK_MULTILINE if lf.resolve_library_footprint_path(fp)[0]]
    if not have:
        pytest.skip("KiCad stock footprint libraries not installed")
    result = _build(tmp_path, have)
    assert result["board_load"]["ok"] is True, result["board_load"]
    loaded, said = _kicad_loads(Path(result["files"]["pcb"]), tmp_path)
    assert loaded, said


# --- the build ---------------------------------------------------------------

@needs_kicad
def test_a_board_kicad_cannot_load_is_a_failed_build(tmp_path, monkeypatch):
    monkeypatch.setattr(lf, "_quote", _old_quote)
    result = _build(tmp_path)
    pcb = Path(result["files"]["pcb"])
    assert '(fp_text_box "Main\nport"' in pcb.read_text()      # the defect, as shipped
    assert result["ok"] is False
    load = result["board_load"]
    assert load["checked"] is True and load["ok"] is False
    assert "Failed to load board" in load["message"]
    assert "KiCad cannot load the emitted board" in result["reason"]
    assert [w for w in result["warnings"] if w.startswith("BOARD UNLOADABLE")]
    assert pcb.is_file()                                       # left for inspection
    loaded, _said = _kicad_loads(pcb, tmp_path)
    assert not loaded                                          # and KiCad's DRC agrees


@needs_kicad
def test_the_load_check_leaves_the_bundle_as_it_was(tmp_path):
    result = _build(tmp_path)
    out = Path(result["out_dir"])
    assert sorted(p.name for p in out.iterdir()) == [
        "c.kicad_mcp.board.json", "c.kicad_pcb", "c.kicad_pro"]  # #251
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    board_load_check._SEEN.clear()
    assert board_load_check.check_board_loads(out / "c.kicad_pcb")["ok"] is True
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before


def test_no_kicad_cli_is_not_checked_and_not_a_failure(tmp_path, monkeypatch):
    def _missing():
        raise FileNotFoundError("kicad-cli")
    monkeypatch.setattr("silkrein.core.cli.find_kicad_cli", _missing)
    monkeypatch.setattr(lf, "_quote", _old_quote)             # even for a bad board
    result = _build(tmp_path)
    assert result["ok"] is True
    assert result["board_load"]["checked"] is False
    assert "kicad-cli not found" in result["board_load"]["reason"]
    assert not [w for w in result["warnings"] if "board" in w.lower() and "load" in w.lower()]


def test_an_exit_that_is_not_a_refusal_is_not_a_verdict(tmp_path, monkeypatch):
    result = _build(tmp_path)
    pcb = result["files"]["pcb"]
    board_load_check._SEEN.clear()

    def _crash(*_a, **_k):
        return subprocess.CompletedProcess([], -11, stdout="", stderr="")
    monkeypatch.setattr(board_load_check.subprocess, "run", _crash)
    report = board_load_check.check_board_loads(pcb)
    assert report["checked"] is False and report["unexpected"] is True
    out = board_load_check.with_board_load({"ok": True, "warnings": []}, pcb)
    assert out["ok"] is True
    assert out["warnings"] == [f"board load NOT checked: {report['reason']}"]
    assert board_load_check._SEEN == {}                        # asked again next time


_TEMP_VARS = ("TMPDIR", "TMP", "TEMP")


@needs_kicad
def test_a_bad_lock_file_in_the_shared_temp_folder_does_not_hide_a_refusal(tmp_path, monkeypatch):
    """#1022: kicad-cli that meets one says so, and not that the board failed to load."""
    monkeypatch.setattr(lf, "_quote", _old_quote)
    pcb = Path(_build(tmp_path)["files"]["pcb"])
    version = subprocess.run([find_kicad_cli(), "version"], capture_output=True, text=True,
                             timeout=300, check=True, stdin=subprocess.DEVNULL).stdout
    major_minor = ".".join(version.split(".")[:2])
    lock = tmp_path / "t/org.kicad.kicad/instances" / f"kicad-cli-{major_minor}"
    lock.parent.mkdir(parents=True)
    lock.write_text("")
    lock.chmod(0o600)                                          # as KiCad's own, half-written
    for var in _TEMP_VARS:
        monkeypatch.setenv(var, str(tmp_path / "t"))
    loaded, said = _kicad_loads(pcb, tmp_path)
    assert not loaded
    if "lock file" not in said.lower():
        pytest.skip("this KiCad keeps no lock file in the temporary directory")
    assert "Failed to load board" not in said                  # the defect, in KiCad itself
    board_load_check._SEEN.clear()
    load = board_load_check.check_board_loads(pcb)
    assert load["checked"] is True and load["ok"] is False, load
    assert "Failed to load board" in load["message"]


def test_each_load_check_has_a_temp_folder_of_its_own(tmp_path, monkeypatch):
    """The same on a machine with no KiCad, or one that keeps its lock elsewhere (#1022)."""
    seen = []

    def _run(*_a, env, **_k):
        assert len({env[v] for v in _TEMP_VARS}) == 1 and Path(env["TMPDIR"]).is_dir()
        seen.append(env["TMPDIR"])
        return subprocess.CompletedProcess([], 0, stdout="", stderr="")
    monkeypatch.setattr("silkrein.core.cli.find_kicad_cli", lambda: "kicad-cli")
    monkeypatch.setattr(board_load_check.subprocess, "run", _run)
    for name in ("a", "b"):
        (tmp_path / name).write_text(name)
        assert board_load_check.check_board_loads(tmp_path / name)["ok"] is True
    assert len(set(seen)) == 2 and os.environ.get("TMPDIR") not in seen
    assert not [d for d in seen if Path(d).exists()]


@needs_kicad
def test_one_boards_verdict_is_asked_once(tmp_path, monkeypatch):
    result = _build(tmp_path)
    calls = []
    real = subprocess.run

    def _counting(*a, **k):
        calls.append(a)
        return real(*a, **k)
    monkeypatch.setattr(board_load_check.subprocess, "run", _counting)
    assert board_load_check.check_board_loads(result["files"]["pcb"])["ok"] is True
    assert calls == []
