"""SR-3047 — a fetched LCSC part's mount comes from all its pads, and the fetch
changes no other file in the ``.pretty``.

``_derive_attr`` called a footprint through-hole for one plated pad, so every
USB-C receptacle and thermal-via QFN fetched from LCSC lost its row in ``pcb
export pos --smd-only``; and the format upgrade ran over the whole directory.

Offline: only EasyEDA's converter is replaced, by one that writes footprint
text in ``easyeda2kicad``'s own form. ``LCSCBackend.fetch`` is the entry point.
"""
from __future__ import annotations

import csv
import re
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from kicad_mcp.cli import KiCadCli
from kicad_mcp.footprints import FootprintQuery, LCSCBackend
from kicad_mcp.footprints.lcsc import _derive_attr
from kicad_mcp.footprints.library import mount_from_pads
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.util.easyeda import in_process

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not installed")


def _smd(number: object, x: float) -> str:
    return (f"\t(pad {number} smd rect (at {x:.2f} 0.00 0.00) (size 0.300 1.000)"
            f" (layers F.Cu F.Paste F.Mask))\n")


def _tht(number: object, x: float) -> str:
    return (f"\t(pad {number} thru_hole circle (at {x:.2f} 3.00 0.00)"
            f" (size 1.000 1.000) (layers *.Cu *.Mask)(drill 0.6))\n")


def _hole(x: float) -> str:  # easyeda2kicad's KI_HOLE: "thru_hole", no number
    return (f'\t(pad "" thru_hole circle (at {x:.2f} 6.00) (size 0.65 0.65)'
            f" (drill 0.65) (layers *.Cu *.Mask))\n")


def _legacy(name: str, pads: str, attr: str = "\t(attr through_hole)\n") -> str:
    return (f"(module easyeda2kicad:{name} (layer F.Cu) (tedit 5DC5F6A4)\n{attr}"
            "\t(fp_text reference REF** (at 0.000 -4.000) (layer F.SilkS)\n"
            "\t\t(effects (font (size 1 1) (thickness 0.15)))\n\t)\n"
            "\t(fp_text value V (at 0.000 8.000) (layer F.Fab)\n"
            "\t\t(effects (font (size 1 1) (thickness 0.15)))\n\t)\n"
            f"{pads})")


# The LCSC C165948 shape: 12 signals, 4 separately numbered plated shell legs,
# 2 locating holes.
_USB_C = ("".join(_smd(f"S{i}", i * 0.5) for i in range(12))
          + "".join(_tht(i, i * 2.0) for i in range(1, 5)) + _hole(0) + _hole(5))
_QFN_EP = ("".join(_smd(i, i * 0.5) for i in range(1, 18))
           + "".join(_tht(17, 10 + i * 1.5) for i in range(9)))
_SMD_PEGS = _smd(1, 0) + _smd(2, 1) + _hole(0) + _hole(5)
_DIP = "".join(_tht(i, i * 2.54) for i in range(1, 9))
_THT_TAB = _tht(1, 0) + _tht(2, 2.54) + _tht(3, 5.08) + _smd(4, 0)

PARTS = {"usb_c": (_USB_C, "smd"), "qfn_thermal_vias": (_QFN_EP, "smd"),
         "smd_with_pegs": (_SMD_PEGS, "smd"), "dip": (_DIP, "through_hole"),
         "tht_with_smd_tab": (_THT_TAB, "through_hole")}


def _fetch(out_dir: Path, text: str, lcsc_id: str = "C1"):
    def export(path: str, _model_dir: str) -> None:
        Path(path).write_text(text, encoding="utf-8")

    backend = LCSCBackend(use_cache=False)
    backend._ask = in_process(MagicMock())
    with patch("easyeda2kicad.EasyedaSymbolImporter"), \
         patch("easyeda2kicad.EasyedaFootprintImporter"), \
         patch("easyeda2kicad.ExporterSymbolKicad"), \
         patch("easyeda2kicad.ExporterFootprintKicad") as exporter, \
         patch("easyeda2kicad.easyeda.easyeda_importer.Easyeda3dModelImporter",
               side_effect=RuntimeError("offline")):
        exporter.return_value.export.side_effect = export
        art = backend.fetch(FootprintQuery(part_number=lcsc_id), out_dir)
    assert art.ok, art.reason
    return art


def _attr(path: Path) -> str | None:
    m = re.search(r"\(attr ([^)]*)\)", path.read_text(encoding="utf-8"))
    return m.group(1) if m else None


@needs_cli
@pytest.mark.parametrize("part", sorted(PARTS))
def test_fetched_part_has_the_mount_of_its_pads(part, tmp_path):
    pads, mount = PARTS[part]
    art = _fetch(tmp_path, _legacy(part, pads))
    assert "footprint_format_note" not in art.raw_metadata
    assert art.kicad_mod_path.read_text(encoding="utf-8").startswith("(footprint ")
    assert _attr(art.kicad_mod_path) == mount


def _cpl_refs(pcb: Path, *, smd_only: bool) -> set[str]:
    out = pcb.with_suffix(".smd.csv" if smd_only else ".all.csv")
    res = KiCadCli().export_pos(pcb, out, smd_only=smd_only)
    assert res.ok, res.stderr
    with out.open(newline="", encoding="utf-8") as fh:
        return {row["Ref"] for row in csv.DictReader(fh)}


@needs_cli
@pytest.mark.parametrize("part", sorted(PARTS))
def test_fetched_part_is_in_the_pick_and_place_its_mount_says(
        part, tmp_path, monkeypatch):
    from kicad_mcp.server import build_pcb

    pads, mount = PARTS[part]
    lib = tmp_path / "lib"
    # One id per part: build_pcb caches a footprint by its lib:name.
    lcsc_id = f"C{sorted(PARTS).index(part) + 1}"
    mod = _fetch(lib, _legacy(part, pads), lcsc_id).kicad_mod_path
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(lib))
    nums = sorted({p.number for p in parse_kicad_mod(mod).pads if p.number})
    pcb = tmp_path / "b.kicad_pcb"
    out = build_pcb(out_path=str(pcb), spec={
        "parts": [
            {"ref": "J1", "value": "v", "symbol": "Connector_Generic:Conn_01x02",
             "footprint": f"{lcsc_id}:{lcsc_id}"},
            {"ref": "R1", "value": "1k", "footprint": "0603"}],  # control
        "nets": [{"name": "A", "nodes": [["J1", nums[0]], ["R1", "1"]]},
                 {"name": "B", "nodes": [["J1", nums[1]], ["R1", "2"]]}]})
    assert out.get("ok", True), out

    assert _cpl_refs(pcb, smd_only=False) == {"J1", "R1"}
    assert _cpl_refs(pcb, smd_only=True) == ({"J1", "R1"} if mount == "smd" else {"R1"})


@needs_cli
def test_fetch_changes_no_other_file_in_the_pretty(tmp_path):
    lib = tmp_path / "C1.pretty"
    lib.mkdir()
    (lib / "legacy.kicad_mod").write_text(_legacy("legacy", _SMD_PEGS), encoding="utf-8")
    (lib / "v6.kicad_mod").write_text(
        '(footprint "v6" (version 20211014) (generator pcbnew)\n  (layer "F.Cu")\n'
        '  (attr smd)\n)\n', encoding="utf-8")
    before = {p.name: p.read_bytes() for p in lib.iterdir()}

    art = _fetch(tmp_path, _legacy("C1", _SMD_PEGS))

    assert art.kicad_mod_path.read_text(encoding="utf-8").startswith("(footprint ")
    after = {p.name: p.read_bytes() for p in lib.iterdir()}
    assert after.pop("C1.kicad_mod")
    assert after == before


@needs_cli
def test_an_unreadable_neighbour_does_not_stop_the_upgrade(tmp_path):
    """``fp upgrade`` over the directory gave up (rc 2) on the first bad file."""
    lib = tmp_path / "C1.pretty"
    lib.mkdir()
    (lib / "broken.kicad_mod").write_text("(module broken (layer F.Cu", encoding="utf-8")
    art = _fetch(tmp_path, _legacy("C1", _SMD_PEGS))
    assert "footprint_format_note" not in art.raw_metadata
    assert art.kicad_mod_path.read_text(encoding="utf-8").startswith("(footprint ")


def test_without_kicad_cli_the_file_is_noted_and_its_mount_still_set(
        tmp_path, monkeypatch):
    """The legacy form's pad numbers are bare, not quoted."""
    import kicad_mcp.cli as cli_mod

    class _NoCli:
        def __init__(self):
            msg = "kicad-cli not found"
            raise FileNotFoundError(msg)

    monkeypatch.setattr(cli_mod, "KiCadCli", _NoCli)
    art = _fetch(tmp_path, _legacy("C1", _USB_C))
    assert "kicad-cli not found" in art.raw_metadata["footprint_format_note"]
    assert art.kicad_mod_path.read_text(encoding="utf-8").startswith("(module ")
    assert _attr(art.kicad_mod_path) == "smd"


@pytest.mark.parametrize(("attr", "pads", "want"), [
    # Agrees with the pads: kept, other flags too.
    ("smd exclude_from_bom", '(pad "1" smd rect)', "smd exclude_from_bom"),
    # Contradicts them: only the mount word changes.
    ("through_hole exclude_from_bom", '(pad "1" smd rect)', "smd exclude_from_bom"),
    ("smd", '(pad "1" thru_hole circle)', "through_hole"),
    # States no mount: gains one.
    ("exclude_from_bom", '(pad "1" smd rect)', "smd exclude_from_bom"),
    # Nothing soldered: whatever was there stays.
    ("smd", "", "smd"),
    ("through_hole", '(pad "" np_thru_hole circle)', "through_hole"),
])
def test_an_attr_already_present(attr, pads, want, tmp_path):
    art = _fetch(tmp_path, f'(footprint "C1"\n\t(layer "F.Cu")\n\t(attr {attr})\n\t{pads}\n)')
    assert _attr(art.kicad_mod_path) == want


@needs_cli
@pytest.mark.parametrize("flag", ["smd", "through_hole"])
def test_a_part_drilled_in_every_land_keeps_its_source_flag(flag, tmp_path):
    pads = "".join(_smd(i, i * 2.0) + _tht(i, i * 2.0) for i in range(1, 5))
    art = _fetch(tmp_path, _legacy("p", pads, f"\t(attr {flag})\n"))
    assert art.kicad_mod_path.read_text(encoding="utf-8").startswith("(footprint ")
    assert _attr(art.kicad_mod_path) == flag


def test_a_generated_part_drilled_in_every_land_still_states_a_mount():
    """No source flag to fall back on, so the shared rule must answer."""
    assert mount_from_pads([("1", _S), ("1", _T), ("2", _S), ("2", _T)]) == "smd"


def _pads(*pads: tuple[str, str]) -> str:
    return "\n".join(f'(pad "{n}" {kind} circle (at 0 0))' for n, kind in pads)


_S, _T, _N, _C = "smd", "thru_hole", "np_thru_hole", "connect"


@pytest.mark.parametrize(("text", "mount"), [
    ("", None),
    (_pads(("", _N), ("", _N)), None),
    (_pads(("1", _N)), None),
    # Pads without a number vote only when no pad has one.
    (_pads(("", _S)), "smd"),
    (_pads(("", _T)), "through_hole"),
    (_pads(("", _S), ("", _T)), None),
    (_pads(("1", _S), *[("", _T)] * 4), "smd"),
    (_pads(("1", _T), *[("", _S)] * 4), "through_hole"),
    # Castellated: all plated half-holes.
    ('(pad "1" thru_hole oval (at 0 0) (property pad_prop_castellated))',
     "through_hole"),
    # A hole in every SMD land (Pico, SOT-227): the pads do not say ...
    (_pads(("1", _S), ("1", _T), ("2", _S), ("2", _T)), None),
    # ... nor with a hole-only number, a paste aperture or a peg beside them;
    (_pads(("1", _S), ("1", _T), ("2", _S), ("2", _T), ("3", _T)), None),
    (_pads(("1", _S), ("1", _T), ("2", _S), ("2", _T), ("", _S), ("", _N)), None),
    # one land without a hole, or mostly hole-only numbers, and they do again.
    (_pads(("1", _S), ("1", _T), ("2", _S)), "smd"),
    (_pads(("1", _S), ("1", _T), ("2", _T)), "through_hole"),
    # Edge-connector fingers are not soldered.
    (_pads(("1", _C), ("2", _C)), None),
    (_pads(("1", _C), ("2", _C), ("3", _T)), "through_hole"),
    # An escaped quote in a number does not hide the pad.
    (r'(pad "a\"b" smd rect)', "smd"),
    # Bare (KiCad-5) numbers.
    ("(pad 1 smd rect)\n(pad A12 smd rect)\n(pad 3 thru_hole circle)", "smd"),
])
def test_derive_attr_edges(text, mount):
    assert _derive_attr(text) == mount
