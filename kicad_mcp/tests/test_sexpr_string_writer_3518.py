"""SR-3518 — a line break in a string was written raw by the catalog board emitter
and by ``panelize``, and KiCad could not load the file.

``silkrein.core.sexpr.quote`` / ``escape`` are the one string writer now. What
is pinned here, against KiCad itself wherever a reader is involved:

* **the form** — the four characters KiCad's own writer escapes (``\\``, ``"``,
  line feed, carriage return) and nothing else: a tab goes out raw. A string
  written here and saved by ``kicad-cli pcb upgrade`` comes back byte for byte;
* **the catalog emitter** — a part value and a net name holding a line break, a
  carriage return, a tab, a backslash and a quote give a board KiCad loads;
* **panelize** — a loadable board holding such a string gives a panel KiCad
  loads, and the ``panelize_board`` / ``build_pcb`` tools carry KiCad's verdict
  as ``board_load``: with the old writer put back they answer ``ok: False``;
* **the schematic writer** — its own escaped a line feed and left a carriage
  return raw; a value holding one gave a schematic KiCad could not load;
* **no second writer** — no product module escapes ``\\`` and ``"`` by hand, and
  every emitter's local name is the shared function.
"""
from __future__ import annotations

import importlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

import pytest
from silkrein.authoring.authoring import board_load_check
from silkrein.core import sexpr
from silkrein.core.cli import find_kicad_cli
from silkrein.fab.authoring import panelize as panelize_mod
from silkrein.layout.authoring.pcb import sexpr_emit

from kicad_mcp.authoring import build_project
from kicad_mcp.tools import authoring as authoring_tools
from kicad_mcp.tools import fab as fab_tools
from tests.util.product_tree import product_files

# A line feed, a carriage return, a tab, a backslash and a double quote.
NASTY = 'a\nb\rc\td\\e"f'
# NASTY as KiCad 10 writes it (measured: ``kicad-cli pcb upgrade --force``).
NASTY_QUOTED = '"a\\nb\\rc\td\\\\e\\"f"'


def _have_kicad_cli() -> bool:
    try:
        find_kicad_cli()
    except FileNotFoundError:
        return False
    return True


needs_kicad = pytest.mark.skipif(not _have_kicad_cli(), reason="kicad-cli not installed")


@pytest.fixture(autouse=True)
def _fresh_load_verdicts(monkeypatch):
    monkeypatch.setattr(board_load_check, "_SEEN", {})


def _old_escape(s) -> str:
    """The writer before SR-3518: two escapes, a line break goes out raw."""
    return str(s).replace("\\", "\\\\").replace('"', '\\"')


def _old_quote(s) -> str:
    return '"' + _old_escape(s) + '"'


def _kicad(*args: str) -> subprocess.CompletedProcess:
    # A temporary directory of its own: a lock file shared with the runs beside it
    # can cost this one its error text (#1022).
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        return subprocess.run([find_kicad_cli(), *args], capture_output=True, text=True,
                              timeout=300, check=False, stdin=subprocess.DEVNULL,
                              env=os.environ | dict.fromkeys(("TMPDIR", "TMP", "TEMP"), td))


def _kicad_loads(pcb: Path, tmp_path: Path) -> tuple[bool, str]:
    p = _kicad("pcb", "export", "pos", "--format", "csv",
               "-o", str(tmp_path / "pos.csv"), str(pcb))
    return p.returncode == 0, p.stdout + p.stderr


def _no_string_spans_a_line(text: str) -> bool:
    return all(line.count('"') % 2 == 0
               for line in text.replace("\\\\", "").replace('\\"', "").split("\n"))


def _spec(value: str = "10k", net: str = "N1") -> dict:
    return {"parts": [{"ref": "R1", "value": value, "footprint": "0603", "at_mm": [50, 50]},
                      {"ref": "R2", "value": "1k", "footprint": "0603", "at_mm": [60, 50]}],
            "nets": [{"name": net, "nodes": [["R1", "1"], ["R2", "1"]]}]}


def _build(tmp_path: Path, name: str = "b", **kw) -> dict:
    return build_project(_spec(**kw), tmp_path / name, project_name="c",
                         schematic=False, place_board=False)


def _strings(node) -> set[str]:
    out: set[str] = set()
    if isinstance(node, list):
        for child in node:
            out |= _strings(child)
    elif isinstance(node, str):
        out.add(node)
    return out


# --- the form ----------------------------------------------------------------

@pytest.mark.parametrize(("text", "quoted"), [
    ("plain", '"plain"'),
    ("", '""'),
    ("two\nlines", '"two\\nlines"'),
    ("cr\r\nlf", '"cr\\r\\nlf"'),
    ('a "quote"', '"a \\"quote\\""'),
    ("back\\slash", '"back\\\\slash"'),
    ("\\n is not a break", '"\\\\n is not a break"'),
    ("tab\there", '"tab\there"'),                # KiCad writes a tab raw
    (NASTY, NASTY_QUOTED),
])
def test_a_string_is_written_the_way_kicad_writes_it(text, quoted):
    assert sexpr.quote(text) == quoted
    assert sexpr.escape(text) == quoted[1:-1]
    assert "\n" not in quoted and "\r" not in quoted
    assert sexpr.loads(f"(x {quoted})")[1] == text


@pytest.mark.parametrize("text", ["10k", "+3V3", "/sheet/NET-(R1-Pad1)", "Ω µF ±1%", "${REFERENCE}",
                                  'in "quotes"', "C:\\models\\r.step", "tab\there"])
def test_a_string_with_no_line_break_is_written_as_before(text):
    assert sexpr.quote(text) == _old_quote(text)
    assert sexpr.escape(text) == _old_escape(text)


@needs_kicad
def test_kicad_saves_the_string_back_byte_for_byte(tmp_path):
    result = _build(tmp_path, value=NASTY, net=NASTY)
    pcb = Path(result["files"]["pcb"])
    ours = pcb.read_text()
    assert ours.count(NASTY_QUOTED) >= 2                       # the value, and the net
    p = _kicad("pcb", "upgrade", "--force", str(pcb))
    assert p.returncode == 0, p.stdout + p.stderr
    saved = pcb.read_bytes().decode()
    assert saved != ours                                       # KiCad did rewrite the file
    assert saved.count(NASTY_QUOTED) >= 2
    # Every string KiCad wrote for this text is the string this tree writes.
    for m in re.finditer(r'"a\\n(?:[^"\\]|\\.)*"', saved):
        assert m.group(0) == NASTY_QUOTED


# --- the catalog emitter -----------------------------------------------------

@pytest.mark.parametrize("kw", [
    {"value": "10k\n1%"}, {"net": "A\nB"}, {"value": "10k\r1%"}, {"net": "A\r\nB"},
    {"value": "10k\t1%"}, {"value": '10k\\1"%'}, {"value": NASTY}, {"net": NASTY},
], ids=["value-lf", "net-lf", "value-cr", "net-crlf", "value-tab", "value-bs-quote",
        "value-all", "net-all"])
def test_the_catalog_board_holds_no_raw_line_break(tmp_path, kw):
    result = _build(tmp_path, **kw)
    text = Path(result["files"]["pcb"]).read_bytes().decode()
    assert "\r" not in text
    assert _no_string_spans_a_line(text)
    (want,) = kw.values()
    assert want in _strings(sexpr.loads(text))                 # and it reads back whole
    assert sexpr.quote(want) in text


@needs_kicad
@pytest.mark.parametrize("kw", [{"value": "10k\n1%"}, {"net": "A\nB"}, {"value": "10k\r1%"},
                                {"value": NASTY, "net": NASTY}],
                         ids=["value-lf", "net-lf", "value-cr", "all"])
def test_kicad_loads_a_catalog_board_with_control_characters(tmp_path, kw):
    result = _build(tmp_path, **kw)
    assert result["ok"] is True, result.get("reason")
    assert result["board_load"] == {"checked": True, "ok": True,
                                    "tool": "kicad-cli pcb export pos"}
    loaded, said = _kicad_loads(Path(result["files"]["pcb"]), tmp_path)
    assert loaded, said


@needs_kicad
def test_the_old_catalog_writer_gives_a_board_kicad_refuses(tmp_path, monkeypatch):
    """The defect as it shipped, so the tests above are known to be able to fail."""
    monkeypatch.setattr(sexpr_emit, "_escape", _old_escape)
    result = _build(tmp_path, value="10k\n1%")
    pcb = Path(result["files"]["pcb"])
    assert '"10k\n1%"' in pcb.read_text()
    assert result["ok"] is False and result["board_load"]["ok"] is False
    loaded, said = _kicad_loads(pcb, tmp_path)
    assert not loaded and "Failed to load board" in said


def test_a_board_with_no_control_characters_is_byte_identical(tmp_path, monkeypatch):
    new = Path(_build(tmp_path, "new")["files"]["pcb"]).read_bytes()
    for mod in ("sexpr_emit", "board_emit", "silk_labels", "board_features"):
        monkeypatch.setattr(
            importlib.import_module(f"silkrein.layout.authoring.pcb.{mod}"),
            "_escape", _old_escape)
    old = Path(_build(tmp_path, "old")["files"]["pcb"]).read_bytes()
    assert new == old


# --- panelize ----------------------------------------------------------------

def _source_board(tmp_path: Path) -> Path:
    """A loadable board whose part value is NASTY, stored escaped."""
    return Path(_build(tmp_path, "src", value=NASTY)["files"]["pcb"])


def test_the_panel_holds_no_raw_line_break(tmp_path):
    src = _source_board(tmp_path)
    out = tmp_path / "panel.kicad_pcb"
    panelize_mod.panelize(src, out, {"rows": 1, "cols": 2})
    text = out.read_bytes().decode()
    assert "\r" not in text
    assert _no_string_spans_a_line(text)
    assert text.count(NASTY_QUOTED) >= 2                       # one per copy, at least
    assert NASTY in _strings(sexpr.loads(text))


@needs_kicad
def test_kicad_loads_the_panel_and_the_tool_says_so(tmp_path):
    src = _source_board(tmp_path)
    assert _kicad_loads(src, tmp_path)[0]
    out = tmp_path / "panel.kicad_pcb"
    result = fab_tools.panelize_board(str(src), str(out), {"rows": 1, "cols": 2})
    assert result["board_load"] == {"checked": True, "ok": True,
                                    "tool": "kicad-cli pcb export pos"}
    assert result.get("ok", True) is True
    loaded, said = _kicad_loads(out, tmp_path)
    assert loaded, said


@needs_kicad
def test_a_panel_kicad_cannot_load_is_a_failed_panelize(tmp_path, monkeypatch):
    src = _source_board(tmp_path)
    out = tmp_path / "panel.kicad_pcb"
    monkeypatch.setattr(sexpr, "quote", _old_quote)            # panelize's writer, as it was
    result = fab_tools.panelize_board(str(src), str(out), {"rows": 1, "cols": 2})
    assert '"a\nb' in out.read_text()                          # the defect, as shipped
    assert result["ok"] is False
    assert result["board_load"]["checked"] is True and result["board_load"]["ok"] is False
    assert "Failed to load board" in result["board_load"]["message"]
    assert "KiCad cannot load the emitted board" in result["reason"]
    assert [w for w in result["warnings"] if w.startswith("BOARD UNLOADABLE")]
    assert out.is_file()                                       # left for inspection


@needs_kicad
def test_build_pcb_called_directly_carries_the_load_verdict(tmp_path, monkeypatch):
    good = authoring_tools.build_pcb(_spec(value=NASTY), str(tmp_path / "good.kicad_pcb"),
                            place_board=False)
    assert good["board_load"] == {"checked": True, "ok": True,
                                  "tool": "kicad-cli pcb export pos"}
    monkeypatch.setattr(sexpr_emit, "_escape", _old_escape)
    bad = authoring_tools.build_pcb(_spec(value="10k\n1%"), str(tmp_path / "bad.kicad_pcb"),
                           place_board=False)
    assert bad["ok"] is False and bad["board_load"]["ok"] is False
    assert "KiCad cannot load the emitted board" in bad["reason"]


# --- the schematic writer ----------------------------------------------------

@needs_kicad
@pytest.mark.parametrize("value", ["10k\r1%", "10k\n1%", "10k\t1%", NASTY],
                         ids=["cr", "lf", "tab", "all"])
def test_kicad_loads_a_schematic_whose_value_has_control_characters(tmp_path, value):
    spec = {"parts": [{"ref": "R1", "value": value, "lib_id": "Device:R", "footprint": "0603",
                       "at_mm": [50, 50]},
                      {"ref": "R2", "value": "1k", "lib_id": "Device:R", "footprint": "0603",
                       "at_mm": [70, 50]}],
            "nets": [{"name": "N1", "nodes": [["R1", "1"], ["R2", "1"]]},
                     {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}]}
    result = build_project(spec, tmp_path / "s", project_name="c", place_board=False)
    sch = Path(result["files"]["sch"])
    text = sch.read_bytes().decode()
    assert "\r" not in text and _no_string_spans_a_line(text)
    assert sexpr.quote(value) in text
    p = _kicad("sch", "export", "netlist", "-o", str(tmp_path / "n.net"), str(sch))
    assert p.returncode == 0, p.stdout + p.stderr


# --- no second writer --------------------------------------------------------

# module → (name, the shared function it must be)
_WRITERS = {
    "silkrein.layout.authoring.pcb.sexpr_emit": ("_escape", "escape"),
    "silkrein.layout.authoring.pcb.schematic_parity_sync": ("_escape", "escape"),
    "silkrein.layout.authoring.pcb.dft": ("_escape", "escape"),
    "silkrein.analysis.analysis.antenna_substrate": ("_escape", "escape"),
    "silkrein.parts.symbols.generators": ("_escape", "escape"),
    "silkrein.parts.authoring.library_footprint": ("_quote", "quote"),
    "silkrein.core.threed.model_strip": ("_quote", "quote"),
    "silkrein.core.analysis.pdn_parse": ("_quote_net", "quote"),
    "silkrein.schematic.schematic_splice": ("sexpr_quote", "quote"),
    "silkrein.fab.fab_drawings": ("_q", "quote"),
    "silkrein.schematic.authoring.sch.emit": ("escape", "escape"),
}


@pytest.mark.parametrize("module", sorted(_WRITERS))
def test_each_emitters_writer_is_the_shared_one(module):
    name, shared = _WRITERS[module]
    writer = getattr(importlib.import_module(module), name)
    assert writer(NASTY) == getattr(sexpr, shared)(NASTY)


def test_the_panel_and_coupon_writers_go_through_the_shared_one():
    assert panelize_mod._fmt_atom(NASTY) == NASTY_QUOTED
    from silkrein.fab.authoring import impedance_coupon
    src = Path(impedance_coupon.__file__).read_text()
    assert "sexpr.escape(s)" in src


# A hand-written ``\`` then ``"`` escape, in either quote style, on one line or
# chained over several: the two-escape writer this issue removed.
_HAND_ESCAPE = re.compile(
    r"""\.replace\(\s*(['"])\\\\\1\s*,\s*(['"])\\\\\\\\\2\s*\)\s*"""
    r"""\.replace\(\s*(?:'"'|"\\"")\s*,""")

def test_the_guard_pattern_sees_the_old_writers():
    assert _HAND_ESCAPE.search('s.replace("\\\\", "\\\\\\\\").replace(\'"\', \'\\\\"\')')
    assert _HAND_ESCAPE.search("s.replace('\\\\', '\\\\\\\\').replace('\"', '\\\\\"')")
    assert _HAND_ESCAPE.search('s.replace("\\\\", "\\\\\\\\")\n        .replace(\'"\', \'\\\\"\')')
    # a ``.kicad_dru`` string is single-quoted: another grammar, not this writer
    assert not _HAND_ESCAPE.search('s.replace("\\\\", "\\\\\\\\").replace("\'", "\\\\\'")')


def test_no_product_module_escapes_a_kicad_string_by_hand():
    found = {rel for rel, path in product_files().items()
             if _HAND_ESCAPE.search(path.read_text())}
    assert found == set(), sorted(found)
