"""#59 — no part or footprint generator writes over a library file it did not write itself,
or that was changed since. The result goes beside it, and the two files fit each other.

Through the registered MCP tools. ``library_dir`` and the 3D attach's own arguments are not
MCP arguments, so those rows call the function.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path

import pytest

from kicad_mcp import server
from kicad_mcp.extraction import generate_part

from .test_generate_part_adopted_legacy_3066 import PART, _args, _tool
from .test_generate_part_backend_notes_3057 import _generate_part as _lcsc

THEIRS_SYM = ('(kicad_symbol_lib\n\t(version 20251024)\n\t(generator "kicad_symbol_editor")\n'
              + "".join(f'\t(symbol "{n}"\n\t\t(property "Reference" "U" (at 0 0 0))\n\t)\n'
                        for n in ("MINE_A", "MINE_B")) + ")\n")
ONE_SYM = THEIRS_SYM.replace(
    '\t(symbol "MINE_B"\n\t\t(property "Reference" "U" (at 0 0 0))\n\t)\n', "")
THEIRS_MOD = '(footprint "MINE"\n\t(layer "F.Cu")\n\t(descr "drawn by hand")\n)\n'
LM358 = {"part_number": "LM358", "allow_fetch": False, "allow_extract": False,
         "allow_lcsc_fallback": False, "allow_cern": False}


def _make(maker: str, tmp_path: Path, monkeypatch) -> dict:
    """One call of a generator into ``out``: ``{"sym": path | None, "mod": path, "warnings"}``."""
    out = tmp_path / "out"
    if maker == "checkpoint":
        got = _tool("generate_part", **LM358, out_dir=str(out), attach_3d=False)
    elif maker == "connector":
        got = _tool("generate_connector", family="JST_PH", pincount=4, out_dir=str(out))
    elif maker == "lcsc":
        got = _lcsc(out, attach_3d=False)
    elif maker in FOOTPRINT_TOOLS:
        args = {"name": "FP", "out_dir": str(out / "FP.pretty"), **FOOTPRINT_TOOLS[maker]}
        got = asyncio.run(server.mcp._tool_manager.call_tool(f"generate_footprint_{maker}", args))
    elif maker == "fetch":
        kw = _once(tmp_path, monkeypatch, "ultralibrarian")
        got = _tool("fetch_footprint", part_number=PART, pretty_dir=str(out / "L.pretty"),
                    backend="ultralibrarian", ul_bundle=kw["ul_bundle"])
    else:
        got = _tool("generate_part", **_once(tmp_path, monkeypatch, maker))
    assert got["ok"], got
    sym = got.get("kicad_sym_path") or got.get("symbol_path")
    return {"sym": Path(sym) if sym else None, "warnings": got["warnings"],
            "mod": Path(got.get("kicad_mod_path") or got["path"])}


_ONCE: dict[Path, dict] = {}


def _once(tmp_path: Path, monkeypatch, tier: str) -> dict:
    """:func:`_args` makes its bundle, so it can run only once in a test."""
    if tmp_path not in _ONCE:
        _ONCE[tmp_path] = _args(tier, tmp_path, monkeypatch)
    return _ONCE[tmp_path]


FOOTPRINT_TOOLS = {
    "twopad": {"body_length_mm": 1.6, "body_width_mm": 0.8, "pad_length_mm": 0.8,
               "pad_width_mm": 0.95, "pad_pitch_mm": 1.55},
    "soic": {"pincount": 8, "pitch_mm": 1.27, "pad_length_mm": 1.5, "pad_width_mm": 0.6,
             "pad_span_mm": 5.4, "body_length_mm": 3.9, "body_width_mm": 4.9},
    "qfn": {"pincount": 16, "pitch_mm": 0.5, "pad_length_mm": 0.8, "pad_width_mm": 0.25,
            "pad_span_mm": 2.9, "body_size_mm": 3.0},
    "dip": {"pincount": 8},
    "bga": {"rows": 3, "cols": 3, "pitch_mm": 0.8, "ball_diameter_mm": 0.4},
}
PARTS = ("checkpoint", "connector", "lcsc", "ultralibrarian", "ultralibrarian_zip", "digikey",
         "kicad_builtin", "fetch")
ONE = ("connector", "lcsc", "ultralibrarian", "kicad_builtin")
MAKERS = (*PARTS, *FOOTPRINT_TOOLS)


def _files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".fetch_scratch" not in str(p)}


def _said(warnings: list[str], path: Path) -> list[str]:
    return [w for w in warnings if f"{path} was not overwritten" in w]


def _footprint_property(sym: Path) -> str:
    return re.search(r'"Footprint"\s+"([^"]*)"', sym.read_text())[1]


@pytest.mark.parametrize("maker,sym_text", [
    *((m, THEIRS_SYM) for m in MAKERS), *((m, ONE_SYM) for m in ONE)],
    ids=[*MAKERS, *(f"{m}-one_symbol" for m in ONE)])
def test_a_users_file_is_kept_and_the_result_goes_beside_it(
        maker, sym_text, tmp_path, monkeypatch):
    """The names come from a first run; then both are somebody else's files."""
    first = _make(maker, tmp_path, monkeypatch)
    for p in (tmp_path / "out").rglob("*.provenance.json"):
        p.unlink()
    if first["sym"]:
        first["sym"].write_text(sym_text)
    first["mod"].write_text(THEIRS_MOD)

    again = _make(maker, tmp_path, monkeypatch)
    assert first["mod"].read_text() == THEIRS_MOD
    assert again["mod"] == first["mod"].with_name(f"{first['mod'].stem}_silkrein.kicad_mod")
    assert "(pad " in again["mod"].read_text()
    assert len(_said(again["warnings"], first["mod"])) == 1, again["warnings"]
    if first["sym"]:
        assert first["sym"].read_text() == sym_text
        assert again["sym"] == first["sym"].with_name(f"{first['sym'].stem}_silkrein.kicad_sym")
        assert "MINE" not in again["sym"].read_text()
        assert len(_said(again["warnings"], first["sym"])) == 1, again["warnings"]
        # The symbol names the footprint beside it. KiCad's own names KiCad's; the vendors'
        # here have no such property, and the warning says what to set it to.
        if maker in ("checkpoint", "connector"):
            assert _footprint_property(again["sym"]).endswith(f":{again['mod'].stem}")
        elif maker != "kicad_builtin":
            assert [w for w in again["warnings"] if f":{again['mod'].stem}'" in w]

    # The same call once more finds its own files: nothing piles up.
    files = _files(tmp_path / "out")
    third = _make(maker, tmp_path, monkeypatch)
    assert (third["sym"], third["mod"]) == (again["sym"], again["mod"])
    assert _files(tmp_path / "out").keys() == files.keys()


@pytest.mark.parametrize("maker", MAKERS)
def test_our_own_file_is_replaced_until_somebody_edits_it(maker, tmp_path, monkeypatch):
    first = _make(maker, tmp_path, monkeypatch)
    files = _files(tmp_path / "out")
    again = _make(maker, tmp_path, monkeypatch)
    assert (again["sym"], again["mod"]) == (first["sym"], first["mod"])
    assert _files(tmp_path / "out").keys() == files.keys()
    assert not [w for w in again["warnings"] if "not overwritten" in w]

    edited = first["mod"].read_text() + "\n"
    first["mod"].write_text(edited)
    after = _make(maker, tmp_path, monkeypatch)
    assert first["mod"].read_text() == edited
    assert after["mod"].stem == f"{first['mod'].stem}_silkrein"
    assert after["sym"] == first["sym"]
    [said] = _said(after["warnings"], first["mod"])
    assert "it was changed after SilkRein wrote it" in said
    if maker in ("checkpoint", "connector"):     # the one symbol follows the footprint
        assert _footprint_property(after["sym"]).endswith("_silkrein")


@pytest.mark.parametrize("link", [os.symlink, os.link], ids=["symlink", "hardlink"])
def test_a_link_is_not_written_through(link, tmp_path, monkeypatch):
    first = _make("connector", tmp_path, monkeypatch)
    theirs = tmp_path / "theirs.kicad_sym"
    theirs.write_text(THEIRS_SYM)
    first["sym"].unlink()
    link(theirs, first["sym"])
    again = _make("connector", tmp_path, monkeypatch)
    assert theirs.read_text() == THEIRS_SYM
    assert "link" in _said(again["warnings"], first["sym"])[0]


def test_a_link_to_nothing_is_not_followed(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    (out / "JST_PH_4.kicad_sym").symlink_to(tmp_path / "elsewhere.kicad_sym")
    got = _make("connector", tmp_path, monkeypatch)
    assert not (tmp_path / "elsewhere.kicad_sym").exists()
    assert got["sym"].name == "JST_PH_4_silkrein.kicad_sym"


def test_a_read_only_or_broken_file_is_kept(tmp_path, monkeypatch):
    first = _make("connector", tmp_path, monkeypatch)
    first["mod"].chmod(0o444)                     # ours, but protected since
    first["sym"].write_bytes(b"\xff\xfe not a library")
    again = _tool("generate_connector", family="JST_PH", pincount=4, pitch_mm=2.1,
                  out_dir=str(tmp_path / "out"))
    assert "read-only" in _said(again["warnings"], first["mod"])[0]
    assert first["sym"].read_bytes() == b"\xff\xfe not a library"
    assert again["kicad_sym_path"] != str(first["sym"])


def test_an_earlier_output_without_a_note(tmp_path, monkeypatch):
    """From before there were notes. When it is exactly what is drawn now, nothing in it is
    anybody else's; otherwise it cannot be told from the user's file."""
    first = _make("connector", tmp_path, monkeypatch)
    for p in (tmp_path / "out").rglob("*.provenance.json"):
        p.unlink()
    first["sym"].write_text(first["sym"].read_text().replace("silkrein", "x"))
    first["sym"].write_text(first["sym"].read_text() + " ")
    again = _make("connector", tmp_path, monkeypatch)
    assert again["mod"] == first["mod"]
    assert again["sym"] != first["sym"]


def test_two_parts_of_one_name(tmp_path, monkeypatch):
    """``A/B`` and ``A_B`` are two order codes with one file name."""
    kw = _args("ultralibrarian", tmp_path, monkeypatch)
    one = _tool("generate_part", **{**kw, "part_number": "AB/1"})
    two = _tool("generate_part", **{**kw, "part_number": "AB_1"})
    assert one["kicad_mod_path"].endswith("AB_1.kicad_mod")
    assert two["kicad_mod_path"].endswith("AB_1_silkrein.kicad_mod")
    assert "it is the file of AB/1, not of AB_1" in "".join(two["warnings"])
    for got, number in ((one, "AB/1"), (two, "AB_1")):
        assert _tool("generate_part", **{**kw, "part_number": number})[
            "kicad_mod_path"] == got["kicad_mod_path"]


def test_two_makers_of_one_number(tmp_path, monkeypatch):
    kw = _args("ultralibrarian", tmp_path, monkeypatch)
    ti = _tool("generate_part", **kw, manufacturer="Texas Instruments")
    st = _tool("generate_part", **kw, manufacturer="STMicroelectronics")
    assert st["kicad_mod_path"] != ti["kicad_mod_path"]
    same = _tool("generate_part", **kw, manufacturer="TI")
    assert same["kicad_mod_path"] == ti["kicad_mod_path"]


def test_a_sidecar_that_is_somebody_elses_is_not_written(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    theirs = out / "JST_PH_4.provenance.json"
    theirs.write_text('{"mine": 1}')
    first = _make("connector", tmp_path, monkeypatch)
    _make("connector", tmp_path, monkeypatch)
    assert theirs.read_text() == '{"mine": 1}'
    assert first["sym"].name == "JST_PH_4.kicad_sym"


# --- 3D models ---------------------------------------------------------------

def _model(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _with_step(tmp_path: Path, monkeypatch, **kw):
    args = _once(tmp_path, monkeypatch, "ultralibrarian")
    bundle = Path(args["ul_bundle"])
    _model(bundle / "m.step", "ISO-10303-21; the bundle's")
    monkeypatch.chdir(tmp_path)
    return generate_part(PART, out_dir=tmp_path / "out", ul_bundle=bundle, allow_fetch=False,
                         allow_extract=False, allow_lcsc_fallback=False, allow_kicad_lib=False,
                         allow_cern=False, **kw)


def test_a_step_file_of_that_name_is_kept(tmp_path, monkeypatch):
    theirs = _model(tmp_path / "out" / f"{PART}.step", "my enclosure")
    for _ in range(2):
        got = _with_step(tmp_path, monkeypatch)
        assert got.ok and theirs.read_text() == "my enclosure"
        assert got.kicad_3d_path == theirs.with_name(f"{PART}_silkrein.step")
        assert f"${{KIPRJMOD}}/{PART}_silkrein.step" in got.kicad_mod_path.read_text()
        # the attach is our own edit: the next run still knows the footprint
        assert got.kicad_mod_path.stem == PART
    assert len(list((tmp_path / "out").glob("*.step"))) == 2


def test_the_looked_up_model_does_not_replace_a_file_of_its_name(tmp_path, monkeypatch):
    from kicad_mcp.extraction.generate_part import GeneratePartResult, _attach_3d_to_result
    from kicad_mcp.threed.index import ModelEntry
    got = _with_step(tmp_path, monkeypatch, attach_3d=False)
    stock = _model(tmp_path / "stock" / "SOIC-8.step", "the model")
    theirs = _model(tmp_path / "out" / "SOIC-8.step", "mine")
    entry = ModelEntry(stem="SOIC-8", path=stock, library="L", source="kicad_bundled")
    res = GeneratePartResult(ok=True, part_number=PART, kicad_mod_path=got.kicad_mod_path,
                             family_canonical="SOIC-8")
    monkeypatch.setattr("silkrein.parts.threed.resolve", lambda *_a, **_k: type(
        "R", (), {"entry": entry, "candidates_tried": ()})())
    for _ in range(2):
        _attach_3d_to_result(res, out_root=tmp_path / "out", library_dir=None,
                             footprint_lib_namespace="ns", threed_index={"SOIC-8": [entry]})
        assert theirs.read_text() == "mine"
        assert res.kicad_3d_path.name == "SOIC-8_silkrein.step"
        assert res.kicad_3d_path.read_text() == "the model"
    theirs.write_text("the model")      # the same model: that file serves
    _attach_3d_to_result(res, out_root=tmp_path / "out", library_dir=None,
                         footprint_lib_namespace="ns", threed_index={"SOIC-8": [entry]})
    assert res.kicad_3d_path == theirs


# --- the shared library ------------------------------------------------------

def test_the_shared_library_keeps_a_users_footprint(tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    theirs = lib / "ns.pretty" / f"{PART}.kicad_mod"
    theirs.parent.mkdir(parents=True)
    theirs.write_text(THEIRS_MOD)
    step = _model(lib / "ns.3dshapes" / f"{PART}.step", "my enclosure")
    for _ in range(2):
        got = _with_step(tmp_path, monkeypatch, library_dir=lib, footprint_lib_namespace="ns")
        assert got.ok and theirs.read_text() == THEIRS_MOD
        assert step.read_text() == "my enclosure"
        assert len(_said(got.warnings, theirs)) == 1
        name = f"{PART}_silkrein"
        ours = theirs.with_name(f"{name}.kicad_mod").read_text()
        assert f"ns.3dshapes/{PART}_silkrein.step" in ours
        entry = json.loads((lib / "catalog.json").read_text())["parts"][PART]
        assert entry["footprint_name"] == name
    assert len(list(theirs.parent.glob("*.kicad_mod"))) == 2


def test_the_shared_symbol_names_the_shared_footprint(tmp_path):
    lib = tmp_path / "lib"
    args = {**LM358, "attach_3d": False, "library_dir": lib, "footprint_lib_namespace": "ns"}
    first = generate_part(**args, out_dir=tmp_path / "a")
    shared = lib / "ns.pretty" / first.kicad_mod_path.name
    shared.write_text(THEIRS_MOD)
    got = generate_part(**args, out_dir=tmp_path / "b")
    assert shared.read_text() == THEIRS_MOD
    assert _footprint_property(got.kicad_sym_path) == f"ns:{shared.stem}"
    assert _footprint_property(lib / "ns.kicad_sym") == f"ns:{shared.stem}_silkrein"


# --- fetch_footprint's own sidecar -------------------------------------------

def test_an_old_sidecar_does_not_say_whether_the_file_was_edited(tmp_path, monkeypatch):
    first = _make("fetch", tmp_path, monkeypatch)
    side = first["mod"].with_name(f"{PART}.provenance.json")
    data = json.loads(side.read_text())
    assert data["files"]["kicad_mod"] == first["mod"].name      # as before #59
    side.write_text(json.dumps({k: v for k, v in data.items() if k != "written"}))
    first["mod"].write_text(THEIRS_MOD)
    _make("fetch", tmp_path, monkeypatch)
    assert first["mod"].read_text() == THEIRS_MOD


def _fetch(tmp_path, monkeypatch, number: str = PART, **kw) -> dict:
    bundle = _once(tmp_path, monkeypatch, "ultralibrarian")["ul_bundle"]
    got = _tool("fetch_footprint", part_number=number, backend="ultralibrarian",
                pretty_dir=str(tmp_path / "out" / "L.pretty"), ul_bundle=bundle, **kw)
    assert got["ok"], got
    return got


def test_the_record_of_a_kept_file_is_kept_too(tmp_path, monkeypatch):
    """Where the first part came from is in the sidecar; the second part's goes beside its own
    file."""
    one = _fetch(tmp_path, monkeypatch, "AB/1", manufacturer="M1")
    before = json.loads(Path(one["provenance_path"]).read_text())
    for _ in range(2):
        two = _fetch(tmp_path, monkeypatch, "AB_1", manufacturer="M2")
        assert json.loads(Path(one["provenance_path"]).read_text()) == before
        mod = Path(two["kicad_mod_path"])
        assert two["provenance_path"] == str(mod.with_suffix(".provenance.json"))
        record = json.loads(Path(two["provenance_path"]).read_text())
        assert (record["part_number"], record["manufacturer"]) == ("AB_1", "M2")
        assert record["files"]["kicad_mod"] == mod.name == "AB_1_silkrein.kicad_mod"
    assert _fetch(tmp_path, monkeypatch, "AB/1", manufacturer="M1")["kicad_mod_path"] == one[
        "kicad_mod_path"]


@pytest.mark.parametrize("text", ['{"mine": 1}', "my own notes"])
@pytest.mark.parametrize("linked", [False, True])
def test_a_fetch_keeps_somebody_elses_file_of_the_sidecars_name(
        text, linked, tmp_path, monkeypatch):
    side = tmp_path / "out" / "L.pretty" / f"{PART}.provenance.json"
    theirs = _model(tmp_path / "theirs.txt" if linked else side, text)
    if linked:
        side.parent.mkdir(parents=True)
        side.symlink_to(theirs)
    paths = []
    for _ in range(3):
        got = _fetch(tmp_path, monkeypatch)
        assert theirs.read_text() == text
        assert len(_said(got["warnings"], side)) == 1
        record = json.loads(Path(got["provenance_path"]).read_text())
        assert record["files"]["kicad_mod"] == Path(got["kicad_mod_path"]).name
        paths.append((got["provenance_path"], got["kicad_mod_path"]))
    assert paths[1] == paths[2]


def test_a_text_that_is_no_sidecar_is_not_written(tmp_path, monkeypatch):
    theirs = _model(tmp_path / "out" / "JST_PH_4.provenance.json", "my own notes")
    _make("connector", tmp_path, monkeypatch)
    assert theirs.read_text() == "my own notes"


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="needs a file this user may not read")
def test_a_file_that_may_not_be_read_is_kept(tmp_path, monkeypatch):
    first = Path(_fetch(tmp_path, monkeypatch)["kicad_mod_path"])
    first.chmod(0)
    try:
        again = _fetch(tmp_path, monkeypatch)
    finally:
        first.chmod(0o644)
    assert again["kicad_mod_path"] == str(first.with_name(f"{PART}_silkrein.kicad_mod"))
    assert len(_said(again["warnings"], first)) == 1


# --- a backend that works in a directory of its own ---------------------------

def test_the_models_path_in_a_fetched_footprint_is_where_the_model_went(tmp_path):
    """``easyeda2kicad`` writes the model's whole path into the footprint."""
    from kicad_mcp.extraction.generate_part_sources import PartRequest, _bring_out
    from kicad_mcp.footprints import FootprintArtifact
    work, out = tmp_path / "work", tmp_path / "out"
    wrl = _model(work / "3dmodels" / "M.wrl", "theirs")
    mod = _model(work / "C1.pretty" / "C1.kicad_mod", f'(footprint "C1" (model "{wrl}"))')
    mine = _model(out / "3dmodels" / "M.wrl", "mine")
    art = _bring_out(PartRequest("C1", out), FootprintArtifact(
        ok=False, source="lcsc", kicad_mod_path=mod, reason=f"stopped after {mod}"), work)
    assert mine.read_text() == "mine"
    assert art.kicad_mod_path == out / "C1.pretty" / "C1.kicad_mod"
    beside = mine.with_name("M_silkrein.wrl")
    assert beside.read_text() == "theirs"
    assert f'(model "{beside}")' in art.kicad_mod_path.read_text()
    assert art.reason == f"stopped after {art.kicad_mod_path}"


def test_a_drawn_model_does_not_replace_one_of_its_name(tmp_path):
    from kicad_mcp.threed import FootprintSpec, generate_and_attach
    mod = _model(tmp_path / "R.kicad_mod", THEIRS_MOD)
    mine = _model(tmp_path / "R.wrl", "mine")
    for _ in range(2):
        got = generate_and_attach(FootprintSpec(family_canonical="0603"), mod)
        assert got.ok and mine.read_text() == "mine"
        assert got.wrl_path == tmp_path / "R_silkrein.wrl"
        assert _said(list(got.warnings), mine)
