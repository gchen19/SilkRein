"""#571 — the solar fixtures said "the real board's connectivity" and were not.

18 of the board's nets were split in ``solar_charger_full``: the extractor computed the
pins of a ``(mirror …)`` symbol on the wrong side (U3, J2), did not join a label drawn in
the middle of a wire (``MCU_RESET``, ``PREVGL``), and the committed specs had gone stale
(``MCU_LPUART_TX`` / ``_RX``). Nothing compared them with KiCad.

The one-symbol sheets below ask kicad-cli what the rule is, then hold the extractor to it.
"""
from __future__ import annotations

import importlib.util
import itertools
import json
import shutil
from pathlib import Path

import pytest

_PKG = Path(__file__).resolve().parents[1]
_CORPUS = _PKG / "tests" / "datasets" / "hand_authored_references"
_ROOT_SCH = _PKG.parent / "solar_charger" / "solar_charger.kicad_sch"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")

_FONT = "(effects (font (size 1.27 1.27)))"
_ROOT = "00000000-0000-4000-8000-000000000000"
#: Library-local (Y-up) pin tips, asymmetric in both axes so that no rotation or
#: mirror maps the pair onto itself.
_PINS = {"1": (-7.62, 2.54), "2": (5.08, 5.08)}
_LIB = (
    '(lib_symbols (symbol "T:P" (exclude_from_sim no) (in_bom yes) (on_board yes)'
    f' (property "Reference" "R" (at 0 0 0) {_FONT}) (property "Value" "P" (at 0 0 0) {_FONT})'
    ' (symbol "P_1_1" ' + " ".join(
        f'(pin passive line (at {x} {y} 0) (length 2.54) (name "N{n}" {_FONT})'
        f' (number "{n}" {_FONT}))' for n, (x, y) in _PINS.items()) + ")))")


class _Sheet:
    """A minimal flat ``.kicad_sch`` of two-pin parts, wires and labels."""

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._items: list[str] = []

    def _uuid(self) -> str:
        return f'(uuid "00000000-0000-4000-8000-{next(self._ids):012x}")'

    def part(self, ref: str, x: float, y: float, rot: int = 0,
             mirror: str | None = None) -> None:
        flip = f"(mirror {mirror})" if mirror else ""
        props = " ".join(f'(property "{k}" "{v}" (at {x} {y} 0) {_FONT})'
                         for k, v in (("Reference", ref), ("Value", "P"), ("Footprint", "")))
        self._items.append(
            f'(symbol (lib_id "T:P") (at {x} {y} {rot}) {flip} (unit 1) (in_bom yes)'
            f" (on_board yes) (dnp no) {self._uuid()} {props}"
            f' (instances (project "t" (path "/{_ROOT}" (reference "{ref}") (unit 1)))))')

    def wire(self, a: tuple[float, float], b: tuple[float, float]) -> None:
        self._items.append(f"(wire (pts (xy {a[0]} {a[1]}) (xy {b[0]} {b[1]}))"
                           f" (stroke (width 0) (type default)) {self._uuid()})")

    def label(self, text: str, at: tuple[float, float], kind: str = "label") -> None:
        shape = "" if kind == "label" else "(shape input)"
        self._items.append(f'({kind} "{text}" {shape} (at {at[0]} {at[1]} 0) {_FONT}'
                           f" {self._uuid()})")

    def write(self, path: Path) -> Path:
        path.write_text(
            '(kicad_sch (version 20250114) (generator "test") (generator_version "9.0")'
            f' (uuid "{_ROOT}") (paper "A4") {_LIB} ' + "\n".join(self._items)
            + ' (sheet_instances (path "/" (page "1"))))', encoding="utf-8")
        return path


def _extracted(sch: Path) -> set[frozenset]:
    from kicad_mcp.authoring.sch_extractor import extract_spec
    return {frozenset(map(tuple, n["nodes"])) for n in extract_spec(sch)["nets"]}


def _kicad(sch: Path) -> set[frozenset]:
    from silkroute.core.authoring.netlist_partition import export_netlist
    from silkroute.schematic.authoring.sch_to_spec import kicad_nets

    import kicad_mcp  # noqa: F401 — puts the silkroute packages on the path
    return set(kicad_nets(export_netlist(sch)).values())


def _tip(pin: str, rot: int, mirror: str | None) -> tuple[float, float]:
    """Pin offset on the sheet: flip Y, rotate, THEN mirror on the screen."""
    x, y = _PINS[pin][0], -_PINS[pin][1]
    for _ in range(rot // 90):
        x, y = y, -x
    return (-x if mirror == "y" else x), (-y if mirror == "x" else y)


# --- the extractor -----------------------------------------------------------


@needs_cli
@pytest.mark.parametrize("mirror", [None, "x", "y"])
@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_a_mirrored_symbols_pins_are_where_kicad_puts_them(tmp_path, rot, mirror):
    """Both parts carry the pose; a label pair on the tips joins each pin to its twin.
    At 90 / 270 mirroring before the rotation would put the tips elsewhere."""
    sheet = _Sheet()
    for ref, x in (("A1", 101.6), ("B1", 152.4)):
        sheet.part(ref, x, 101.6, rot, mirror)
        for pin in _PINS:
            dx, dy = _tip(pin, rot, mirror)
            sheet.label(f"P{pin}", (round(x + dx, 4), round(101.6 + dy, 4)))
    sch = sheet.write(tmp_path / "t.kicad_sch")
    want = {frozenset({("A1", pin), ("B1", pin)}) for pin in _PINS}
    assert _kicad(sch) == want
    assert _extracted(sch) == want


def _two_parts_and_a_wire(run: tuple[float, float]) -> tuple[_Sheet, tuple, tuple]:
    """``A1`` and ``B1``, and a wire through A1.1's level from ``run[0]`` to ``run[1]``
    mm off its tip. Returns the sheet and the tips of A1.1 and B1.1."""
    sheet = _Sheet()
    sheet.part("A1", 101.6, 101.6)
    sheet.part("B1", 152.4, 152.4)
    dx, dy = _tip("1", 0, None)
    a, b = ((round(c + dx, 4), round(c + dy, 4)) for c in (101.6, 152.4))
    sheet.wire(*((round(a[0] + d, 4), a[1]) for d in run))
    return sheet, a, b


@needs_cli
@pytest.mark.parametrize("kind", ["label", "global_label", "hierarchical_label"])
def test_a_label_in_the_middle_of_a_wire_joins_it(tmp_path, kind):
    sheet, a, b = _two_parts_and_a_wire((0, -20.32))
    sheet.label("X", (round(a[0] - 10.16, 4), a[1]), kind)
    sheet.label("X", b, kind)
    sch = sheet.write(tmp_path / "t.kicad_sch")
    assert frozenset({("A1", "1"), ("B1", "1")}) in _kicad(sch)
    assert _extracted(sch) == _kicad(sch)


@needs_cli
def test_a_pin_in_the_middle_of_a_wire_does_not_join_it(tmp_path):
    """The control: the join is the label's, not anything's that touches a wire."""
    sheet, a, b = _two_parts_and_a_wire((10.16, -10.16))
    sheet.label("X", (round(a[0] - 10.16, 4), a[1]))
    sheet.label("X", b)
    sch = sheet.write(tmp_path / "t.kicad_sch")
    assert frozenset({("A1", "1")}) in _kicad(sch)
    assert _extracted(sch) == _kicad(sch)


# --- the fixtures ------------------------------------------------------------


@pytest.fixture(scope="module")
def gen():
    spec = importlib.util.spec_from_file_location(
        "gen_solar_571", _PKG / "scripts" / "gen_solar_charger_fixtures.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _committed(name: str) -> dict:
    return json.loads((_CORPUS / name / "spec.json").read_text(encoding="utf-8"))


_LARGE = {"solar_mcu_display": 63, "solar_charger_pd": 47, "solar_charger_full": 90}


def test_the_committed_fixtures_are_what_the_generator_writes(gen):
    """The three had drifted from the sheets with nothing red. Regenerate with
    ``kicad_mcp/scripts/gen_solar_charger_fixtures.py``."""
    built = gen.build()
    assert {n: len(s["nets"]) for n, s in built.items()} == _LARGE
    assert [n for n, s in built.items() if s != _committed(n)] == []


@needs_cli
def test_the_committed_fixtures_connect_what_kicad_connects(gen):
    """Read from the committed files, so it holds whatever the extractor does."""
    gen.verify({name: _committed(name) for name in _LARGE})


@needs_cli
@pytest.mark.parametrize("name", sorted(_LARGE))
def test_the_check_refuses_a_split_and_a_merged_net(gen, name):
    from silkroute.core.authoring.netlist_partition import export_netlist
    nl = export_netlist(_ROOT_SCH)

    split = _committed(name)
    gnd = next(n for n in split["nets"] if n["name"] == "GND")
    split["nets"].append({"name": "Net-(cut)", "nodes": [gnd["nodes"].pop()]})
    diff = gen.partition_diff(split, nl)
    assert [row[0] for row in diff["kicad_only"]] == ["GND"]
    assert [row[0] for row in diff["spec_only"]] == ["GND", "Net-(cut)"]

    merged = _committed(name)
    nets = {n["name"]: n for n in merged["nets"]}
    nets["GND"]["nodes"] += nets["+3V0"]["nodes"]
    merged["nets"].remove(nets["+3V0"])
    diff = gen.partition_diff(merged, nl)
    assert [row[0] for row in diff["kicad_only"]] == ["+3V0", "GND"]
    assert [row[0] for row in diff["spec_only"]] == ["GND"]


@needs_cli
def test_the_generator_stops_before_writing_a_wrong_fixture(gen, monkeypatch):
    built = {name: _committed(name) for name in _LARGE}
    built["solar_charger_pd"]["nets"] = [
        n for n in built["solar_charger_pd"]["nets"] if n["name"] != "VBUS"]
    monkeypatch.setattr(gen, "build", lambda: built)
    monkeypatch.setattr(gen.Path, "write_text",
                        lambda *a, **k: pytest.fail("wrote a fixture KiCad disagrees with"))
    monkeypatch.setattr("sys.argv", ["gen_solar_charger_fixtures.py"])
    with pytest.raises(SystemExit, match="solar_charger_pd: kicad_only VBUS"):
        gen.main()
