"""#105 — the emitted board declares the paste, adhesive and drawing layers.

``build_pcb`` wrote a 12-row ``(layers …)`` table: copper, silk, mask,
``Edge.Cuts``, ``Margin``, courtyard and fab. KiCad drops what a board does not
declare. Measured on KiCad 10.0.9 with ``Module:RaspberryPi_Pico_SMD`` on a
four-layer board:

* its two "Pad Keep Out" rule areas on ``("F.Cu" "F.Paste")`` were ``("F.Cu")``
  after one ``kicad-cli pcb upgrade --force``;
* the stackup's ``F.Paste`` / ``B.Paste`` rows were resaved as
  ``dielectric 1`` / ``dielectric 5`` (#135);
* ``kicad-cli pcb export gerbers -l F.Paste,F.Cu`` wrote ``F_Cu`` only: the
  board had no stencil gerber, with 55 paste apertures in its pads.
"""
from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from kicad_mcp.authoring.pcb_writer import build_pcb

KICAD_CLI = shutil.which("kicad-cli")
needs_kicad = pytest.mark.skipif(KICAD_CLI is None, reason="kicad-cli is not installed")

#: KiCad's own rows for these layers (id, name, type, user name), as pcbnew
#: writes them in solar_charger.kicad_pcb.
WANTED = {
    "F.Adhes": '(9 "F.Adhes" user "F.Adhesive")',
    "B.Adhes": '(11 "B.Adhes" user "B.Adhesive")',
    "F.Paste": '(13 "F.Paste" user)',
    "B.Paste": '(15 "B.Paste" user)',
    "Dwgs.User": '(17 "Dwgs.User" user "User.Drawings")',
    "Cmts.User": '(19 "Cmts.User" user "User.Comments")',
    "Eco1.User": '(21 "Eco1.User" user "User.Eco1")',
    "Eco2.User": '(23 "Eco2.User" user "User.Eco2")',
}


def _spec(layers: int) -> dict:
    return {"parts": [{"ref": "R1", "value": "10k", "at_mm": [100, 80],
                       "footprint": "Resistor_SMD:R_0603_1608Metric"}],
            "nets": [], "board": {"layers": layers}}


def _table(text: str) -> list[str]:
    block = text[text.index("\t(layers\n"):text.index("\t(setup")]
    return [ln.strip() for ln in block.splitlines()[1:-1]]


@pytest.mark.parametrize("layers", [2, 4])
def test_the_layer_table_has_kicads_rows_in_kicads_order(tmp_path, layers):
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(_spec(layers), pcb, place_board=False)
    rows = _table(pcb.read_text())
    for row in WANTED.values():
        assert row in rows
    names = [re.match(r'\(\d+ "([^"]+)"', r).group(1) for r in rows]
    tech = [n for n in names if not n.endswith(".Cu")]
    assert tech == ["F.Adhes", "B.Adhes", "F.Paste", "B.Paste", "F.SilkS", "B.SilkS",
                    "F.Mask", "B.Mask", "Dwgs.User", "Cmts.User", "Eco1.User",
                    "Eco2.User", "Edge.Cuts", "Margin", "F.CrtYd", "B.CrtYd",
                    "F.Fab", "B.Fab"]
    assert len({r.split()[0] for r in rows}) == len(rows)      # no id used twice


@needs_kicad
def test_the_solar_charger_board_declares_the_same_rows():
    """The rows above are KiCad's, not ours."""
    from pathlib import Path
    board = Path(__file__).resolve().parents[2] / "solar_charger/solar_charger.kicad_pcb"
    rows = _table(board.read_text())
    for row in WANTED.values():
        assert row in rows


def _zone_layers(text: str) -> list[str]:
    return sorted(m.group(1).strip() for m in re.finditer(
        r'\(zone\b.*?\(layers?((?: "[^"]+")+)\)', text, re.DOTALL))


@needs_kicad
def test_a_kicad_resave_keeps_the_rule_area_layers_and_the_paste_stackup_rows(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    spec = _spec(4)
    spec["parts"].append({"ref": "U1", "value": "Pico", "at_mm": [130, 80],
                          "footprint": "Module:RaspberryPi_Pico_SMD"})
    build_pcb(spec, pcb, place_board=False)
    emitted = pcb.read_text()
    assert _zone_layers(emitted) == ['"F.Cu" "F.Paste"'] * 2
    subprocess.run([KICAD_CLI, "pcb", "upgrade", "--force", str(pcb)],
                   check=True, capture_output=True)
    saved = pcb.read_text()
    assert _zone_layers(saved) == ['"F.Cu" "F.Paste"'] * 2
    stack = re.findall(r'\(layer "([^"]+)"\s*\(type "([^"]+ Solder Paste)"\)', saved)
    assert stack == [("F.Paste", "Top Solder Paste"), ("B.Paste", "Bottom Solder Paste")]


@needs_kicad
def test_the_board_plots_a_paste_gerber(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(_spec(2), pcb, place_board=False)
    out = tmp_path / "g"
    out.mkdir()
    subprocess.run([KICAD_CLI, "pcb", "export", "gerbers", "-l", "F.Paste",
                    "-o", str(out), str(pcb)], check=True, capture_output=True)
    paste = out / "b-F_Paste.gtp"
    assert paste.exists()
    assert len(re.findall(r"D03\*", paste.read_text())) == 2    # the 0603's two pads
