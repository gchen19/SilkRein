"""SR-3585 / SR-3599 — one reader for a quoted KiCad string, the inverse of the writer.

Since SR-3518 the shared writer ``silkrein.core.sexpr.quote`` writes a line feed as
``\\n`` and a carriage return as ``\\r``. Five hand-written readers undid only
``\\\\`` and ``\\"`` (``re.sub(r"\\\\(.)", r"\\1", s)``), so a board net written
``"A\\nB"`` came back as ``AnB`` — in ``netlist_partition``'s name comparison it
reported a board name the board does not hold. Two more had their own partial
tables. They all call ``sexpr.unescape`` now.

The escape table below is KiCad 10's reader, measured by loading a board with a
``gr_text`` per escape and saving it through ``kicad-cli pcb upgrade --force``
(``test_kicad_reads_each_escape_the_way_unescape_does`` re-measures it).
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.core import sexpr

# ``_build`` is the repo's own board writer (``build_project``, schematic=False).
from tests.test_sexpr_string_writer_3518 import NASTY, NASTY_QUOTED, _build

B = "\\"

# (text between the quotes, what KiCad 10 reads) — measured, see the docstring.
KICAD_READS = [
    ("n1" + B + "nX", "n1\nX"),
    ("r1" + B + "rX", "r1\rX"),
    ("t1" + B + "tX", "t1\tX"),
    ("a1" + B + "aX", "a1\aX"),
    ("b1" + B + "bX", "b1\bX"),
    ("f1" + B + "fX", "f1\fX"),
    ("v1" + B + "vX", "v1\vX"),
    ("e1" + B + B + "X", "e1\\X"),
    ("d1" + B + '"X', 'd1"X'),
    ("x1" + B + "x41X", "x1AX"),
    ("x2" + B + "x4142X", "x2A42X"),            # two hex digits at most
    ("x3" + B + "x4GX", "x3\x04GX"),            # one is enough
    ("x4" + B + "xGX", "x4xGX"),                # none: the x alone
    ("o1" + B + "101X", "o1AX"),
    ("o2" + B + "12X", "o2\nX"),
    ("o3" + B + "1234X", "o3S4X"),              # three octal digits at most
    ("o4" + B + "8X", "o4\\8X"),                # 8 is not octal: kept
    ("q1" + B + "qX", "q1\\qX"),                # unknown escape keeps its backslash
    ("u1" + B + "u0041X", "u1\\u0041X"),
    ("z1" + B + "0X", "z1"),                    # a NUL ends the string
    ("o6" + B + "400X", "o6"),                  # 0o400 wraps to a NUL
    ("o5" + B + "777X", ""),                    # 0xFF is not UTF-8: KiCad reads ""
    (B + "xc3" + B + "xa9", "é"),               # escaped bytes are UTF-8
]

ROUND_TRIP = [
    NASTY,
    "A\nB",
    "A\rB",
    'say "hi"',
    "back\\slash",
    "\\n is a backslash and an n",
    "\\",
    'A\nB"C\\D',
    "Ω µF ±1%",
    "\\x41 \\101 \\q",
]


@pytest.mark.parametrize(("inner", "text"), KICAD_READS, ids=[i for i, _ in KICAD_READS])
def test_unescape_reads_each_escape_the_way_kicad_does(inner, text):
    assert sexpr.unescape(inner) == text
    assert sexpr.loads(f'(x "{inner}")')[1] == text      # the parser agrees


@pytest.mark.parametrize("text", ROUND_TRIP)
def test_unescape_is_the_inverse_of_the_writer(text):
    assert sexpr.unescape(sexpr.escape(text)) == text
    assert sexpr.loads(f"(x {sexpr.quote(text)})")[1] == text


def test_nasty_as_kicad_writes_it_reads_back_whole():
    assert sexpr.unescape(NASTY_QUOTED[1:-1]) == NASTY


def _readers():
    from silkrein.authoring.authoring import spec_schematic_identity
    from silkrein.layout.authoring.pcb import schematic_parity_sync
    from silkrein.schematic.authoring.sch import (
        annotation_parse,
        one_global_label,
        promoted_glyph_repromote,
    )
    return {
        "schematic_parity_sync": schematic_parity_sync._unescape,
        "spec_schematic_identity": spec_schematic_identity._unescape,
        "promoted_glyph_repromote": promoted_glyph_repromote._unescape,
        "one_global_label": one_global_label._unescape,
        "annotation_parse": annotation_parse._unescape,
    }


@pytest.mark.parametrize("module", sorted(_readers()))
@pytest.mark.parametrize("text", ROUND_TRIP)
def test_every_reader_is_the_inverse_of_the_writer(module, text):
    assert _readers()[module](sexpr.escape(text)) == text


@pytest.mark.parametrize("module", sorted(_readers()))
def test_every_reader_is_the_shared_one(module):
    assert _readers()[module] is sexpr.unescape


# A reader hand-rolled again — the one-line ``re.sub`` or a ``.replace`` chain that
# undoes a backslash — comes back here instead of as a wrong net name.
_HAND_UNESCAPE = re.compile(
    r"""re\.sub\(\s*r["']\\\\\(\.\)["']\s*,\s*r["']\\1["']"""
    r"""|\.replace\(\s*'\\\\"'\s*,\s*'"'\s*\)""")


def _product_files():
    root = Path(__file__).resolve().parents[2]
    out = subprocess.run(["git", "ls-files", "packages/*.py", "kicad_mcp/kicad_mcp/*.py"],
                         cwd=root, capture_output=True, text=True, check=True).stdout
    return [root / p for p in out.split()]


def test_no_product_file_hand_rolls_a_kicad_string_unescape():
    offenders = [f"{p.name}:{text[:m.start()].count(chr(10)) + 1}"
                 for p in _product_files() if p.exists()
                 for text in [p.read_text(encoding="utf-8", errors="replace")]
                 for m in _HAND_UNESCAPE.finditer(text)
                 if p.name not in ("sexpr.py", "sexpr_strings.py")]
    assert offenders == []


def test_the_guard_sees_the_shapes_it_names():
    assert _HAND_UNESCAPE.search('re.sub(r"\\\\(.)", r"\\1", s)')
    assert _HAND_UNESCAPE.search("""s.replace('\\\\"', '"').replace("\\\\\\\\", "\\\\")""")
    # The .kicad_dru single-quote reader is another dialect and is not caught.
    assert not _HAND_UNESCAPE.search("""s.replace("\\\\'", "'")""")


# --- the board-side readers, on a board this tree wrote ----------------------

@pytest.mark.parametrize("net", [NASTY, "A\nB", "A\rB", 'A\nB"C\\D'],
                         ids=["nasty", "lf", "cr", "lf-quote-backslash"])
def test_read_board_pad_nets_reads_the_name_the_board_holds(tmp_path, net):
    from silkrein.layout.authoring.pcb.schematic_parity_sync import read_board_pad_nets

    result = _build(tmp_path, net=net)
    text = Path(result["files"]["pcb"]).read_text()
    assert sexpr.quote(net) in text
    names = set().union(*read_board_pad_nets(text).values())
    assert net in names
    garbled = net.replace("\n", "n").replace("\r", "r")
    assert garbled == net or garbled not in names


def test_route_block_net_name_reads_an_escaped_name():
    from silkrein.route.autorouter.tools import _block_net_name

    net = 'A\nB"C\\D'
    block = f'(segment (start 0 0) (end 1 0) (width 0.2) (layer "F.Cu") (net {sexpr.quote(net)}))'
    assert _block_net_name(block, {}) == net


def test_restub_compares_the_unescaped_label_name():
    # promoted_glyph_restub._stuck reads label text inline; it goes through the
    # shared reader too (asserted on the source: the function needs a scorer).
    from silkrein.schematic.authoring.sch import promoted_glyph_restub
    src = Path(promoted_glyph_restub.__file__).read_text()
    assert "sexpr.unescape(m[1]) in nets" in src


# --- the measurement, re-run when kicad-cli is here --------------------------

_BOARD = (Path(__file__).resolve().parents[1] / "examples" / "phase_7c_openems"
          / "return_path_solid.kicad_pcb")


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_kicad_reads_each_escape_the_way_unescape_does(tmp_path):
    cases = [inner for inner, _ in KICAD_READS]
    board = _BOARD.read_text()
    texts = "".join(
        f'\t(gr_text "{inner}" (at 10 {10 + i}) (layer "F.SilkS") '
        f"(effects (font (size 1 1) (thickness 0.15))))\n"
        for i, inner in enumerate(cases))
    end = board.rindex(")")
    pcb = tmp_path / "esc.kicad_pcb"
    pcb.write_text(board[:end] + texts + board[end:])
    p = subprocess.run(["kicad-cli", "pcb", "upgrade", "--force", str(pcb)],
                       capture_output=True, text=True, timeout=120, check=False)
    assert p.returncode == 0, p.stdout + p.stderr
    saved = [sexpr.unescape(m.group(1)) for m in
             re.finditer(r'\(gr_text "((?:[^"\\]|\\.)*)"', pcb.read_text())]
    assert saved == [text for _, text in KICAD_READS]
