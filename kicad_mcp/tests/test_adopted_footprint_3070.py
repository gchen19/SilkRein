"""SR-3070 / SR-3071 / SR-3072 — what happens to an adopted vendor footprint.

Through the registered MCP tools with the real backends, offline: only DigiKey's
HTTP helpers and EasyEDA's converter are replaced. ``library_dir`` and
``fetch_footprint``'s ``extra`` are not MCP arguments, so those rows call the
function.
"""
from __future__ import annotations

import csv
import re
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from kicad_mcp.cli import KiCadCli
from kicad_mcp.extraction import generate_part
from kicad_mcp.footprints import FootprintArtifact, LCSCBackend, fetch_footprint
from kicad_mcp.footprints.mouser import MouserBackend
from tests.util.easyeda import in_process

from .test_generate_part_adopted_legacy_3066 import (
    PART,
    _args,
    _build_it,
    _bundle,
    _mock_builtin,
    _mock_digikey,
    _notes,
    _snapshot,
    _tool,
    _zip,
    needs_cli,
)
from .test_generate_part_backend_notes_3057 import (
    LEGACY,
    SYMBOL,
    _write,
    no_kicad_cli,
)

__all__ = ["no_kicad_cli"]  # a fixture

BACKENDS = ("digikey", "ultralibrarian", "kicad_builtin", "lcsc")
STEP = "ISO-10303-21;\nEND-ISO-10303-21;\n"


# --- SR-3070: fetch_footprint --------------------------------------------------

def _fetch(backend: str, tmp_path: Path, monkeypatch, mod: str = LEGACY) -> dict:
    monkeypatch.chdir(tmp_path)
    bundle = _bundle(tmp_path / "user", mod)
    kw = {"part_number": PART, "pretty_dir": str(tmp_path / "mine.pretty"),
          "backend": backend}
    if backend == "kicad_builtin":
        _mock_builtin(monkeypatch, tmp_path / "user" / "kicad", mod.encode())
    elif backend == "lcsc":
        kw["part_number"] = "C3070"
        lcsc = LCSCBackend(use_cache=False)
        lcsc._ask = in_process(MagicMock(**{
            "get_cad_data_of_component.return_value": {"title": "R"}}))
        with patch("kicad_mcp.footprints.lcsc.LCSCBackend", return_value=lcsc), \
             patch("easyeda2kicad.EasyedaSymbolImporter"), \
             patch("easyeda2kicad.EasyedaFootprintImporter"), \
             patch("easyeda2kicad.ExporterSymbolKicad") as sym, \
             patch("easyeda2kicad.ExporterFootprintKicad") as fp, \
             patch("easyeda2kicad.easyeda.easyeda_importer.Easyeda3dModelImporter",
                   side_effect=RuntimeError("no EasyEDA here")):
            sym.return_value.save_to_lib.side_effect = _write(SYMBOL)
            fp.return_value.export.side_effect = _write(mod)
            return _tool("fetch_footprint", **kw)
    else:
        _mock_digikey(monkeypatch, _zip(bundle), tmp_path)
    return _tool("fetch_footprint", **kw)


@needs_cli
@pytest.mark.parametrize("backend", BACKENDS)
def test_fetch_footprint_upgrades_what_it_adopts(backend, tmp_path, monkeypatch):
    neighbour = tmp_path / "mine.pretty" / "other.kicad_mod"
    neighbour.parent.mkdir()
    neighbour.write_text(LEGACY)
    out = _fetch(backend, tmp_path, monkeypatch)
    assert out["ok"], out
    mod = Path(out["kicad_mod_path"])
    assert mod.parent == neighbour.parent
    assert mod.read_text().startswith("(footprint"), out
    assert _notes(out["warnings"]) == []
    assert neighbour.read_text() == LEGACY
    built = _build_it(mod, tmp_path, monkeypatch)
    assert built.get("error") is None, built


@pytest.mark.parametrize("backend", BACKENDS)
def test_fetch_footprint_reports_what_it_cannot_upgrade(
        backend, no_kicad_cli, tmp_path, monkeypatch):
    out = _fetch(backend, tmp_path, monkeypatch)
    assert out["ok"], out
    mod = Path(out["kicad_mod_path"])
    notes = _notes(out["warnings"])
    assert len(notes) == 1, out["warnings"]
    assert f"kicad-cli fp upgrade {mod.parent}" in notes[0]  # not the scratch copy
    refused = _build_it(mod, tmp_path, monkeypatch)
    assert refused["error"] == "FootprintResolutionError", refused


@pytest.mark.parametrize("backend", BACKENDS)
def test_fetch_footprint_leaves_a_current_footprint_alone(
        backend, tmp_path, monkeypatch):
    current = LEGACY.replace("(module easyeda2kicad:R", '(footprint "R"', 1)
    out = _fetch(backend, tmp_path, monkeypatch, current)
    assert Path(out["kicad_mod_path"]).read_text() == current
    three_d = [w for w in out["warnings"] if w.startswith("3d: ")]
    assert len(three_d) == (backend == "lcsc"), out["warnings"]
    # The bundle holds two footprints (A and B) and its symbol names neither (#576).
    pick = [w for w in out["warnings"] if w.startswith("the bundle holds several")]
    assert len(pick) == (backend in ("digikey", "ultralibrarian")), out["warnings"]
    # About the symbol, which is not the subject here.
    about_symbol = [w for w in out["warnings"] if w.startswith("symbol: ")]
    assert sorted(out["warnings"]) == sorted([*pick, *three_d, *about_symbol])


def test_fetch_footprint_passes_the_bundle_warnings_on(tmp_path, monkeypatch):
    from kicad_mcp.footprints import digikey
    real = digikey._extract_ul_bundle
    monkeypatch.setattr(digikey, "_extract_ul_bundle", lambda *a, **k: (
        *real(*a, **k)[:3], ["bundle: two footprints"]))
    out = _fetch("ultralibrarian", tmp_path, monkeypatch)
    assert out["warnings"].count("bundle: two footprints") == 1


def test_a_symbol_only_stock_part_says_it_has_no_footprint(tmp_path, monkeypatch):
    _mock_builtin(monkeypatch, tmp_path / "user", LEGACY.encode())
    (tmp_path / "user/footprints/Mine.pretty/A.kicad_mod").unlink()
    out = _tool("fetch_footprint", part_number=PART, backend="kicad_builtin",
                pretty_dir=str(tmp_path / "mine.pretty"))
    assert out["ok"] and out["kicad_mod_path"] is None
    assert len(out["warnings"]) == 1 and "'Mine:A'" in out["warnings"][0], out


def test_a_failed_fetch_has_the_same_shape(tmp_path, monkeypatch):
    monkeypatch.setattr(MouserBackend, "available", lambda _self: (True, ""))
    out = _tool("fetch_footprint", part_number=PART, backend="mouser",
                pretty_dir=str(tmp_path / "mine.pretty"))
    assert not out["ok"] and out["warnings"] == []


@pytest.mark.parametrize("mod", [LEGACY, LEGACY.replace("\t(attr smd)\n", "")],
                         ids=["stated", "unstated"])
@pytest.mark.parametrize("cli", [pytest.param(True, marks=needs_cli), False])
def test_both_tools_leave_the_same_file_and_say_the_same(
        cli, mod, tmp_path, monkeypatch, request):
    if not cli:
        request.getfixturevalue("no_kicad_cli")
    kw = _args("digikey", tmp_path, monkeypatch, mod)
    part = _tool("generate_part", **kw)
    fetched = _tool("fetch_footprint", part_number=PART, backend="digikey",
                    pretty_dir=str(tmp_path / "mine.pretty"))
    a, b = Path(part["kicad_mod_path"]), Path(fetched["kicad_mod_path"])

    def said(out, mod):
        return [w.replace(str(mod.parent), "DIR").replace(mod.name, "FILE")
                for w in out["warnings"] if w.startswith("footprint: ")]
    assert said(part, a) == said(fetched, b)
    assert len(said(part, a)) == (0 if cli else 1)
    texts = [re.sub(r'\(uuid "[^"]*"\)', "", m.read_text().replace(m.stem, "X"))
             for m in (a, b)]
    assert texts[0] == texts[1]


@needs_cli
def test_fetch_footprint_into_the_bundle_keeps_the_original(tmp_path):
    original = tmp_path / "b" / "fp.pretty" / f"{PART}.kicad_mod"
    original.parent.mkdir(parents=True)
    original.write_text(LEGACY)
    before = _snapshot(tmp_path)
    for _again in range(2):
        res = fetch_footprint(PART, original.parent, backend="ultralibrarian",
                              extra={"ul_bundle": str(tmp_path / "b")})
        assert res.ok and res.kicad_mod_path == original
        assert before.items() <= _snapshot(tmp_path).items()
        assert len(_notes(res.to_dict()["warnings"])) == 1
    other = original.with_name("A.kicad_mod")  # now the first member found
    other.write_text(LEGACY.replace("value V", "value A"))
    before |= _snapshot(original.parent)
    res = fetch_footprint(PART, original.parent, backend="ultralibrarian",
                          extra={"ul_bundle": str(tmp_path / "b")})
    assert before.items() >= {k: v for k, v in _snapshot(original.parent).items()
                              if k.endswith(".kicad_mod")}.items()
    assert any("was not overwritten" in w for w in res.warnings), res.warnings


# --- SR-3071: the caller's own bundle files ------------------------------------

def _flat(root: Path, mod: str = LEGACY, stem: str = PART) -> Path:
    """A bundle whose files sit where the backend would write them."""
    (root / f"{stem}.pretty").mkdir(parents=True, exist_ok=True)
    (root / f"{stem}.pretty" / f"{stem}.kicad_mod").write_text(mod)
    (root / f"{stem}.kicad_sym").write_text(SYMBOL)
    (root / f"{stem}.step").write_text(STEP)
    return root


def _ul(bundle: Path, out: Path, **kw) -> dict:
    return dict(part_number=PART, ul_bundle=str(bundle), out_dir=str(out),
                allow_fetch=False, allow_extract=False, allow_kicad_lib=False,
                allow_lcsc_fallback=False, **kw)


CURRENT = LEGACY.replace("(module easyeda2kicad:R", '(footprint "R"', 1)


@pytest.mark.parametrize("mod", [LEGACY, CURRENT], ids=["legacy", "current"])
@pytest.mark.parametrize("how", ["same", "symlink", "hardlink", "linked_dir"])
def test_the_callers_files_are_never_written(how, mod, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = _flat(tmp_path / "user", mod)
    out = bundle if how == "same" else tmp_path / "out"
    if how == "linked_dir":
        out.symlink_to(bundle)
    elif how != "same":
        (out / f"{PART}.pretty").mkdir(parents=True)
        for f in [p for p in bundle.rglob("*") if p.is_file()]:
            link = out / f.relative_to(bundle)
            (link.symlink_to if how == "symlink" else link.hardlink_to)(f)
    before = _snapshot(bundle)
    res = _tool("generate_part", **_ul(bundle, out))
    assert res["ok"], res["error"]
    assert _snapshot(bundle) == before
    assert Path(res["kicad_mod_path"]).samefile(bundle / f"{PART}.pretty/{PART}.kicad_mod")
    assert Path(res["kicad_sym_path"]).samefile(bundle / f"{PART}.kicad_sym")
    assert res["kicad_3d_path"] is None
    skipped = [w for w in res["warnings"] if w.startswith("3d: ")]
    assert len(skipped) == 1 and f"{PART}.step was not attached" in skipped[0]
    assert "the bundle's own file" in skipped[0]


def test_no_model_is_looked_up_for_a_callers_file_without_a_step(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = _flat(tmp_path / "user")
    (bundle / f"{PART}.step").unlink()
    before = _snapshot(bundle)
    res = _tool("generate_part", **_ul(bundle, bundle))
    assert _snapshot(bundle) == before
    assert sum("no 3D model was looked up" in w for w in res["warnings"]) == 1


def test_attach_3d_false_skips_nothing_and_says_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = _flat(tmp_path / "user", CURRENT)
    before = _snapshot(bundle)
    res = _tool("generate_part", **_ul(bundle, bundle, attach_3d=False))
    assert _snapshot(bundle) == before
    assert not any("own file" in w or w.startswith("3d: ") for w in res["warnings"])


def test_another_file_of_the_bundle_at_an_output_path_is_kept(tmp_path, monkeypatch):
    """The first member of each kind is A's; the output path holds the part's."""
    monkeypatch.chdir(tmp_path)
    bundle = _flat(tmp_path / "user", CURRENT)
    _flat(bundle, CURRENT.replace("value V", "value A"), stem="A")
    (bundle / "A.kicad_sym").write_text(SYMBOL.replace('"R"', '"A"'))
    (bundle / "A.step").write_text(STEP + " ")
    before = _snapshot(bundle)
    res = _tool("generate_part", **_ul(bundle, bundle))
    assert res["ok"], res["error"]
    assert _snapshot(bundle) == before
    kept = [w for w in res["warnings"] if "another file of the bundle" in w]
    assert len(kept) == 3, res["warnings"]
    for name in (f"{PART}.kicad_mod", f"{PART}.kicad_sym", f"{PART}.step"):
        assert sum(name in w for w in kept) == 1
    assert f"footprint member '{PART}.kicad_mod'" in res["warnings"][0]


@needs_cli
def test_a_copy_inside_the_bundle_is_ours_and_is_attached(tmp_path, monkeypatch):
    """The output paths are free: full service, originals as they were; the
    second run finds the first one's output there and keeps it."""
    monkeypatch.chdir(tmp_path)
    bundle = _bundle(tmp_path / "user")
    (bundle / "KiCADv5" / "s.step").write_text(STEP)
    before = _snapshot(bundle)
    first = _tool("generate_part", **_ul(bundle, bundle))
    text = Path(first["kicad_mod_path"]).read_text()
    assert text.startswith("(footprint") and "(model " in text
    assert before.items() <= _snapshot(bundle).items()
    after = _snapshot(bundle)
    second = _tool("generate_part", **_ul(bundle, bundle))
    assert second["ok"] and second["kicad_mod_path"] == first["kicad_mod_path"]
    assert _snapshot(bundle) == after


def test_a_copy_outside_the_bundle_still_gets_its_model(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = _flat(tmp_path / "user")
    before = _snapshot(bundle)
    res = _tool("generate_part", **_ul(bundle, tmp_path / "out"))
    assert _snapshot(bundle) == before
    assert "(model " in Path(res["kicad_mod_path"]).read_text()
    assert Path(res["kicad_3d_path"]).is_file()


def test_the_library_copy_of_a_callers_file_gets_the_model(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle, lib = _flat(tmp_path / "user"), tmp_path / "lib"
    before = _snapshot(bundle)
    res = generate_part(**_ul(bundle, bundle), library_dir=lib)
    assert res.ok
    assert _snapshot(bundle) == before
    copy = lib / "kicad_mcp_generated.pretty" / f"{PART}.kicad_mod"
    assert "${KICAD10_3DMODEL_DIR}/kicad_mcp_generated.3dshapes" in copy.read_text()


@pytest.mark.parametrize("out", ["bundle", "elsewhere"])
def test_a_library_that_is_the_bundle_is_not_written(out, tmp_path, monkeypatch):
    """``library_dir`` + namespace make every shared path a bundle file."""
    monkeypatch.chdir(tmp_path)
    bundle = _flat(tmp_path / "user", CURRENT)
    (bundle / f"{PART}.3dshapes").mkdir()
    (bundle / f"{PART}.step").rename(bundle / f"{PART}.3dshapes" / f"{PART}.step")
    before = _snapshot(bundle)
    res = generate_part(
        **_ul(bundle, bundle if out == "bundle" else tmp_path / "out"),
        library_dir=bundle, footprint_lib_namespace=PART)
    assert res.ok
    assert before.items() <= _snapshot(bundle).items()
    assert sum(w.startswith("library: ") for w in res.warnings) == 2, res.warnings


# --- SR-3072: the mount type of a footprint that states none -------------------

UNSTATED = LEGACY.replace("\t(attr smd)\n", "")
_SMD = "\t(pad {} smd rect (at {} 0) (size 0.8 0.9) (layers F.Cu F.Paste F.Mask))\n"
_THT = ("\t(pad {} thru_hole circle (at {} 0) (size 0.8 0.8) (drill 0.4) "
        "(layers *.Cu *.Mask))\n")
_HEAD = UNSTATED[:UNSTATED.index("\t(pad ")]


def _fp(*pads: str) -> str:
    return _HEAD + "".join(p.format(n, x) for x, (p, n) in enumerate(
        zip(pads[::2], pads[1::2], strict=True))) + ")"


CASES = {  # source, mount after upgrade, how many notes about the mount
    "smd": (UNSTATED, "(attr smd)", 0),
    "tht": (_fp(_THT, "1", _THT, "2"), "(attr through_hole)", 0),
    "thermal_vias": (_fp(_SMD, "1", _SMD, "2", _SMD, "3", _THT, "3"), "(attr smd)", 1),
    "tht_with_tab": (_fp(_THT, "1", _THT, "2", _SMD, "3"), "(attr through_hole)", 1),
    "every_land_drilled": (
        _fp(_SMD, "1", _THT, "1", _SMD, "2", _THT, "2"), "(attr through_hole)", 1),
    "stated_tht": (LEGACY.replace("(attr smd)", "(attr through_hole)"),
                   "(attr through_hole)", 0),
    "stated_virtual": (LEGACY.replace("(attr smd)", "(attr virtual)"),
                       "(attr exclude_from_pos_files exclude_from_bom)", 0),
    "attr_only_in_text": (UNSTATED.replace(
        "\t(fp_text ref", '\t(descr "a (attr through_hole) (pad 9 thru_hole b")\n'
        "\t(fp_text ref", 1), "(attr smd)", 0),
}


def _own_attrs(mod: Path) -> list[str]:
    return [ln.strip() for ln in mod.read_text().splitlines()
            if ln.strip().startswith("(attr ")]


def _mount_notes(out: dict) -> list[str]:
    return [w for w in out["warnings"] if "states no (attr" in w]


def _adopt(tool: str, tmp_path: Path, monkeypatch, mod: str) -> dict:
    if tool == "fetch_footprint":
        return _fetch("digikey", tmp_path, monkeypatch, mod)
    return _tool("generate_part", **_args(tool, tmp_path, monkeypatch, mod))


@needs_cli
@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("tool", [
    "ultralibrarian", "digikey", "kicad_builtin", "fetch_footprint"])
def test_the_mount_comes_from_the_pads_unless_stated(
        tool, case, tmp_path, monkeypatch):
    src, attr, notes = CASES[case]
    out = _adopt(tool, tmp_path, monkeypatch, src)
    mod = Path(out["kicad_mod_path"])
    assert mod.read_text().startswith("(footprint")
    assert _own_attrs(mod) == [attr], out["warnings"]
    said = _mount_notes(out)
    assert len(said) == notes, out["warnings"]
    if case == "every_land_drilled":
        assert "no row in an SMD-only pick-and-place" in said[0]


@pytest.mark.parametrize("tool", ["ultralibrarian", "fetch_footprint"])
def test_without_kicad_cli_the_mark_survives_a_later_upgrade(
        tool, tmp_path, monkeypatch):
    with pytest.MonkeyPatch.context() as mp:
        from kicad_mcp import cli
        mp.setenv("PATH", str(tmp_path))
        mp.delenv("KICAD_BIN", raising=False)
        mp.setattr(cli, "_POSIX_FALLBACK_PATHS", ())
        out = _adopt(tool, tmp_path, monkeypatch, UNSTATED)
    mod = Path(out["kicad_mod_path"])
    assert mod.read_text() == UNSTATED.replace("\t(pad 1", "\t(attr smd)\n\t(pad 1", 1)
    assert len(_notes(out["warnings"])) == 1 and not _mount_notes(out)
    try:
        KiCadCli().upgrade_footprint_library(mod.parent)
    except FileNotFoundError:
        return  # no kicad-cli on this box: the file is right as far as it goes
    assert _own_attrs(mod) == ["(attr smd)"]


@pytest.mark.parametrize("case,attrs,notes", [
    ("smd", ["(attr smd)"], 0), ("tht", [], 0),
    ("every_land_drilled", [], 1), ("stated_virtual", ["(attr virtual)"], 0)])
def test_a_current_footprint_with_no_attr(case, attrs, notes, tmp_path, monkeypatch):
    src = CASES[case][0].replace("(module easyeda2kicad:R", '(footprint "R"', 1)
    out = _tool("generate_part", **_args("ultralibrarian", tmp_path, monkeypatch, src))
    mod = Path(out["kicad_mod_path"])
    assert _own_attrs(mod) == attrs
    assert len(_mount_notes(out)) == notes
    if case != "smd":
        assert mod.read_text() == src


def test_a_callers_own_unmarked_footprint_is_reported_not_marked(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = _flat(tmp_path / "user", CURRENT.replace("\t(attr smd)\n", ""))
    before = _snapshot(bundle)
    res = _tool("generate_part", **_ul(bundle, bundle, attach_3d=False))
    assert _snapshot(bundle) == before
    assert sum("was not marked smd" in w for w in res["warnings"]) == 1


@needs_cli
@pytest.mark.parametrize("form", ["legacy", "current"])
def test_the_part_has_a_row_in_an_smd_only_placement_file(
        form, tmp_path, monkeypatch):
    src = UNSTATED if form == "legacy" else UNSTATED.replace(
        "(module easyeda2kicad:R", '(footprint "R"', 1)
    out = _adopt("ultralibrarian", tmp_path, monkeypatch, src)
    built = _build_it(Path(out["kicad_mod_path"]), tmp_path, monkeypatch)
    assert built.get("error") is None, built
    pos = tmp_path / "b.csv"
    subprocess.run(
        ["kicad-cli", "pcb", "export", "pos", "--smd-only", "--format", "csv",
         "-o", str(pos), str(tmp_path / "b.kicad_pcb")],
        check=True, capture_output=True, stdin=subprocess.DEVNULL)
    assert len(list(csv.DictReader(pos.open()))) == 2  # R1, R2


def test_the_lcsc_backends_own_verdict_is_not_second_guessed(tmp_path, monkeypatch):
    """It normalised its file; a note it made is passed on once, not repeated."""
    def fetch(_self, _query, out_dir):
        mod = Path(out_dir) / "C1.pretty" / "C1.kicad_mod"
        mod.parent.mkdir(parents=True)
        mod.write_text(CURRENT)
        return FootprintArtifact(
            ok=True, source="lcsc", kicad_mod_path=mod,
            raw_metadata={"lcsc_id": "C1", "footprint_format_note": "attr: no"})
    monkeypatch.setattr(LCSCBackend, "available", lambda _self: (True, ""))
    monkeypatch.setattr(LCSCBackend, "fetch", fetch)
    monkeypatch.chdir(tmp_path)
    part = _tool("generate_part", **_ul(tmp_path, tmp_path / "out") | {
        "ul_bundle": None, "allow_lcsc_fallback": True})
    got = _tool("fetch_footprint", part_number="C1", backend="lcsc",
                pretty_dir=str(tmp_path / "mine.pretty"))
    assert part["warnings"].count("attr: no") == 1
    assert got["warnings"] == ["attr: no"]


