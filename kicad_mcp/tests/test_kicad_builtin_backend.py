"""Tests for the KiCad built-in (stock) library backend + its generate_part
tier-1.5 integration.

Pure-logic tests (matching / normalization) run everywhere. The live tests
that read real installed KiCad libraries are guarded by a module-level skip so
CI machines without KiCad's libraries don't fail — on a dev box with KiCad 10
installed they exercise the real retrieval end-to-end.
"""
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.extraction import generate_part
from kicad_mcp.footprints import FootprintQuery, KicadBuiltinBackend
from kicad_mcp.footprints.kicad_builtin import _SymEntry, _match, _norm


# --- pure logic (no installed libs needed) ----------------------------------

def test_norm_strips_to_lower_alnum():
    assert _norm("LM358DR") == "lm358dr"
    assert _norm("MCP2221A-I/SL") == "mcp2221aisl"
    assert _norm("") == ""


def _entries(*names) -> tuple[_SymEntry, ...]:
    return tuple(
        _SymEntry(lib="L", name=n, path=f"/x/{n}.kicad_sym", per_symbol_file=True)
        for n in names
    )


def test_match_exact():
    e = _entries("LM358", "NE555P", "AMS1117")
    assert _match(e, "NE555P").name == "NE555P"


def test_match_symbol_name_is_prefix_of_mpn():
    # LM358 (symbol) ⊂ LM358DR (MPN)
    e = _entries("LM358", "LM324")
    assert _match(e, "LM358DR").name == "LM358"


def test_match_mpn_is_prefix_of_symbol_name():
    # MPN NE555 ⊂ symbol NE555P
    e = _entries("NE555P", "LM358")
    assert _match(e, "NE555").name == "NE555P"


def test_match_prefers_tightest():
    e = _entries("LM35", "LM358", "LM358DR")
    # MPN LM358 == exact beats the prefixes
    assert _match(e, "LM358").name == "LM358"


def test_match_returns_none_on_miss():
    e = _entries("LM358", "NE555P")
    assert _match(e, "BQ25622RYKR") is None


def test_match_wildcard_x_placeholder():
    # KiCad's `x` variant placeholder matches any single MPN char.
    e = _entries("STM32F103C8Tx", "LM358")
    assert _match(e, "STM32F103C8T6").name == "STM32F103C8Tx"


def test_match_wildcard_as_prefix_of_mpn():
    # symbol-with-wildcard ⊂ MPN (STM32F100C8Tx covers …T6B)
    e = _entries("STM32F100C8Tx",)
    assert _match(e, "STM32F100C8T6B").name == "STM32F100C8Tx"


def test_match_exact_beats_wildcard():
    # A literal 'x' name must still match exactly, not via the wildcard tier.
    e = _entries("MAX232", "MAX2320")
    assert _match(e, "MAX232").name == "MAX232"


def test_match_wildcard_does_not_over_match_other_family():
    e = _entries("STM32F103C8Tx",)
    assert _match(e, "ATMEGA328P-PU") is None


def test_match_ignores_too_short_symbols():
    e = _entries("R", "C", "LM358")  # 1-char names below the floor
    assert _match(e, "R") is None


# --- live tests against the installed KiCad stock libraries ------------------

_BACKEND = KicadBuiltinBackend()
_HAVE_LIBS = _BACKEND.available()[0]
live = pytest.mark.skipif(not _HAVE_LIBS, reason="KiCad stock libraries not installed")


@live
def test_available_reports_roots():
    ok, why = KicadBuiltinBackend().available()
    assert ok is True and "root" in why


@live
def test_fetch_complete_part_ams1117(tmp_path):
    art = _BACKEND.fetch(FootprintQuery("AMS1117"), tmp_path)
    assert art.ok is True
    assert art.symbol_path and Path(art.symbol_path).is_file()
    assert art.kicad_mod_path and Path(art.kicad_mod_path).is_file()
    assert art.raw_metadata["lib_id"].endswith(":AMS1117")
    assert "CC-BY-SA" in art.raw_metadata["license"]


@live
def test_fetch_prefix_match_symbol_only(tmp_path):
    # LM358DR -> symbol LM358; generic op-amp has no default footprint.
    art = _BACKEND.fetch(FootprintQuery("LM358DR"), tmp_path)
    assert art.ok is True
    assert art.symbol_path is not None
    assert art.kicad_mod_path is None
    assert "no default footprint" in (art.reason or "")


# SR-822: a SYNTHETIC sentinel, deliberately not a real MPN.
#
# This assertion used to name ``BQ25622RYKR``, on the premise that KiCad ships no
# stock symbol for it. That premise is provisioning-dependent and has since
# flipped: CI provisions ``BQ25622RYKR.kicad_sym`` because the ``bq25622_charger``
# golden needs it, and so does this dev box today —
#
#     BQ25622RYKR  ok=True  "symbol carries no default footprint (generic symbol…)"
#
# — so the backend legitimately FOUND it and the miss-path assertion failed
# wherever the symbol is provisioned. It is not a CI-only failure. No hardcoded
# real MPN survives that: any part we name can be provisioned tomorrow by an
# unrelated golden. A sentinel no vendor library will ever ship keeps the test
# independent of provisioning by construction, which is the property the old
# subject lacked.
#
# Still ``@live``: the miss must be observed against REAL scanned stock libraries,
# or "nothing matched" would just mean "nothing was scanned". The complementary
# half — that the backend can still FIND things, so this miss is not a
# "backend is broken" false pass — is ``test_fetch_wildcard_variant_resolves``.
_SENTINEL_MISS_MPN = "ZZ-KICAD-MCP-NO-SUCH-PART-0000"


@live
def test_fetch_miss(tmp_path):
    art = _BACKEND.fetch(FootprintQuery(_SENTINEL_MISS_MPN), tmp_path)
    assert art.ok is False, (
        f"the backend RESOLVED the synthetic sentinel {_SENTINEL_MISS_MPN!r} "
        f"(reason={art.reason!r}) — either the sentinel stopped being synthetic "
        f"or the matcher is now over-matching")
    assert "no KiCad stock symbol" in (art.reason or ""), (
        f"miss took a different path than the stock-symbol lookup: {art.reason!r}")


@live
def test_fetch_wildcard_variant_resolves(tmp_path):
    # STM32F103C8T6 -> KiCad symbol STM32F103C8Tx via the wildcard tier.
    art = _BACKEND.fetch(FootprintQuery("STM32F103C8T6"), tmp_path)
    assert art.ok is True
    assert art.raw_metadata["lib_id"].endswith(":STM32F103C8Tx")


# --- generate_part tier-1.5 integration -------------------------------------

def _isolated(corpus, out, **kw):
    return dict(
        corpus_root=corpus, out_dir=out,
        allow_fetch=False, allow_extract=False,
        allow_lcsc_fallback=False, allow_digikey_fallback=False,
        attach_3d=False, **kw,
    )


@live
def test_generate_part_kicad_builtin_complete(tmp_path):
    corpus = tmp_path / "c"; corpus.mkdir()
    res = generate_part("AMS1117", **_isolated(corpus, tmp_path / "out"))
    assert res.ok is True
    assert res.source == "kicad_builtin"
    assert Path(res.kicad_mod_path).is_file() and Path(res.kicad_sym_path).is_file()
    assert any("KiCad stock library hit" in w for w in res.warnings)


@live
def test_generate_part_symbol_only_falls_through(tmp_path):
    # LM358 is symbol-only in KiCad -> tier 1.5 does NOT terminate; with all
    # other tiers disabled the overall call fails (proving it fell through).
    corpus = tmp_path / "c"; corpus.mkdir()
    res = generate_part("LM358", **_isolated(corpus, tmp_path / "out"))
    assert res.ok is False
    assert "kicad_builtin" not in (res.source or "")


@live
def test_generate_part_allow_kicad_lib_false_skips(tmp_path):
    corpus = tmp_path / "c"; corpus.mkdir()
    res = generate_part("AMS1117",
                        **_isolated(corpus, tmp_path / "out", allow_kicad_lib=False))
    # Not intercepted -> falls through to the (disabled) lower tiers -> fails.
    assert res.ok is False
    assert res.source != "kicad_builtin"
