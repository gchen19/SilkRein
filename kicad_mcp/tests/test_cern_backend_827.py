"""#827: CERN's KiCad libraries as a CAD source. No network and nothing of CERN's:
a small library in the same layout is written here, and read as a clone and through
a git repository on disk."""
from __future__ import annotations

import errno
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
from silkrein.parts.extraction import generate_part
from silkrein.parts.footprints import CernBackend, FootprintQuery, cern_library
from silkrein.parts.footprints import registry as reg
from silkrein.parts.footprints.cern import footprint_copy
from silkrein.parts.footprints.cern_library import CernLibraryError, PinnedCommit, item_path
from silkrein.parts.footprints.package_reference import (
    PackageSpec,
    parse_ipc_name,
    query_from_footprint,
)
from silkrein.parts.footprints.parse import parse_kicad_mod
from silkrein.parts.symbols.symbol_pins import read_symbol_pins

COLUMNS = ("Part Number", "Manufacturer Part Number", "Manufacturer", "Status",
           "Part Description", "Device", "HelpURL", "LibSymbol", "LibFootprint")


def pin(number, name, etype):
    return (f'\t\t\t(pin {etype} line (at 0 0 0) (length 2.54) (name "{name}" (effects (font '
            f'(size 1.27 1.27)))) (number "{number}" (effects (font (size 1.27 1.27)))))\n')


def symbol(name, *pins):
    return (f'\t(symbol "{name}"\n\t\t(property "Reference" "IC" (at 0 0 0))\n'
            f'\t\t(property "Value" "${{DEVICE}}" (at 0 0 0))\n'
            f'\t\t(property "Footprint" "" (at 0 0 0))\n'
            f'\t\t(property "Description" "a (generic) one" (at 0 0 0))\n'
            f'\t\t(symbol "{name}_1_0"\n\t\t\t(text "${{DEVICE}} ${{Nothing}}" (at 0 0 0))\n'
            + "".join(pin(*p) for p in pins) + "\t\t)\n\t)\n")


def footprint(name, pads=3):
    body = "".join(
        f'\t(pad "{i}" smd rect (at {2.54 * i} 0) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste"))\n'
        for i in range(1, pads + 1))
    return (f'(footprint "{name}"\n\t(version 20241229)\n\t(generator "pcbnew")\n'
            f'\t(layer "F.Cu")\n\t(attr smd)\n'
            f'\t(fp_rect (start 0 -2) (end 11 2) (stroke (width 0.05) (type solid)) '
            f'(fill no) (layer "F.CrtYd"))\n{body}'
            f'\t(model "${{CERN_3DMODEL_DIR}}/{name}).stp"\n\t\t(offset (xyz 0 0 0))\n\t)\n)\n')


REGULATOR = (("1", "OUT", "power_in"), ("2", "GND", "power_in"), ("3", "6P4V2", "input"),
             ("4", "PGOOD", "output"), ("5", "EN", "input"))
ROWS = (
    # key, order code, maker, status, description, device, help, symbol, footprint
    ("REG1234DDA", "REG1234DDA", "TEXAS INSTRUMENTS", "None", "A regulator", "REG1234",
     r"\\server\secret\REG1234.pdf", "Regulators:REG1234", "ICs SMD:SOT-5 (a)"),
    ("OLD555D", "OLD555D", "TEXAS INSTRUMENTS", "Obsolete", "", "", "",
     "Regulators:REG1234", "ICs SMD:SOT-5 (a)"),
    ("DIODE20_h", "DIODE20", "ST", None, "", "", "", "Regulators:D", "ICs SMD:lying"),
    ("DIODE20_v", "DIODE20", "ST", None, "", "", "", "Regulators:D", "ICs SMD:standing"),
    ("PLUG9", "PLUG9", "3M", None, "", "", "", "Regulators:D [alt]", "ICs SMD:lying"),
    ("PLUG9", "PLUG9", "3M", None, "", "", "", "Regulators:D", "ICs SMD:lying"),
    ("GONE77", "GONE77", "3M", None, "", "", "", "Regulators:D", "ICs SMD:not there"),
    ("EVIL66", "EVIL66", "3M", None, "", "", "", "Regulators:D", "ICs SMD:../../../x"),
)


@pytest.fixture
def library(tmp_path) -> Path:
    root = tmp_path / "cern"
    (root / "SchLib").mkdir(parents=True)
    pretty = root / "PcbLib" / "ICs SMD.pretty"
    pretty.mkdir(parents=True)
    (root / "SchLib" / "Regulators.kicad_sym").write_text(
        '(kicad_symbol_lib\n\t(version 20241209)\n\t(generator "x")\n'
        + symbol("REG1234", *REGULATOR) + symbol("D", ("1", "A", "passive"), ("2", "K", "passive"))
        + symbol("D [alt]", ("1", "A", "passive"), ("2", "K", "passive")) + ")\n")
    for name, pads in (("SOT-5 (a)", 5), ("lying", 2), ("standing", 2)):
        (pretty / f"{name}.kicad_mod").write_text(footprint(name, pads))
    with closing(sqlite3.connect(root / "CERN.sqlite")) as con:
        cols = ", ".join(f'"{c}" varchar' for c in COLUMNS)
        con.execute(f'CREATE TABLE "Analog & Interface" ({cols})')
        con.executemany(
            f'INSERT INTO "Analog & Interface" VALUES ({",".join("?" * len(COLUMNS))})', ROWS)
        con.commit()
    return root


@pytest.fixture
def clone(library, monkeypatch) -> Path:
    monkeypatch.setenv(cern_library.ENV_VAR, str(library))
    return library


def fetch(tmp_path, mpn, **kw):
    maker = kw.pop("manufacturer", None)
    return CernBackend().fetch(FootprintQuery(mpn, maker, extra=kw), tmp_path / "out")


# --- which entry --------------------------------------------------------------

def test_an_order_code_is_found_with_its_reel_code(clone, tmp_path):
    art = fetch(tmp_path, "REG1234DDAR")
    assert art.ok and art.raw_metadata["matched_mpn"] == "REG1234DDA"
    assert art.symbol_path.name == "REG1234DDAR.kicad_sym"


@pytest.mark.parametrize("mpn", ["REG1234", "REG1234DGN", "REG12345DDA", "OLD555"])
def test_another_package_or_number_is_no_match(clone, tmp_path, mpn):
    art = fetch(tmp_path, mpn)
    assert not art.ok and f"no part {mpn!r}" in art.reason
    assert not (tmp_path / "out").exists()


def test_two_footprints_are_a_refusal_that_names_both(clone, tmp_path):
    art = fetch(tmp_path, "DIODE20")
    assert not art.ok
    for key in ("DIODE20_h", "DIODE20_v"):
        assert key in art.reason
        entry = fetch(tmp_path / key, "DIODE20", cern_part=f"Analog & Interface/{key}")
        assert entry.ok and entry.raw_metadata["cern_part"].endswith(key)
    assert fetch(tmp_path, "DIODE20", cern_part="DIODE20_v").kicad_mod_path.stem == "standing"
    assert "no entry 'DIODE20_x'" in fetch(tmp_path, "DIODE20", cern_part="DIODE20_x").reason


def test_an_entry_of_another_part_is_used_and_said(clone, tmp_path):
    meta = fetch(tmp_path, "REG1234DDA", cern_part="DIODE20_v").raw_metadata
    assert "is DIODE20, not REG1234DDA" in meta["warnings"][0]
    assert "warnings" not in fetch(tmp_path, "DIODE20", cern_part="DIODE20_v").raw_metadata


def test_an_alternate_drawing_of_one_symbol_is_no_second_part(clone, tmp_path):
    art = fetch(tmp_path, "PLUG9")
    assert art.ok and art.raw_metadata["symbol_id"] == "Regulators:D"


def test_what_cern_says_about_buying_it_is_passed_on(clone, tmp_path):
    assert "'Obsolete'" in fetch(tmp_path, "OLD555D").raw_metadata["warnings"][0]
    assert "warnings" not in fetch(tmp_path, "REG1234DDA").raw_metadata
    other = fetch(tmp_path, "REG1234DDA", manufacturer="Microchip").raw_metadata["warnings"]
    assert "TEXAS INSTRUMENTS" in other[0]
    assert "warnings" not in fetch(
        tmp_path, "REG1234DDA", manufacturer="Texas Instruments").raw_metadata


# --- our copy -----------------------------------------------------------------

def test_the_symbol_is_whole_and_says_nothing_cern_only_guessed(clone, tmp_path):
    res = reg.fetch_footprint("REG1234DDA", tmp_path / "mine.pretty", backend="cern")
    assert res.ok, res.reason
    types = {p.name: p.electrical_type for p in read_symbol_pins(res.symbol_path)}
    # OUT was power_in and PGOOD output; their names settle neither on this part.
    assert types == {"OUT": "unspecified", "GND": "power_in", "6P4V2": "input",
                     "PGOOD": "unspecified", "EN": "input"}
    text = res.symbol_path.read_text()
    assert "${" not in text and "secret" not in text
    assert '(property "Value" "REG1234DDA"' in text and '(text "REG1234 "' in text
    assert '(symbol "REG1234DDA_1_0"' in text and '(property "MPN" "REG1234DDA"' in text
    assert '(property "Footprint" "mine:REG1234DDA"' in text


def test_the_footprint_keeps_its_pads_and_loses_the_dead_3d_link(clone, tmp_path):
    art = fetch(tmp_path, "REG1234DDA")
    text = art.kicad_mod_path.read_text()
    assert "(model" not in text and text.startswith(f'(footprint "{art.kicad_mod_path.stem}"')
    assert [p.number for p in parse_kicad_mod(art.kicad_mod_path).pads] == list("12345")


def test_a_3d_model_that_is_not_cerns_is_kept():
    own = '(footprint "a"\n\t(model "${KICAD10_3DMODEL_DIR}/a.step")\n)\n'
    assert footprint_copy(own, "a") == own


def test_both_files_say_whose_they_are(clone, tmp_path):
    art = fetch(tmp_path, "REG1234DDA")
    for path in (art.symbol_path, art.kicad_mod_path):
        assert path.read_text().count("(c) CERN, CERN-OHL-P-2.0") == 1
    described = footprint_copy('(footprint "a" (layer "F.Cu") (descr "SOIC \\"wide\\""))', "a")
    assert '(descr "SOIC \\"wide\\"; CERN KiCad' in described


def test_source_commit_and_licence_are_recorded(clone, tmp_path):
    meta = fetch(tmp_path, "REG1234DDA").raw_metadata
    assert meta["license"] == "CERN-OHL-P-2.0" and meta["library"] == cern_library.URL
    assert "CERN" in meta["attribution"]


def test_cerns_own_files_are_not_written(clone, tmp_path):
    before = {p: p.read_bytes() for p in clone.rglob("*") if p.is_file()}
    assert fetch(tmp_path, "REG1234DDA").ok
    assert {p: p.read_bytes() for p in clone.rglob("*") if p.is_file()} == before


# --- the index is data ---------------------------------------------------------

def test_a_file_the_index_names_and_the_library_lacks_is_a_reason(clone, tmp_path):
    assert "not there" in fetch(tmp_path, "GONE77").reason


def test_an_index_entry_cannot_name_a_path(clone, tmp_path):
    assert "no library and item" in fetch(tmp_path, "EVIL66").reason
    for bad in ("..:x", "a/b:x", "lib:", "lib:..", ":x", "x"):
        with pytest.raises(CernLibraryError):
            item_path(bad, symbol=False)
    assert item_path("Logic:74/08", symbol=True) == "SchLib/Logic.kicad_sym"


def test_a_folder_without_an_index_and_off(tmp_path, monkeypatch):
    monkeypatch.setenv(cern_library.ENV_VAR, str(tmp_path))
    assert not CernBackend().available()[0]
    monkeypatch.setenv(cern_library.ENV_VAR, "off")
    assert CernBackend().available() == (False, "turned off by $SILKREIN_CERN_LIB")
    assert not fetch(tmp_path, "REG1234DDA").ok


# --- the pinned commit ---------------------------------------------------------

def git(root, *args):
    return subprocess.run(
        ("git", "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "commit.gpgsign=false", *args),
        cwd=root, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def upstream(library, monkeypatch):
    monkeypatch.setattr(cern_library, "_failed", {})
    git(library, "init", "-q")
    git(library, "config", "uploadpack.allowFilter", "true")
    git(library, "config", "uploadpack.allowAnySHA1InWant", "true")
    git(library, "add", "-A")
    git(library, "commit", "-q", "-m", "x")
    return library.as_uri(), git(library, "rev-parse", "HEAD")


def test_only_the_files_asked_for_are_downloaded(upstream, tmp_path):
    url, commit = upstream
    lib = PinnedCommit(tmp_path / "cache", url=url, commit=commit)
    rel = "PcbLib/ICs SMD.pretty/lying.kicad_mod"
    assert lib.read(rel).decode() == footprint("lying", 2)
    assert len(cern_library.index_rows(lib)) == len(ROWS)
    offline = PinnedCommit(tmp_path / "cache", url=url, commit=commit, offline=True)
    assert offline.available()[0] and offline.read(rel) == lib.read(rel)
    with pytest.raises(CernLibraryError, match="cat-file"):
        offline.read("PcbLib/ICs SMD.pretty/standing.kicad_mod")


def test_a_missing_file_is_not_taken_for_a_dead_network(upstream, tmp_path):
    lib = PinnedCommit(tmp_path / "cache", url=upstream[0], commit=upstream[1])
    with pytest.raises(CernLibraryError, match="has no file"):
        lib.read("PcbLib/none.kicad_mod")
    assert not cern_library._failed
    assert lib.read("PcbLib/ICs SMD.pretty/lying.kicad_mod")


def test_a_git_that_fails_is_not_a_file_that_is_missing(upstream, tmp_path, monkeypatch):
    lib = PinnedCommit(tmp_path / "cache", url=upstream[0], commit=upstream[1], offline=True)
    PinnedCommit(tmp_path / "cache", url=upstream[0], commit=upstream[1]).index()
    (lib.root / "library.git" / "HEAD").unlink()
    with pytest.raises(CernLibraryError, match="git ls-tree failed"):
        lib.read("PcbLib/ICs SMD.pretty/lying.kicad_mod")
    monkeypatch.setattr(cern_library.shutil, "which", lambda _name: None)
    assert "git is not installed" in lib.available()[1]


def test_a_failed_download_leaves_nothing_and_is_not_repeated_at_once(
        upstream, tmp_path, monkeypatch):
    lib = PinnedCommit(tmp_path / "cache", url=(tmp_path / "gone").as_uri(), commit=upstream[1])
    with pytest.raises(CernLibraryError, match="git fetch failed"):
        lib.read("CERN.sqlite")
    assert list(lib.root.iterdir()) == []
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: pytest.fail("tried again"))
    with pytest.raises(CernLibraryError, match=r"git fetch failed.*not tried again"):
        lib.read("CERN.sqlite")


def test_a_cache_that_cannot_be_made_is_a_reason(tmp_path, monkeypatch):
    """Of ``generate_part`` too: the sources after CERN are asked."""
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(cern_library, "_failed", {})
    monkeypatch.delenv(cern_library.ENV_VAR)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "file"))
    monkeypatch.setattr(cern_library.shutil, "which", lambda _name: "git")
    res = reg.fetch_footprint("REG1234DDA", tmp_path / "m.pretty", backend="cern")
    assert not res.ok and "cannot be written" in res.reason
    made = make(tmp_path, "REG1234DDA", allow_fetch=True, allow_extract=False)
    assert not made.ok and "cannot be written" in made.error
    assert not cern_library._failed                 # the network was not the trouble


def test_a_full_disk_is_a_reason_and_leaves_no_half_index(upstream, tmp_path, monkeypatch):
    lib = PinnedCommit(tmp_path / "cache", url=upstream[0], commit=upstream[1])
    lib.read("PcbLib/ICs SMD.pretty/lying.kicad_mod")

    def full(_self, _data):
        raise OSError(errno.ENOSPC, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(Path, "write_bytes", full)
        with pytest.raises(CernLibraryError, match="No space left"):
            lib.index()
    assert [p.name for p in lib.root.iterdir()] == ["library.git"]
    assert len(cern_library.index_rows(lib)) == len(ROWS)


def test_another_commit_is_never_served(upstream, tmp_path):
    lib = PinnedCommit(tmp_path / "cache", url=upstream[0], commit="0" * 40)
    with pytest.raises(CernLibraryError):
        lib.read("CERN.sqlite")


def test_offline_downloads_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv(cern_library.ENV_VAR)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: pytest.fail("ran a program"))
    art = CernBackend(offline=True).fetch(FootprintQuery("REG1234DDA"), tmp_path / "out")
    assert not art.ok and "not downloaded yet" in art.reason


# --- the cascade ---------------------------------------------------------------

def make(tmp_path, mpn, **kw):
    return generate_part(mpn, **{
        "out_dir": tmp_path / "out", "corpus_root": tmp_path / "corpus", "allow_fetch": False,
        "allow_kicad_lib": False, "allow_lcsc_fallback": False, "attach_3d": False, **kw})


def test_generate_part_takes_it_and_says_where_from(clone, tmp_path):
    res = make(tmp_path, "REG1234DDAR")
    assert res.ok and res.source == "cern", res.error
    assert res.verification["status"] == "unconfirmed" and res.estimated_cost_usd == 0
    assert any("CERN-OHL-P-2.0" in w for w in res.warnings)


def test_generate_part_goes_on_without_it(clone, tmp_path):
    assert "allow_cern=False" in make(tmp_path, "REG1234DDA", allow_cern=False).error
    refused = make(tmp_path, "DIODE20")
    assert not refused.ok and "DIODE20_v" in refused.error
    assert make(tmp_path, "DIODE20", cern_part="DIODE20_v").source == "cern"


def test_a_chosen_entry_wins_over_allow_cern_false(clone, tmp_path):
    chosen = {"cern_part": "DIODE20_v", "allow_cern": False}
    assert make(tmp_path, "DIODE20", **chosen).source == "cern"
    failed = make(tmp_path, "DIODE20", **{**chosen, "cern_part": "none such"})
    assert "no entry 'none such'" in failed.error and "allow_cern=False" not in failed.error


def test_it_is_asked_after_kicad_and_before_lcsc():
    order = reg.DEFAULT_BACKEND_ORDER
    assert order.index("kicad_builtin") < order.index("cern") < order.index("lcsc")
    assert isinstance(reg.get_backend("cern"), CernBackend)


def test_fetch_footprint_asks_cern_first_for_an_entry_of_cerns(clone, tmp_path):
    res = reg.fetch_footprint("DIODE20", tmp_path / "m.pretty", extra={"cern_part": "DIODE20_h"})
    assert res.ok and res.backend == "cern" and len(res.attempts) == 1


# --- IPC-7351 names, so that a part is compared with KiCad's -------------------

@pytest.mark.parametrize(("name", "spec"), [
    ("QFN65P500X500X100-21N-S325",
     PackageSpec("QFN", 20, (5.0, 5.0), 0.65, has_ep=True, ep_size_mm=(3.25, 3.25))),
    ("SON50P200X300X80-11N-R69X244",
     PackageSpec("DFN", 10, (2.0, 3.0), 0.5, has_ep=True, ep_size_mm=(0.69, 2.44))),
    ("SOIC127P600X175-8N", PackageSpec("SOIC", 8, pitch_mm=1.27)),   # 6.0 is over the leads
    ("SOP65P640X120-20N", PackageSpec("TSSOP", 20, pitch_mm=0.65)),
    ("SOP65P490X110-9N-R168X188",
     PackageSpec("MSOP", 8, pitch_mm=0.65, has_ep=True, ep_size_mm=(1.68, 1.88))),
    ("SOP50P810X120-48N", PackageSpec("TSSOP", 48, pitch_mm=0.5)),    # 1.2 mm high
    ("SOP65P780X200-20N", PackageSpec("SSOP", 20, pitch_mm=0.65)),    # 2.0 mm high
    ("SOT95P280X145-5N", PackageSpec("SOT-23", 5)),
    ("SOT65P210X110-3N", PackageSpec("SC-70", 3)),
    ("SOT460P700X180-3N", None),
    ("SOIC-8_3.9x4.9mm_P1.27mm", None),
    ("TPS65263RHBR", None),
])
def test_an_ipc_name_is_read(name, spec):
    assert parse_ipc_name(name) == spec


def test_a_footprint_with_an_ipc_name_can_be_looked_up(tmp_path):
    path = tmp_path / "SOT95P280X145-5N.kicad_mod"
    path.write_text(footprint(path.stem, 5))
    query = query_from_footprint(parse_kicad_mod(path))
    assert (query.family, query.pins) == ("SOT-23", 5)
