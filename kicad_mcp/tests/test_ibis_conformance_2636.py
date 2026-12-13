"""SR-2636 — what the IBIS reader does with what it does not model, the
``ibischk`` rules it repeats, and the redistributable public sample files.

Runs in CI: no ``ibischk`` needed. The cross-check against ``ibischk`` itself
is ``test_ibischk_crosscheck_2636.py`` (opt-in, ``IBISCHK_BIN``).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis import ibis_derive as derive
from kicad_mcp.analysis.ibis import (
    UNSUPPORTED_MODEL_KEYWORDS,
    dump_ibis,
    parse_ibis,
    parse_ibis_text,
    parse_number,
    supported_view,
)
from kicad_mcp.analysis.ibis_conformance import (
    IGNORED_KEYWORD_REASONS,
    explain_keywords,
)
from kicad_mcp.analysis.ibis_reflection import describe_ibis
from kicad_mcp.analysis.ibischk import parse_ibischk_output

DATA = Path(__file__).parent / "data" / "ibis"
PUBLIC = DATA / "public"

# file → ([IBIS Ver], components, pins, models, selectors, I-V rows, V-t rows)
# ibischk8 8.0.0 passes every one of these files except
# no_r_l_c_pin_columns.ibs, whose [File Name] still says sterm.ibs (E1014).
_PUBLIC = {
    "bird57ex.ibs": ("3.2", 1, 3, 1, 0, 285, 200),
    "bushold.ibs": ("3.2", 1, 3, 1, 0, 44, 0),
    "cbt.ibs": ("3.0", 1, 24, 3, 0, 44, 0),
    "dclamptr.ibs": ("3.2", 1, 3, 1, 0, 44, 0),
    "diff_pecl_term.ibs": ("3.2", 1, 6, 3, 0, 44, 0),
    "ideal_driver.ibs": ("4.1", 1, 1, 1, 0, 8, 0),
    "no_r_l_c_pin_columns.ibs": ("3.2", 1, 3, 1, 0, 0, 0),
    "sample1.ibs": ("3.2", 1, 231, 14, 1, 2530, 3200),
    "sample2.ibs": ("3.2", 1, 63, 7, 1, 1136, 1264),
    "sterm.ibs": ("3.2", 1, 3, 1, 0, 0, 0),
}


def _hdr(body: str, name: str = "t.ibs") -> str:
    return f"[IBIS Ver] 3.2\n[File Name] {name}\n[File Rev] 1\n{body}[End]\n"


_IO = ("[Model] M\nModel_type {mtype}\nC_comp 1p 1p 1p\n"
       "[Voltage Range] 3.3 3.0 3.6\n"
       "[Pulldown]\n-3.3 -1m -1m -1m\n0 0 0 0\n3.3 {last} 1m 1m\n")


# --- the public samples (redistributable; PROVENANCE.txt) ------------------

def test_every_public_sample_is_pinned_and_licensed():
    on_disk = {p.name for p in PUBLIC.glob("*.ibs")}
    assert on_disk == set(_PUBLIC)
    notes = (PUBLIC / "PROVENANCE.txt").read_text()
    assert "MIT License" in notes
    for name in _PUBLIC:
        assert name in notes


@pytest.mark.parametrize("name", sorted(_PUBLIC))
def test_public_sample_parses_counts_and_round_trips(name):
    ver, n_comp, n_pins, n_models, n_sel, iv_rows, vt_rows = _PUBLIC[name]
    f = parse_ibis(PUBLIC / name)
    assert f.header["ibis_ver"] == ver and f.ended
    assert len(f.components) == n_comp
    assert sum(len(c.pins) for c in f.components) == n_pins
    assert len(f.models) == n_models
    assert len(f.model_selectors) == n_sel
    assert sum(len(t.rows) for m in f.models.values()
               for t in m.iv.values()) == iv_rows
    assert sum(len(w.rows) for m in f.models.values()
               for w in m.rising_waveforms + m.falling_waveforms) == vt_rows
    e1014 = ("[File Name] says 'sterm.ibs' but the file read is "
             "'no_r_l_c_pin_columns.ibs' (ibischk E1014)")
    expected = [e1014] if name == "no_r_l_c_pin_columns.ibs" else []
    assert f.warnings == expected
    assert supported_view(parse_ibis_text(dump_ibis(f))) == supported_view(f)


def test_public_samples_carry_the_keywords_the_reader_names():
    seen: dict[str, set[str]] = {}
    for name in _PUBLIC:
        for kw in explain_keywords(parse_ibis(PUBLIC / name)):
            seen.setdefault(kw, set()).add(name)
    assert {"[Add Submodel]", "[Submodel]", "[External Model]", "[R Series]",
            "[Series MOSFET]", "[On]", "[Off]", "[Series Pin Mapping]",
            "[Series Switch Groups]"} <= set(seen)


def test_public_external_model_is_refused_by_name():
    f = parse_ibis(PUBLIC / "ideal_driver.ibs")
    assert f.unsupported() == {"VHDLAMS-DRV": ["[External Model]"]}
    r = derive.driver_numbers(f.models["VHDLAMS-DRV"], z0_ohm=50.0)
    assert r["ok"] is False and "[External Model]" in r["error"]


# --- keyword decisions ------------------------------------------------------

@pytest.mark.parametrize("path", sorted(
    [*DATA.glob("*.ibs"), *PUBLIC.glob("*.ibs")], key=lambda p: p.name))
def test_every_read_past_keyword_has_a_decision(path):
    decisions = explain_keywords(parse_ibis(path))
    undecided = {k: v for k, v in decisions.items()
                 if "no recorded decision" in v}
    assert undecided == {}


def test_every_unsupported_keyword_refuses_or_flags():
    """Each keyword the reader puts in ``unsupported`` is either refused or
    flagged by the derivation — none is silently dropped."""
    for display in UNSUPPORTED_MODEL_KEYWORDS.values():
        m = parse_ibis_text(_hdr(_IO.format(mtype="I/O", last="1m")))
        model = m.models["M"]
        model.unsupported = [display]
        flags = derive.model_flags(model)
        assert any(e.startswith(display) for e in
                   flags["refuse"] + flags["warn"]), display


def test_receiver_thresholds_is_flagged_not_ignored():
    text = _hdr(_IO.format(mtype="Input", last="1m")
                + "[Receiver Thresholds]\nVth = 1.5 1.4 1.6\n")
    f = parse_ibis_text(text)
    m = f.models["M"]
    assert m.unsupported == ["[Receiver Thresholds]"] and m.ignored == []
    rx = derive.receiver_numbers(m)
    assert rx["ok"]
    assert any("[Receiver Thresholds]" in w for w in rx["warnings"])


def test_ignored_reasons_are_keyed_by_normalised_keyword():
    for kw in IGNORED_KEYWORD_REASONS:
        assert kw == " ".join(kw.lower().split()) and "_" not in kw


def test_describe_reports_keyword_decisions():
    d = describe_ibis(str(DATA / "hw_unsupported.ibs"))
    dec = d["keyword_decisions"]
    assert dec["[External Model]"].startswith("refuses the model")
    assert dec["[Add Submodel]"].startswith("warns the model")
    assert dec["[Pin Mapping]"].startswith("ignored: maps pins")
    assert dec["[ISSO PU]"].startswith("ignored: power-aware")


# --- the ibischk rules repeated as warnings --------------------------------

def test_ibis_ver_not_first_warns_e0050():
    f = parse_ibis_text("[Comment Char] !_char\n"
                        + _hdr(_IO.format(mtype="I/O", last="1m")))
    assert any("(E0050)" in w for w in f.warnings)
    clean = parse_ibis_text(_hdr(_IO.format(mtype="I/O", last="1m")))
    assert clean.warnings == []


def test_file_name_mismatch_warns_e1014(tmp_path):
    p = tmp_path / "renamed.ibs"
    p.write_text(_hdr(_IO.format(mtype="I/O", last="1m"), name="orig.ibs"))
    assert parse_ibis(p).warnings == [(
        "[File Name] says 'orig.ibs' but the file read is 'renamed.ibs' "
        "(ibischk E1014)")]
    q = tmp_path / "orig.ibs"
    q.write_text(p.read_text())
    assert parse_ibis(q).warnings == []


def test_na_end_row_warns_e1109():
    f = parse_ibis_text(_hdr(_IO.format(mtype="I/O", last="NA")))
    assert f.warnings == [(
        "[Model] M [pulldown]: the last row is NA in the typ column, so that "
        "column has no end point there (ibischk E1109)")]


def test_terminator_values_on_a_non_terminator_warn_e0185():
    body = _IO.format(mtype="Input", last="1m") + "[Rgnd] 100 NA NA\n"
    f = parse_ibis_text(_hdr(body))
    assert any("(ibischk E0185)" in w and "[Rgnd]" in w for w in f.warnings)
    term = parse_ibis_text(_hdr(_IO.format(mtype="Terminator", last="1m")
                                + "[Rgnd] 100 NA NA\n"))
    assert term.warnings == []


def test_hand_written_cmos_fixture_is_ibischk_clean_shape():
    """``hw_cmos33.ibs`` passes ibischk8 8.0.0 with no message (SR-2636 moved
    its NA cells off the end rows and its diff pins onto the selector)."""
    f = parse_ibis(DATA / "hw_cmos33.ibs")
    assert f.warnings == [] and f.first_keyword == "ibis ver"


# --- reader precision and writer order -------------------------------------

def test_scaled_numbers_are_the_nearest_double():
    assert parse_number("3.0ns") == 3e-9
    assert parse_number("1.91nH") == 1.91e-9
    assert parse_number("0.35pF") == 3.5e-13
    assert parse_number("13.0m") == 0.013
    assert parse_number("1.5e3k") == 1.5e6
    assert parse_number("2.5") == 2.5


def test_dump_puts_comment_char_after_ibis_ver():
    f = parse_ibis(DATA / "hw_unsupported.ibs")   # notes contain "|"
    text = dump_ibis(f)
    lines = text.splitlines()
    assert lines[0].startswith("[IBIS Ver]")
    assert lines[1].startswith("[Comment Char]")
    again = parse_ibis_text(text)
    assert again.first_keyword == "ibis ver"
    assert supported_view(again) == supported_view(f)


def test_c_comp_split_is_summed_by_the_derivation():
    body = (_IO.format(mtype="I/O", last="1m")
            .replace("C_comp 1p 1p 1p\n",
                     "C_comp 5p 5p 5p\nC_comp_pullup 1p 1p 1p\n"
                     "C_comp_pulldown 2p 2p 2p\n"))
    m = parse_ibis_text(_hdr(body)).models["M"]
    rx = derive.receiver_numbers(m)
    assert rx["load_cap_pf"] == pytest.approx(3.0)
    assert any("sum of c_comp_pulldown, c_comp_pullup" in w
               for w in rx["warnings"])


# --- the ibischk output reader ----------------------------------------------

_SAMPLE_OUT = """IBISCHK8 V8.0.0

Checking /x/kicad_v2_1.ibs for IBIS 2.1 Compatibility...

E1912 (line    3) -
    File_name string 'ibis_v2_1.pkg' is too long,truncating to 12 characters.
E0185 - Model 'Input': Cac is set when Model_type is not Terminator
W0166 (line   67) - Vmeas should not be specified for model type Input
E1503 - Model Output: The [Rising Waveform]
with [R_fixture]=500 Ohms and [V_fixture]=5V
N1110 (line   93) - Pulldown Maximum data is non-monotonic

... Status of [Algorithmic Model] Executables for Linux 64:
a.so:\t\tLinux 64:\t\tNot Checked

Errors  : 3
Warnings: 1

File Failed
"""


def test_parse_ibischk_output():
    r = parse_ibischk_output(_SAMPLE_OUT)
    assert r["version"] == "8.0.0" and r["verdict"] == "failed"
    assert r["errors"] == 3 and r["warnings"] == 1
    codes = [m["code"] for m in r["messages"]]
    assert codes == ["E1912", "E0185", "W0166", "E1503", "N1110"]
    assert r["messages"][0] == {
        "code": "E1912", "line": 3,
        "text": "File_name string 'ibis_v2_1.pkg' is too long,truncating to "
                "12 characters."}
    assert r["messages"][3]["text"] == (
        "Model Output: The [Rising Waveform] with [R_fixture]=500 Ohms and "
        "[V_fixture]=5V")
    assert r["messages"][2]["line"] == 67
