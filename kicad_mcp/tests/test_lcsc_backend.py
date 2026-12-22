"""Tests for kicad_mcp.footprints.lcsc + integration with generate_part.

easyeda2kicad's EasyedaApi is mocked throughout — the test suite must
never hit the network. Live-API smoke tests are documented in commit
messages but kept out of CI to keep the suite deterministic and offline-
runnable.
"""
from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from kicad_mcp.footprints import (
    FootprintArtifact, FootprintQuery, LCSCBackend,
)
from kicad_mcp.footprints.lcsc import (
    _looks_like_lcsc_id, _parse_search_results, _rank_for_manufacturer,
    _SearchHit,
)


# --- pure helpers ----------------------------------------------------------


@pytest.mark.parametrize(
    "input,expected",
    [
        ("C1234", True),
        ("C0", True),
        ("c7950", True),         # case-insensitive
        ("  C1234  ", True),     # whitespace tolerated
        ("LM358", False),
        ("C1234X", False),       # trailing non-digit
        ("CC1234", False),       # double C
        ("", False),
    ],
)
def test_looks_like_lcsc_id(input, expected):
    assert _looks_like_lcsc_id(input) is expected


def test_parse_search_results_normalizes_shape():
    """Real EasyEDA response has ``results: [{lcsc, name, package, ...}]``;
    parser extracts the fields we care about and drops malformed rows."""
    raw = {
        "total": 2,
        "results": [
            {"lcsc": "C7950", "name": "TI LM358DR2G", "package": "SOIC-8",
             "description": "Op-amp"},
            {"lcsc": "C5213", "name": "TI LM358P", "package": "DIP-8",
             "description": "Op-amp THT"},
            {"name": "no lcsc field"},  # malformed — should be dropped
        ],
    }
    hits = _parse_search_results(raw)
    assert len(hits) == 2
    assert hits[0].lcsc_id == "C7950"
    assert hits[0].name == "TI LM358DR2G"
    assert hits[0].package == "SOIC-8"


def test_parse_search_results_empty_and_garbage():
    assert _parse_search_results({}) == []
    assert _parse_search_results({"results": []}) == []
    assert _parse_search_results(None) == []  # type: ignore[arg-type]
    assert _parse_search_results({"results": [None, "string", 42]}) == []


def test_rank_for_manufacturer_prioritizes_matches():
    """Manufacturer filter re-orders hits so matching entries come first."""
    hits = [
        _SearchHit("C1", "Diodes LM358D", "SO-8", ""),
        _SearchHit("C2", "TI LM358P", "DIP-8", ""),
        _SearchHit("C3", "TI LM358N", "SOIC-8", ""),
        _SearchHit("C4", "ON Semi MC1458", "DIP-8", ""),
    ]
    ranked = _rank_for_manufacturer(hits, "Texas Instruments")
    # TI hits come first; Diodes / ON Semi pushed back.
    assert [h.lcsc_id for h in ranked] == ["C2", "C3", "C1", "C4"]


def test_rank_for_manufacturer_no_filter_is_identity():
    hits = [
        _SearchHit("C1", "A", "", ""),
        _SearchHit("C2", "B", "", ""),
    ]
    assert _rank_for_manufacturer(hits, None) == hits
    assert _rank_for_manufacturer(hits, "") == hits


# --- LCSCBackend.available() / .resolve_lcsc_id() ------------------------


def test_lcsc_backend_available_when_easyeda2kicad_installed():
    backend = LCSCBackend()
    ok, msg = backend.available()
    assert ok is True
    assert "easyeda2kicad" in msg


def test_resolve_lcsc_id_passes_through_direct_ids():
    """``C1234`` style inputs skip the search API entirely."""
    backend = LCSCBackend()
    with patch.object(backend, "_ensure_api") as mock_ensure:
        lcsc_id, meta = backend.resolve_lcsc_id(FootprintQuery(part_number="C7950"))
        assert lcsc_id == "C7950"
        assert meta["source"] == "direct"
        # Search API NEVER called for direct IDs.
        mock_ensure.assert_not_called()


def test_resolve_lcsc_id_searches_mpn():
    """MPN inputs invoke search_jlcpcb_components and take the ordered part."""
    backend = LCSCBackend()
    fake_api = MagicMock()
    fake_api.search_jlcpcb_components.return_value = {
        "total": 1,
        "results": [
            {"lcsc": "C5213", "name": "TI LM358P", "package": "DIP-8",
             "description": ""},
        ],
    }
    with patch.object(backend, "_ensure_api", return_value=fake_api):
        # #576: "LM358" used to be answered with the DIP-8 "LM358P".
        lcsc_id, meta = backend.resolve_lcsc_id(FootprintQuery(part_number="LM358P"))
    assert lcsc_id == "C5213"
    assert meta["source"] == "search"
    assert meta["matched_name"] == "TI LM358P"
    fake_api.search_jlcpcb_components.assert_called_once()


def test_resolve_lcsc_id_uses_manufacturer_to_disambiguate():
    """When manufacturer is given, hits matching it bubble up over generic ones."""
    backend = LCSCBackend()
    fake_api = MagicMock()
    fake_api.search_jlcpcb_components.return_value = {
        "results": [
            {"lcsc": "C9999", "name": "Diodes LM358D", "package": "SOIC-8"},
            {"lcsc": "C5213", "name": "TI LM358DR", "package": "SOIC-8"},
        ],
    }
    with patch.object(backend, "_ensure_api", return_value=fake_api):
        lcsc_id, meta = backend.resolve_lcsc_id(
            FootprintQuery(part_number="LM358D", manufacturer="Texas Instruments"),
        )
    assert lcsc_id == "C5213"  # TI bubbled to top
    assert "TI" in meta["matched_name"]


def test_resolve_lcsc_id_returns_none_when_no_matches():
    backend = LCSCBackend()
    fake_api = MagicMock()
    fake_api.search_jlcpcb_components.return_value = {"total": 0, "results": []}
    with patch.object(backend, "_ensure_api", return_value=fake_api):
        lcsc_id, meta = backend.resolve_lcsc_id(FootprintQuery(part_number="MYSTERY"))
    assert lcsc_id is None
    assert meta["hits"] == 0


def test_resolve_lcsc_id_handles_api_exception_gracefully():
    backend = LCSCBackend()
    fake_api = MagicMock()
    fake_api.search_jlcpcb_components.side_effect = RuntimeError("network broke")
    with patch.object(backend, "_ensure_api", return_value=fake_api):
        lcsc_id, meta = backend.resolve_lcsc_id(FootprintQuery(part_number="X"))
    assert lcsc_id is None
    assert "network broke" in meta["error"]


# --- LCSCBackend.fetch() — end-to-end with mocked conversion --------------


def test_fetch_refuses_when_resolution_fails(tmp_path: Path):
    backend = LCSCBackend()
    fake_api = MagicMock()
    fake_api.search_jlcpcb_components.return_value = {"results": []}
    with patch.object(backend, "_ensure_api", return_value=fake_api):
        art = backend.fetch(FootprintQuery(part_number="MYSTERY"), tmp_path)
    assert isinstance(art, FootprintArtifact)
    assert art.ok is False
    assert art.source == "lcsc"
    assert "no LCSC match" in (art.reason or "")


def test_fetch_returns_structured_failure_when_api_empty(tmp_path: Path):
    """If EasyEDA returns empty CAD data (LCSC ID exists but has no models),
    we surface that as a clean failure rather than crashing on a None deref."""
    backend = LCSCBackend()
    fake_api = MagicMock()
    fake_api.get_cad_data_of_component.return_value = {}  # empty
    with patch.object(backend, "_ensure_api", return_value=fake_api):
        art = backend.fetch(FootprintQuery(part_number="C99999999"), tmp_path)
    assert art.ok is False
    assert "empty CAD data" in (art.reason or "")


def test_fetch_succeeds_with_mocked_pipeline(tmp_path: Path):
    """Full happy path: resolve → CAD data → symbol export → footprint export.
    Mock every easyeda2kicad call so we don't hit the network or invoke real
    conversion code."""
    backend = LCSCBackend()
    fake_api = MagicMock()
    fake_cad_data = {
        "uuid": "abc-123",
        "title": "LM358 Dual Op-Amp",
        "description": "TI LM358",
    }
    fake_api.get_cad_data_of_component.return_value = fake_cad_data

    fake_ee_sym = MagicMock(name="EeSymbol")
    fake_ee_fp = MagicMock(name="EeFootprint")

    def write_sym_lib(path, *args, **kwargs):
        Path(path).write_text("(kicad_symbol_lib (version 20251024))\n")
        return True

    def write_fp(path, *args, **kwargs):
        Path(path).write_text("(module mock (layer F.Cu))\n")

    with patch.object(backend, "_ensure_api", return_value=fake_api), \
         patch("easyeda2kicad.EasyedaSymbolImporter") as mock_sym_imp, \
         patch("easyeda2kicad.EasyedaFootprintImporter") as mock_fp_imp, \
         patch("easyeda2kicad.ExporterSymbolKicad") as mock_sym_exp, \
         patch("easyeda2kicad.ExporterFootprintKicad") as mock_fp_exp:

        mock_sym_imp.return_value.get_symbol.return_value = fake_ee_sym
        mock_fp_imp.return_value.get_footprint.return_value = fake_ee_fp
        mock_sym_exp.return_value.save_to_lib.side_effect = write_sym_lib
        mock_fp_exp.return_value.export.side_effect = write_fp

        art = backend.fetch(FootprintQuery(part_number="C7950"), tmp_path)

    assert art.ok is True, art.reason
    assert art.source == "lcsc"
    assert art.kicad_mod_path and art.kicad_mod_path.exists()
    assert art.symbol_path and art.symbol_path.exists()
    assert art.raw_metadata["lcsc_id"] == "C7950"
    assert art.raw_metadata["title"] == "LM358 Dual Op-Amp"


def _patch_sym_fp(backend, fake_api):
    """Common sym+fp mocks; returns the context managers to enter."""
    def write_sym_lib(path, *a, **k):
        Path(path).write_text("(kicad_symbol_lib (version 20251024))\n"); return True

    def write_fp(path, *a, **k):
        Path(path).write_text("(module mock (layer F.Cu))\n")

    cms = [
        patch.object(backend, "_ensure_api", return_value=fake_api),
        patch("easyeda2kicad.EasyedaSymbolImporter"),
        patch("easyeda2kicad.EasyedaFootprintImporter"),
        patch("easyeda2kicad.ExporterSymbolKicad"),
        patch("easyeda2kicad.ExporterFootprintKicad"),
    ]
    return cms, write_sym_lib, write_fp


def test_fetch_exports_3d_step_model(tmp_path: Path):
    """The 3D importer/exporter are wired so LCSC parts get a real STEP file
    and ``art.step_path`` is surfaced — regression for the silent-no-3D bug
    (footprint export only writes the (model) *reference*, not the STEP)."""
    backend = LCSCBackend()
    fake_api = MagicMock()
    fake_api.get_cad_data_of_component.return_value = {"uuid": "x", "title": "t"}
    cms, write_sym_lib, write_fp = _patch_sym_fp(backend, fake_api)

    def export_3d(output_dir, overwrite=True):
        d = Path(output_dir); d.mkdir(parents=True, exist_ok=True)
        (d / "MODEL.step").write_bytes(b"ISO-10303-21;\n"); return True

    fake_model = MagicMock(); fake_model.name = "MODEL"
    with cms[0], cms[1] as msym, cms[2] as mfp, cms[3] as msyme, cms[4] as mfpe, \
         patch("easyeda2kicad.easyeda.easyeda_importer.Easyeda3dModelImporter") as m3imp, \
         patch("easyeda2kicad.kicad.export_kicad_3d_model.Exporter3dModelKicad") as m3exp:
        msym.return_value.get_symbol.return_value = MagicMock()
        mfp.return_value.get_footprint.return_value = MagicMock()
        msyme.return_value.save_to_lib.side_effect = write_sym_lib
        mfpe.return_value.export.side_effect = write_fp
        m3imp.return_value.output = fake_model
        m3exp.return_value.output = fake_model
        m3exp.return_value.export.side_effect = export_3d
        art = backend.fetch(FootprintQuery(part_number="C7950"), tmp_path)

    assert art.ok is True, art.reason
    assert art.step_path is not None and Path(art.step_path).is_file()
    assert Path(art.step_path).name == "MODEL.step"
    assert "model_3d_note" not in art.raw_metadata


def test_fetch_no_3d_model_is_graceful(tmp_path: Path):
    """No 3D model on EasyEDA → step_path None + a note, fetch still ok."""
    backend = LCSCBackend()
    fake_api = MagicMock()
    fake_api.get_cad_data_of_component.return_value = {"uuid": "x"}
    cms, write_sym_lib, write_fp = _patch_sym_fp(backend, fake_api)
    with cms[0], cms[1] as msym, cms[2] as mfp, cms[3] as msyme, cms[4] as mfpe, \
         patch("easyeda2kicad.easyeda.easyeda_importer.Easyeda3dModelImporter") as m3imp:
        msym.return_value.get_symbol.return_value = MagicMock()
        mfp.return_value.get_footprint.return_value = MagicMock()
        msyme.return_value.save_to_lib.side_effect = write_sym_lib
        mfpe.return_value.export.side_effect = write_fp
        m3imp.return_value.output = None  # EasyEDA has no 3D model for this part
        art = backend.fetch(FootprintQuery(part_number="C7950"), tmp_path)

    assert art.ok is True and art.step_path is None
    assert "no 3D model" in art.raw_metadata.get("model_3d_note", "")


def test_fetch_returns_partial_success_when_footprint_fails(tmp_path: Path):
    """Symbol converted but footprint conversion blew up — caller sees
    ok=False but symbol_path is populated so the artifact isn't lost."""
    backend = LCSCBackend()
    fake_api = MagicMock()
    fake_api.get_cad_data_of_component.return_value = {"uuid": "x"}

    with patch.object(backend, "_ensure_api", return_value=fake_api), \
         patch("easyeda2kicad.EasyedaSymbolImporter") as mock_sym_imp, \
         patch("easyeda2kicad.EasyedaFootprintImporter") as mock_fp_imp, \
         patch("easyeda2kicad.ExporterSymbolKicad") as mock_sym_exp, \
         patch("easyeda2kicad.ExporterFootprintKicad") as mock_fp_exp:

        mock_sym_imp.return_value.get_symbol.return_value = MagicMock()
        mock_fp_imp.return_value.get_footprint.return_value = MagicMock()

        def write_sym(path, *args, **kwargs):
            Path(path).write_text("(kicad_symbol_lib)\n")
            return True

        mock_sym_exp.return_value.save_to_lib.side_effect = write_sym
        mock_fp_exp.return_value.export.side_effect = RuntimeError("bad coords")

        art = backend.fetch(FootprintQuery(part_number="C7950"), tmp_path)

    assert art.ok is False
    # Symbol survived; footprint blew up.
    assert art.symbol_path and art.symbol_path.exists()
    assert "footprint conversion failed" in (art.reason or "")


# --- integration with generate_part (tier-4 fallback) ---------------------


def test_generate_part_asks_lcsc_before_the_datasheet(tmp_path: Path):
    """An exact LCSC hit is taken before anything is downloaded or extracted
    (#576: a database part comes first; LCSC used to be the last resort)."""
    from kicad_mcp.extraction import generate_part

    from .test_digikey_backend import _part_files

    # Mock the LCSC backend to confirm it's invoked AND to avoid network IO.
    with patch("kicad_mcp.extraction.generate_part.time.monotonic", return_value=0.0):
        fake_backend = MagicMock()
        fake_backend.available.return_value = (True, "ok")
        fake_backend.fetch.return_value = FootprintArtifact(
            ok=True, source="lcsc",
            **_part_files(tmp_path),
            raw_metadata={
                "lcsc_id": "C33901",
                "matched_name": "MICROCHIP ATMEGA328P-PU",
                "matched_package": "DIP-28",
            },
        )

        with patch("silkroute.parts.footprints.LCSCBackend",
                   return_value=fake_backend), \
             patch("silkroute.parts.datasheets.fetch_datasheet") as download:
            result = generate_part(
                "ATMEGA328P-PU",
                out_dir=tmp_path / "atmega",
                corpus_root=tmp_path / "empty_corpus",
                allow_kicad_lib=False,  # isolate the LCSC tier-4 path under test
            )

    assert result.ok is True
    assert result.source == "lcsc"
    assert result.kicad_mod_path is not None
    assert result.kicad_sym_path is not None
    download.assert_not_called()
    assert any("community drawings" in w for w in result.warnings)


def test_generate_part_refuses_tier4_when_disabled(tmp_path: Path):
    """allow_lcsc_fallback=False blocks tier 4 and surfaces a combined error."""
    from kicad_mcp.extraction import generate_part

    result = generate_part(
        "MYSTERY_XYZ_42",
        out_dir=tmp_path / "x",
        corpus_root=tmp_path / "empty",
        allow_fetch=False,
        allow_lcsc_fallback=False,
    )
    assert result.ok is False
    err = result.error or ""
    assert "allow_fetch=False" in err
    assert "allow_lcsc_fallback=False" in err


def test_generate_part_combined_error_when_tier3_and_tier4_both_fail(tmp_path: Path):
    """Both tiers fail → error message names both attempts."""
    from kicad_mcp.extraction import generate_part

    fake_backend = MagicMock()
    fake_backend.available.return_value = (True, "ok")
    fake_backend.fetch.return_value = FootprintArtifact(
        ok=False, source="lcsc",
        reason="no LCSC match for part 'MYSTERY'",
    )

    with patch("silkroute.parts.footprints.LCSCBackend", return_value=fake_backend):
        result = generate_part(
            "MYSTERY_PART_999",
            out_dir=tmp_path / "x",
            corpus_root=tmp_path / "empty",
            allow_fetch=False,  # tier 3 blocked
        )
    assert result.ok is False
    err = result.error or ""
    assert "tier-3" in err
    assert "tier-4 (LCSC)" in err


def test_generate_part_tier1_still_works_with_lcsc_in_path(tmp_path: Path):
    """LM358 checkpoint hit (tier 1) should NOT fall through to LCSC."""
    from kicad_mcp.extraction import generate_part

    # Mock LCSCBackend to assert it's never called.
    with patch("silkroute.parts.footprints.LCSCBackend") as mock_backend_cls:
        result = generate_part(
            "LM358", out_dir=tmp_path / "lm358", allow_fetch=False,
        )

    assert result.ok is True
    assert result.source == "checkpoint"
    # LCSC backend should NOT have been touched.
    mock_backend_cls.assert_not_called()


# --- SR-494 generated-footprint normalisation --------------------------------
#
# easyeda2kicad writes the KiCad-5 `(module …)` form and EasyEDA's own smd/tht
# flag, which can contradict the pads. Both make a "successfully generated" part unusable:
# the authoring emitter refuses a legacy block, and a bogus through_hole attr
# misclassifies an SMD part in pick-and-place output.

from kicad_mcp.footprints.lcsc import (  # noqa: E402
    _derive_attr, _normalize_generated_footprint, _rewrite_attr,
)

_LEGACY_SMD_MOD = """\
(module easyeda2kicad:BULETM-SMD_ANNA-B112 (layer F.Cu) (tedit 5DC5F6A4)
\t(attr through_hole)
\t(fp_text reference REF** (at 0.000 -6.840) (layer F.SilkS)
\t\t(effects (font (size 1 1) (thickness 0.15)))
\t)
\t(pad "1" smd rect (at -2.84 -2.84) (size 0.35 0.35) (layers F.Cu F.Paste F.Mask))
\t(pad "2" smd rect (at -2.84 -2.19) (size 0.35 0.35) (layers F.Cu F.Paste F.Mask))
)
"""


@pytest.mark.parametrize("text,expected", [
    # all-SMD pads -> smd
    ('(pad "1" smd rect)\n(pad "2" smd rect)', "smd"),
    # a tie -> through_hole (more mixes: test_lcsc_mount_3047.py)
    ('(pad "1" smd rect)\n(pad "2" thru_hole circle)', "through_hole"),
    ('(pad "1" thru_hole circle)', "through_hole"),
    # an SMD part with a MECHANICAL hole is still SMD
    ('(pad "1" smd rect)\n(pad "" np_thru_hole circle)', "smd"),
    # no pads at all -> no opinion
    ("(fp_line (start 0 0) (end 1 1))", None),
])
def test_derive_attr(text, expected):
    assert _derive_attr(text) == expected


def test_rewrite_attr_replaces_only_the_mount_type():
    """Other attr flags (exclude_from_pos_files, …) must survive."""
    src = '(footprint "x"\n\t(layer "F.Cu")\n\t(attr through_hole exclude_from_bom)\n)'
    out = _rewrite_attr(src, "smd")
    assert "(attr smd exclude_from_bom)" in out
    assert "through_hole" not in out


def test_rewrite_attr_inserts_when_absent():
    src = '(footprint "x"\n\t(layer "F.Cu")\n\t(pad "1" smd rect)\n)'
    out = _rewrite_attr(src, "smd")
    assert "(attr smd)" in out


def test_normalize_upgrades_legacy_module_and_fixes_attr(tmp_path: Path):
    """SR-494 — a legacy easyeda2kicad footprint becomes a current `(footprint …)`
    block with an `attr` its pads justify, so the authoring emitter accepts it.

    Needs kicad-cli (the authoritative converter); skipped when absent.
    """
    from kicad_mcp.cli import KiCadCli
    try:
        KiCadCli().version()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"kicad-cli unavailable: {exc}")

    pretty = tmp_path / "C2931350.pretty"
    pretty.mkdir()
    fp = pretty / "C2931350.kicad_mod"
    fp.write_text(_LEGACY_SMD_MOD)

    note = _normalize_generated_footprint(fp)
    text = fp.read_text()

    assert note is None, note
    assert text.lstrip().startswith("(footprint"), text[:80]
    assert "(module" not in text.split("\n")[0]
    assert "(attr smd)" in text
    assert "through_hole" not in text
    # pads survived the conversion
    assert len(re.findall(r'\(pad\s+"', text)) == 2


def test_normalize_fixes_attr_without_kicad_cli(tmp_path: Path):
    """The attr correction is pure text and must work even on an already-current
    footprint (no kicad-cli invocation needed)."""
    pretty = tmp_path / "X.pretty"
    pretty.mkdir()
    fp = pretty / "X.kicad_mod"
    fp.write_text(
        '(footprint "X"\n\t(version 20240108)\n\t(layer "F.Cu")\n'
        '\t(attr through_hole)\n'
        '\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste"))\n)'
    )
    note = _normalize_generated_footprint(fp)
    assert note is None, note
    assert "(attr smd)" in fp.read_text()


def test_normalize_leaves_a_real_through_hole_part_alone(tmp_path: Path):
    """A genuinely drilled footprint must keep `through_hole`."""
    pretty = tmp_path / "Y.pretty"
    pretty.mkdir()
    fp = pretty / "Y.kicad_mod"
    fp.write_text(
        '(footprint "Y"\n\t(version 20240108)\n\t(layer "F.Cu")\n'
        '\t(attr through_hole)\n'
        '\t(pad "1" thru_hole circle (at 0 0) (size 1.7 1.7) (drill 1)'
        ' (layers "*.Cu" "*.Mask"))\n)'
    )
    assert _normalize_generated_footprint(fp) is None
    assert "(attr through_hole)" in fp.read_text()


def test_normalize_never_raises_on_a_missing_file(tmp_path: Path):
    """A formatting problem must not sink a fetch whose files were written."""
    note = _normalize_generated_footprint(tmp_path / "nope.kicad_mod")
    assert note and "could not read" in note
