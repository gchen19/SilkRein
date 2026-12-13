"""Integration tests for the Ultra Librarian local-bundle tier (3.5) in
``generate_part`` — the ``ul_bundle`` (explicit path) and ``ul_dir`` (folder
scanned by MPN) passthroughs.

These exercise the orchestrator, not the backend (backend adoption itself is
covered in ``test_footprint_backends.py``). Each test isolates the UL tier by:
  * pointing ``corpus_root`` at an empty dir (no checkpoint / local PDF), and
  * disabling fetch/extract/LCSC/DigiKey,
so the UL tier is the only one that can succeed.
"""
import zipfile
from pathlib import Path

from kicad_mcp.extraction import generate_part
from kicad_mcp.extraction.generate_part import _find_ul_bundle_in_dir


def _make_ul_bundle_dir(root: Path, name: str = "ul_BQ25622RYKR") -> Path:
    """Synthetic UL bundle mirroring solar_charger's ul_*/ layout."""
    bundle = root / name
    kv6 = bundle / "KiCADv6"
    pretty = kv6 / "footprints.pretty"
    pretty.mkdir(parents=True)
    (kv6 / "2025-05-18_23-55-37.kicad_sym").write_text("(kicad_symbol_lib)")
    (pretty / "WQFN-HR18__RYK_TEX.kicad_mod").write_text('(footprint "WQFN-HR18")')
    (bundle / "RYK0018A.stp").write_text("ISO-10303-21;")
    return bundle


def _isolated_kwargs(corpus: Path, out: Path) -> dict:
    """Disable every tier except UL so the UL path is the only one that fires."""
    return dict(
        corpus_root=corpus, out_dir=out,
        allow_fetch=False, allow_extract=False,
        allow_lcsc_fallback=False, allow_digikey_fallback=False,
        allow_kicad_lib=False,  # isolate the UL tier from the stock-lib tier
        attach_3d=False,
    )


# --- _find_ul_bundle_in_dir matcher ----------------------------------------

def test_find_ul_bundle_in_dir_matches_prefixed_dir(tmp_path):
    _make_ul_bundle_dir(tmp_path, "ul_BQ25622RYKR")
    found = _find_ul_bundle_in_dir(tmp_path, "BQ25622RYKR")
    assert found is not None and found.name == "ul_BQ25622RYKR"


def test_find_ul_bundle_in_dir_matches_zip(tmp_path):
    (tmp_path / "BQ25622RYKR.zip").write_text("x")
    found = _find_ul_bundle_in_dir(tmp_path, "BQ25622RYKR")
    assert found is not None and found.name == "BQ25622RYKR.zip"


def test_find_ul_bundle_in_dir_normalizes_separators(tmp_path):
    # MPN with a slash; export folder uses a sanitized name.
    (tmp_path / "MCP2221A_I_SL").mkdir()
    found = _find_ul_bundle_in_dir(tmp_path, "MCP2221A-I/SL")
    assert found is not None and found.name == "MCP2221A_I_SL"


def test_find_ul_bundle_in_dir_prefers_tightest_match(tmp_path):
    (tmp_path / "LM358").mkdir()
    (tmp_path / "LM358_extended_variant_export").mkdir()
    found = _find_ul_bundle_in_dir(tmp_path, "LM358")
    assert found is not None and found.name == "LM358"


def test_find_ul_bundle_in_dir_no_match_returns_none(tmp_path):
    _make_ul_bundle_dir(tmp_path, "ul_SOMETHING_ELSE")
    assert _find_ul_bundle_in_dir(tmp_path, "BQ25622RYKR") is None


def test_find_ul_bundle_in_dir_missing_dir_returns_none(tmp_path):
    assert _find_ul_bundle_in_dir(tmp_path / "nope", "X") is None


# --- ul_bundle explicit path ------------------------------------------------

def test_generate_part_ul_bundle_explicit_dir(tmp_path):
    corpus = tmp_path / "empty_corpus"; corpus.mkdir()
    bundle = _make_ul_bundle_dir(tmp_path)
    res = generate_part("BQ25622RYKR",
                        ul_bundle=str(bundle),
                        **_isolated_kwargs(corpus, tmp_path / "out"))
    assert res.ok, res.error
    assert res.source == "ultralibrarian"
    assert res.kicad_mod_path and Path(res.kicad_mod_path).is_file()
    assert res.kicad_sym_path and Path(res.kicad_sym_path).is_file()
    assert any("Ultra Librarian bundle adopted" in w for w in res.warnings)


def test_generate_part_ul_bundle_zip(tmp_path):
    corpus = tmp_path / "empty_corpus"; corpus.mkdir()
    zip_path = tmp_path / "PART1.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("KiCADv6/foo.kicad_sym", "(kicad_symbol_lib)")
        zf.writestr("KiCADv6/footprints.pretty/foo.kicad_mod", '(footprint "F")')
    res = generate_part("PART1",
                        ul_bundle=str(zip_path),
                        **_isolated_kwargs(corpus, tmp_path / "out"))
    assert res.ok, res.error
    assert res.source == "ultralibrarian"
    assert Path(res.kicad_mod_path).is_file()


def test_generate_part_ul_bundle_bad_path_falls_through_to_error(tmp_path):
    """Explicit ul_bundle that doesn't exist: UL tier fails, and with all
    other fallbacks off the combined error names tier-3.5."""
    corpus = tmp_path / "empty_corpus"; corpus.mkdir()
    res = generate_part("MYSTERYPART",
                        ul_bundle=str(tmp_path / "does_not_exist"),
                        **_isolated_kwargs(corpus, tmp_path / "out"))
    assert res.ok is False
    assert "tier-3.5 (Ultra Librarian)" in (res.error or "")
    assert "does not exist" in (res.error or "")


# --- ul_dir folder scanned by MPN ------------------------------------------

def test_generate_part_ul_dir_match_by_mpn(tmp_path):
    corpus = tmp_path / "empty_corpus"; corpus.mkdir()
    exports = tmp_path / "ul_exports"; exports.mkdir()
    _make_ul_bundle_dir(exports, "ul_BQ25622RYKR")
    res = generate_part("BQ25622RYKR",
                        ul_dir=str(exports),
                        **_isolated_kwargs(corpus, tmp_path / "out"))
    assert res.ok, res.error
    assert res.source == "ultralibrarian"
    assert Path(res.kicad_mod_path).is_file()


def test_generate_part_ul_dir_no_match_reports_in_error(tmp_path):
    corpus = tmp_path / "empty_corpus"; corpus.mkdir()
    exports = tmp_path / "ul_exports"; exports.mkdir()
    _make_ul_bundle_dir(exports, "ul_DIFFERENT_PART")
    res = generate_part("BQ25622RYKR",
                        ul_dir=str(exports),
                        **_isolated_kwargs(corpus, tmp_path / "out"))
    assert res.ok is False
    assert "no UL bundle whose name contains 'BQ25622RYKR'" in (res.error or "")


def test_generate_part_ul_bundle_wins_over_ul_dir(tmp_path):
    """When both are given, the explicit ul_bundle path is used."""
    corpus = tmp_path / "empty_corpus"; corpus.mkdir()
    explicit = _make_ul_bundle_dir(tmp_path / "explicit_root", "ul_EXPLICIT")
    exports = tmp_path / "ul_exports"; exports.mkdir()
    _make_ul_bundle_dir(exports, "ul_BQ25622RYKR")
    res = generate_part("BQ25622RYKR",
                        ul_bundle=str(explicit), ul_dir=str(exports),
                        **_isolated_kwargs(corpus, tmp_path / "out"))
    assert res.ok, res.error
    # The adopted member came from the explicit bundle (same fixture content,
    # but the warning records the explicit path). Match on the bundle's unique
    # dir name, not the full path string: the warning renders the path with
    # `!r`, whose repr doubles backslashes on Windows so a raw `str(explicit)`
    # substring check spuriously fails there. `ul_EXPLICIT` (vs the ul_dir
    # bundle `ul_BQ25622RYKR`) is the discriminator the assertion cares about.
    assert any(explicit.name in w for w in res.warnings), res.warnings


def test_generate_part_no_ul_args_is_unaffected(tmp_path):
    """Without ul_bundle/ul_dir, the UL tier no-ops and the combined error
    notes it was not provided (regression guard for the new tier wiring)."""
    corpus = tmp_path / "empty_corpus"; corpus.mkdir()
    res = generate_part("MYSTERYPART",
                        **_isolated_kwargs(corpus, tmp_path / "out"))
    assert res.ok is False
    assert "no ul_bundle/ul_dir provided" in (res.error or "")
