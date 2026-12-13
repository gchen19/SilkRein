"""Tests for kicad_mcp.connectors — parametric connector generation.

Each generator is exercised at multiple pin counts and validated through
bbox + kicad-cli pcb drc. The full ``generate_connector`` orchestrator
gets end-to-end coverage including symbol generation.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.connectors import (
    ConnectorBuildResult, generate_connector, jst, pin_header,
    pin_header_smt, screw_terminal, supported_families,
)
from kicad_mcp.footprints import check_kicad_mod, run_drc, save_to_pretty


# --- availability gate ------------------------------------------------------


def _kicad_cli_available() -> bool:
    return shutil.which("kicad-cli") is not None


need_kicad_cli = pytest.mark.skipif(
    not _kicad_cli_available(), reason="kicad-cli not installed",
)


# --- per-generator: signature + pad count --------------------------------


def test_pin_header_1x10_has_10_pads(tmp_path: Path):
    fp = pin_header(name="PH_1x10", rows=1, cols=10)
    pretty = tmp_path / "ph.pretty"
    mod = save_to_pretty(fp, pretty, filename="PH_1x10")
    text = mod.read_text()
    assert text.count("(pad ") == 10
    # Pin 1 is rectangular for orientation.
    assert "(pad 1 thru_hole rect" in text
    # Pins 2-10 are circular.
    assert "(pad 2 thru_hole circle" in text


def test_pin_header_2x20_has_40_pads_column_first(tmp_path: Path):
    """2-row headers number column-first: pin 1 top-of-col-1, pin 2 bottom-of-
    col-1, pin 3 top-of-col-2, etc. (matches KiCad PinSocket convention)."""
    fp = pin_header(name="PH_2x20", rows=2, cols=20)
    pretty = tmp_path / "ph2.pretty"
    mod = save_to_pretty(fp, pretty, filename="PH_2x20")
    text = mod.read_text()
    assert text.count("(pad ") == 40
    # Pad numbers 1-40 all present.
    for n in range(1, 41):
        assert f"(pad {n} " in text, f"pin {n} missing"


def test_pin_header_smt_emits_smd_pads(tmp_path: Path):
    fp = pin_header_smt(name="SMT_1x6", rows=1, cols=6)
    pretty = tmp_path / "smt.pretty"
    mod = save_to_pretty(fp, pretty, filename="SMT_1x6")
    text = mod.read_text()
    assert text.count("(pad ") == 6
    assert "smd" in text
    assert "thru_hole" not in text


@pytest.mark.parametrize(
    "series,pincount,expected_signal_pads",
    [
        ("PH", 2, 2),
        ("PH", 4, 4),
        ("SH", 4, 4),
        ("GH", 5, 5),
        ("ZH", 3, 3),
        ("XH", 6, 6),
    ],
)
def test_jst_signal_pad_count(tmp_path: Path, series: str, pincount: int, expected_signal_pads: int):
    """JST connectors emit ``pincount`` signal pads + 2 mount tabs by default."""
    fp = jst(name=f"JST_{series}_{pincount}", series=series, pincount=pincount)
    pretty = tmp_path / f"jst_{series}.pretty"
    mod = save_to_pretty(fp, pretty, filename=f"JST_{series}_{pincount}")
    text = mod.read_text()
    # Signal pads numbered 1..N, plus 2 mount-tab pads: "MP" as stock (SR-3065);
    # XH's stay unnumbered.
    assert text.count("(pad ") == expected_signal_pads + 2
    assert text.count('(pad "" ' if series == "XH" else "(pad MP ") == 2


def test_jst_without_mount_tabs(tmp_path: Path):
    fp = jst(name="JST_PH_4_notabs", series="PH", pincount=4,
             include_mount_tabs=False)
    pretty = tmp_path / "ph_notabs.pretty"
    mod = save_to_pretty(fp, pretty, filename="JST_PH_4_notabs")
    text = mod.read_text()
    assert text.count("(pad ") == 4
    assert '(pad "" ' not in text


def test_jst_rejects_unknown_series():
    with pytest.raises(ValueError, match="series must be one of"):
        jst(name="BAD", series="XYZ", pincount=4)


def test_screw_terminal_pad_count(tmp_path: Path):
    fp = screw_terminal(name="ST_4pos", pincount=4)
    pretty = tmp_path / "st.pretty"
    mod = save_to_pretty(fp, pretty, filename="ST_4pos")
    text = mod.read_text()
    assert text.count("(pad ") == 4
    # Pin 1 rectangular as orientation marker.
    assert "(pad 1 thru_hole rect" in text


# --- DRC sweep: every supported (family, pincount) combo ---------------


@pytest.mark.parametrize(
    "family,kwargs",
    [
        ("PIN_HEADER", {"pincount": 10}),
        ("PIN_HEADER", {"pincount": 20, "rows": 2}),
        ("PIN_HEADER_SMT", {"pincount": 6}),
        ("JST_PH", {"pincount": 2}),
        ("JST_PH", {"pincount": 4}),
        ("JST_SH", {"pincount": 4}),
        ("JST_GH", {"pincount": 5}),
        ("JST_ZH", {"pincount": 3}),
        ("JST_XH", {"pincount": 4}),
        ("SCREW_TERMINAL", {"pincount": 2}),
        ("SCREW_TERMINAL", {"pincount": 4}),
    ],
)
def test_connector_passes_bbox_and_drc(tmp_path: Path, family: str, kwargs: dict):
    """Every supported (family, pincount) emits a footprint that passes the
    bbox-overlap check AND ``kicad-cli pcb drc`` (when kicad-cli is on PATH).
    The DRC step is included because connector pad clearances are tight —
    JST SH at 1.0 mm pitch is close to the 0.2 mm default rule."""
    result = generate_connector(
        family, out_dir=tmp_path / f"{family}_{kwargs['pincount']}", **kwargs,
    )
    assert result.ok, result.error
    assert result.kicad_mod_path and result.kicad_mod_path.is_file()
    # Zero hard warnings — DRC + bbox both clean.
    hard_warnings = [
        w for w in result.warnings
        if "pad overlap" in w or "kicad-cli pcb drc" in w
    ]
    assert hard_warnings == [], f"DRC/bbox warnings: {hard_warnings}"


# --- generate_connector orchestrator -----------------------------------


def test_generate_connector_emits_both_files(tmp_path: Path):
    """Footprint + symbol both written, both reference each other correctly."""
    result = generate_connector("JST_PH", pincount=4, out_dir=tmp_path / "jst4")
    assert isinstance(result, ConnectorBuildResult)
    assert result.ok, result.error
    assert result.kicad_mod_path.is_file()
    assert result.kicad_sym_path.is_file()
    assert result.symbol_name == "JST_PH_4"

    # Symbol carries the J reference prefix.
    sym_text = result.kicad_sym_path.read_text()
    assert '(property "Reference" "J"' in sym_text
    # Symbol references the footprint via the lib namespace.
    assert "kicad_mcp_connectors:JST_PH_4" in sym_text
    # 4 contacts + MP, the solder tabs (numbered pads, as stock: SR-3065).
    assert sym_text.count("(pin passive") == 5


def test_generate_connector_unknown_family_returns_structured_error(tmp_path: Path):
    result = generate_connector("NOTAREALFAMILY", pincount=2, out_dir=tmp_path)
    assert result.ok is False
    assert "unknown connector family" in (result.error or "").lower()
    assert "supported:" in (result.error or "").lower()


def test_generate_connector_pitch_override(tmp_path: Path):
    """Non-canonical pitch (e.g. 3.5 mm screw terminal) overrides the
    series default cleanly."""
    result = generate_connector(
        "SCREW_TERMINAL", pincount=2, pitch_mm=3.5, out_dir=tmp_path / "st35",
    )
    assert result.ok, result.error
    mod = result.kicad_mod_path.read_text()
    # Two pads 3.5 mm apart → centered at ±1.75.
    assert "-1.75" in mod and "1.75" in mod


def test_supported_families_sorted(tmp_path: Path):
    """All listed families are dispatchable via generate_connector."""
    families = supported_families()
    assert families == sorted(families)
    # Smoke: each one dispatches without raising. Per-family minimums and
    # required kwargs documented inline.
    per_family_args: dict[str, tuple[int, dict]] = {
        "PIN_HEADER":      (2, {}),
        "PIN_HEADER_SMT":  (2, {}),
        "JST_PH":          (2, {}),
        "JST_SH":          (2, {}),
        "JST_GH":          (2, {}),
        "JST_ZH":          (2, {}),
        "JST_XH":          (2, {}),
        "SCREW_TERMINAL":  (2, {}),
        "FFC":             (10, {"pitch_mm": 0.5}),
        "FPC":             (10, {"pitch_mm": 1.0}),
        "USB_C_16P":       (16, {}),     # spec-fixed pincount
        "USB_C_24P":       (24, {}),     # spec-fixed pincount
    }
    for fam in families:
        pincount, kwargs = per_family_args[fam]
        result = generate_connector(
            fam, pincount=pincount, out_dir=tmp_path / fam,
            run_kicad_drc=False, **kwargs,
        )
        assert result.ok, f"{fam}: {result.error}"


# --- kicad-cli round-trip on symbols -----------------------------------


@need_kicad_cli
def test_generate_connector_symbols_parse_via_kicad_cli(tmp_path: Path):
    """Generated .kicad_sym files parse cleanly via kicad-cli sym upgrade."""
    for fam, kw in [
        ("JST_PH", {"pincount": 4}),
        ("PIN_HEADER", {"pincount": 10, "rows": 1}),
        ("SCREW_TERMINAL", {"pincount": 2}),
    ]:
        result = generate_connector(fam, out_dir=tmp_path / fam, **kw)
        assert result.ok, result.error
        r = subprocess.run(
            ["kicad-cli", "sym", "upgrade", str(result.kicad_sym_path)],
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 0, (
            f"kicad-cli rejected {fam} symbol:\n{r.stderr}\n{r.stdout}"
        )


# --- FFC / FPC ribbon connectors ----------------------------------------


from kicad_mcp.connectors import (
    ffc_fpc, usb_c_24p_pin_signals, usb_c_receptacle_usb2_16p,
    usb_c_receptacle_usb3_24p,
)
from kicad_mcp.footprints import find_pad_overlaps
from kicad_mcp.footprints.parse import parse_kicad_mod


@pytest.mark.parametrize("pincount,pitch", [
    (10, 0.5), (30, 0.5), (50, 0.5),    # display ribbons
    (10, 1.0), (20, 1.0), (4, 1.0),     # printer / utility
    (8, 1.25),
    (12, 0.8),                           # less common but supported
])
def test_ffc_fpc_emits_pincount_pads_plus_mount_tabs(
    pincount: int, pitch: float, tmp_path: Path,
):
    fp = ffc_fpc(name=f"FFC_{pincount}_{pitch}", pincount=pincount, pitch_mm=pitch)
    mod = save_to_pretty(fp, tmp_path / "out.pretty", filename="X")
    text = mod.read_text()
    # pincount numbered SMD pads + 2 mount-tab pads (empty pin number)
    assert text.count("(pad ") == pincount + 2
    # Mount tabs use empty pin number convention
    assert text.count('(pad ""') == 2


def test_ffc_fpc_include_mount_tabs_false_drops_tabs(tmp_path: Path):
    fp = ffc_fpc(name="FFC_no_tabs", pincount=20, pitch_mm=0.5,
                 include_mount_tabs=False)
    mod = save_to_pretty(fp, tmp_path, filename="X")
    text = mod.read_text()
    assert text.count("(pad ") == 20
    assert '(pad ""' not in text


def test_ffc_fpc_pin1_is_rect_remaining_oval(tmp_path: Path):
    fp = ffc_fpc(name="FFC_10", pincount=10, pitch_mm=1.0)
    mod = save_to_pretty(fp, tmp_path, filename="X")
    text = mod.read_text()
    # Pin 1 = rectangular orientation marker
    assert "(pad 1 smd rect" in text
    # Pin 2+ = oval (slightly more datasheet-faithful than rect for FFC)
    assert "(pad 2 smd oval" in text


@pytest.mark.parametrize("pitch", [0.5, 0.8, 1.0, 1.25])
def test_ffc_fpc_no_pad_overlap(pitch: float, tmp_path: Path):
    fp = ffc_fpc(name=f"FFC_{pitch}", pincount=10, pitch_mm=pitch)
    mod = save_to_pretty(fp, tmp_path, filename="X")
    parsed = parse_kicad_mod(mod)
    assert find_pad_overlaps(parsed) == []


@pytest.mark.parametrize("pitch", [0.5, 0.8, 1.0, 1.25])
def test_ffc_fpc_drc_clean(pitch: float, tmp_path: Path):
    if not _kicad_cli_available():
        pytest.skip("kicad-cli not installed")
    fp = ffc_fpc(name=f"FFC_{pitch}", pincount=10, pitch_mm=pitch)
    mod = save_to_pretty(fp, tmp_path, filename="X")
    res = run_drc(mod)
    assert res.ok, f"DRC failed: {res.violations}"


def test_ffc_fpc_rejects_pad_wider_than_pitch():
    """Sanity guard: pad_width >= pitch is physically nonsensical."""
    with pytest.raises(ValueError, match="pad_width_mm"):
        ffc_fpc(name="bad", pincount=10, pitch_mm=0.5, pad_width_mm=0.8)


def test_ffc_fpc_rejects_pincount_below_2():
    with pytest.raises(ValueError, match="pincount"):
        ffc_fpc(name="bad", pincount=1, pitch_mm=0.5)


def test_ffc_fpc_unknown_pitch_requires_pad_dims():
    """Pitch outside the per-pitch defaults table needs explicit dims."""
    with pytest.raises(ValueError, match="no defaults"):
        ffc_fpc(name="x", pincount=10, pitch_mm=0.42)
    # Same call with explicit dims works.
    fp = ffc_fpc(name="x", pincount=10, pitch_mm=0.42,
                 pad_length_mm=1.5, pad_width_mm=0.25)
    assert fp is not None


# --- USB-C 16P receptacle -----------------------------------------------


def test_usb_c_16p_emits_16_signal_pads_plus_4_shield_plus_2_npth(tmp_path: Path):
    fp = usb_c_receptacle_usb2_16p(name="USB_C_TEST")
    mod = save_to_pretty(fp, tmp_path, filename="USB_C_TEST")
    text = mod.read_text()
    assert text.count("smd rect") == 16        # signal pads
    assert text.count("thru_hole oval") == 4   # shield mount tabs
    assert text.count("np_thru_hole") == 2     # alignment holes
    # All 8 A-pads + 8 B-pads present. KicadModTree's legacy module format
    # writes pad numbers unquoted — match both quoted and unquoted forms.
    for label in ("A1", "A4", "A5", "A6", "A7", "A8", "A9", "A12",
                  "B1", "B4", "B5", "B6", "B7", "B8", "B9", "B12"):
        assert (f'(pad "{label}"' in text or f"(pad {label} " in text), (
            f"missing pad {label}"
        )


def test_usb_c_16p_shares_only_its_power_lands(tmp_path: Path):
    """A1+B12 and A12+B1 (GND), A4+B9 and A9+B4 (VBUS) are one land each; the
    eight signals each have their own (positions: test_usb_c_16p_land_3051)."""
    fp = usb_c_receptacle_usb2_16p(name="USB_C_TEST")
    parsed = parse_kicad_mod(save_to_pretty(fp, tmp_path, filename="USB_C_TEST"))
    lands: dict = {}
    for pad in parsed.pads:
        if pad.pad_type == "smd":
            lands.setdefault(pad.position_mm, set()).add(pad.number)
    assert sorted(sorted(v) for v in lands.values() if len(v) > 1) == [
        ["A1", "B12"], ["A12", "B1"], ["A4", "B9"], ["A9", "B4"]]
    assert len(lands) == 12
    assert find_pad_overlaps(parsed) == []


def test_usb_c_16p_drc_clean(tmp_path: Path):
    """Clean but for what the GCT drawing itself draws: pegs 0.175 mm (GND) and
    0.210 mm (VBUS) from the power lands, under KiCad's built-in 0.25 mm hole
    clearance. Stock has the same gaps (SR-3051)."""
    if not _kicad_cli_available():
        pytest.skip("kicad-cli not installed")
    fp = usb_c_receptacle_usb2_16p(name="USB_C_TEST")
    mod = save_to_pretty(fp, tmp_path, filename="USB_C_TEST")
    res = run_drc(mod)
    for v in res.hard_violations():
        assert v.kind == "hole_clearance", v
        assert "actual 0.1751" in v.description or "actual 0.2099" in v.description, v
        assert any(i["description"].startswith("NPTH pad") for i in v.items), v


def test_usb_c_16p_shield_pads_share_pin_number(tmp_path: Path):
    """All 4 shield mount tabs use pin number 'SH' — schematic ties them
    all to chassis GND with a single net assignment."""
    fp = usb_c_receptacle_usb2_16p(name="USB_C_TEST")
    mod = save_to_pretty(fp, tmp_path, filename="USB_C_TEST")
    text = mod.read_text()
    # Match both quoted ("SH") and unquoted (SH) pin-number forms.
    sh_count = text.count('(pad "SH"') + text.count("(pad SH ")
    assert sh_count == 4


# --- USB-C 24P full SuperSpeed receptacle -------------------------------


def test_usb_c_24p_emits_24_signal_pads_plus_6_shield_plus_2_npth(tmp_path: Path):
    fp = usb_c_receptacle_usb3_24p(name="USB_C_24_TEST")
    mod = save_to_pretty(fp, tmp_path, filename="USB_C_24_TEST")
    text = mod.read_text()
    assert text.count("smd rect") == 24        # full 24-contact signal set
    # 6 shield / mounting tabs on net "SH" (match quoted + unquoted forms).
    assert text.count('(pad "SH" thru_hole oval') + text.count("(pad SH thru_hole oval") == 6
    assert text.count("np_thru_hole") == 2     # alignment holes
    # All A1..A12 + B1..B12 position pads present. KicadModTree's legacy
    # module writer emits pad numbers unquoted — accept both forms.
    labels = [f"A{i}" for i in range(1, 13)] + [f"B{i}" for i in range(1, 13)]
    for label in labels:
        assert (f'(pad "{label}"' in text or f"(pad {label} " in text), (
            f"missing pad {label}"
        )


def test_usb_c_24p_signal_map_covers_superspeed_pins():
    """The position→signal map carries the full USB 3.x pinout — the
    SuperSpeed diff pairs / CC / SBU / VBUS / GND that the 16P variant omits."""
    sig = usb_c_24p_pin_signals()
    # Every position A1..A12 / B1..B12 is mapped.
    expected = {f"A{i}" for i in range(1, 13)} | {f"B{i}" for i in range(1, 13)}
    assert set(sig) == expected
    # Spot-check the canonical USB-C pinout (both rows, dual-orientation).
    assert sig["A1"] == "GND" and sig["A12"] == "GND"
    assert sig["B1"] == "GND" and sig["B12"] == "GND"
    assert sig["A2"] == "SSTXp1" and sig["A3"] == "SSTXn1"
    assert sig["B2"] == "SSTXp2" and sig["B3"] == "SSTXn2"
    assert sig["A10"] == "SSRXn2" and sig["A11"] == "SSRXp2"
    assert sig["B10"] == "SSRXn1" and sig["B11"] == "SSRXp1"
    assert sig["A4"] == "VBUS" and sig["A9"] == "VBUS"
    assert sig["A5"] == "CC1" and sig["B5"] == "CC2"
    assert sig["A6"] == "Dp1" and sig["A7"] == "Dn1"
    assert sig["A8"] == "SBU1" and sig["B8"] == "SBU2"
    # These are exactly the pins the USB-2-only 16P variant leaves out.
    superspeed = {"SSTXp1", "SSTXn1", "SSTXp2", "SSTXn2",
                  "SSRXp1", "SSRXn1", "SSRXp2", "SSRXn2"}
    assert superspeed <= set(sig.values())


def test_usb_c_24p_no_pad_overlap(tmp_path: Path):
    """The 12 A/B point-symmetric pairs sit on opposite rows (not stacked),
    so no pad should coincide — validator must report zero overlaps."""
    fp = usb_c_receptacle_usb3_24p(name="USB_C_24_TEST")
    mod = save_to_pretty(fp, tmp_path, filename="USB_C_24_TEST")
    parsed = parse_kicad_mod(mod)
    assert find_pad_overlaps(parsed) == []


def test_usb_c_24p_shield_pads_share_pin_number(tmp_path: Path):
    """All 6 shield / mounting tabs use pin number 'SH' (single chassis-GND net)."""
    fp = usb_c_receptacle_usb3_24p(name="USB_C_24_TEST")
    mod = save_to_pretty(fp, tmp_path, filename="USB_C_24_TEST")
    text = mod.read_text()
    sh_count = text.count('(pad "SH"') + text.count("(pad SH ")
    assert sh_count == 6


def test_usb_c_24p_drc_clean(tmp_path: Path):
    """Clean but for the slotted peg: KiCad holds a slot to the 0.5 mm board-edge
    rule, and the JAE land puts it 0.25 mm from its neighbours (stock trips the
    same check, SR-3051)."""
    if not _kicad_cli_available():
        pytest.skip("kicad-cli not installed")
    fp = usb_c_receptacle_usb3_24p(name="USB_C_24_TEST")
    mod = save_to_pretty(fp, tmp_path, filename="USB_C_24_TEST")
    res = run_drc(mod)
    for v in res.hard_violations():
        assert v.kind == "copper_edge_clearance", v
        assert any(i["description"].startswith("NPTH pad") for i in v.items), v


def test_usb_c_16p_still_works_after_24p_addition(tmp_path: Path):
    """Regression guard: the original USB-2-only 16P variant is untouched —
    16 signal pads, no SuperSpeed contacts."""
    fp = usb_c_receptacle_usb2_16p(name="USB_C_16_TEST")
    mod = save_to_pretty(fp, tmp_path, filename="USB_C_16_TEST")
    text = mod.read_text()
    assert text.count("smd rect") == 16
    # SuperSpeed positions 2/3/10/11 are absent from the 16P land.
    for missing in ("A2", "A3", "A10", "A11", "B2", "B3", "B10", "B11"):
        assert (f'(pad "{missing}"' not in text and f"(pad {missing} " not in text)


# --- orchestrator routes for new families -------------------------------


def test_generate_connector_ffc_emits_mod_and_sym(tmp_path: Path):
    res = generate_connector("FFC", 20, out_dir=tmp_path / "ffc",
                             pitch_mm=0.5, run_kicad_drc=False)
    assert res.ok, res.error
    assert res.kicad_mod_path.is_file()
    assert res.kicad_sym_path.is_file()


def test_generate_connector_fpc_alias_works_like_ffc(tmp_path: Path):
    res = generate_connector("FPC", 30, out_dir=tmp_path / "fpc",
                             pitch_mm=1.0, run_kicad_drc=False)
    assert res.ok, res.error


def test_generate_connector_ffc_missing_pitch_errors(tmp_path: Path):
    res = generate_connector("FFC", 10, out_dir=tmp_path / "bad",
                             run_kicad_drc=False)
    assert not res.ok
    assert "pitch_mm" in (res.error or "")


def test_generate_connector_usb_c_16p_emits_mod_and_sym(tmp_path: Path):
    res = generate_connector("USB_C_16P", 16, out_dir=tmp_path / "usbc",
                             run_kicad_drc=False)
    assert res.ok, res.error
    assert res.kicad_mod_path.is_file()
    assert res.kicad_sym_path.is_file()


def test_generate_connector_usb_c_16p_wrong_pincount_errors(tmp_path: Path):
    res = generate_connector("USB_C_16P", 24, out_dir=tmp_path / "bad",
                             run_kicad_drc=False)
    assert not res.ok
    assert "16 SMD signal pins" in (res.error or "")


def test_generate_connector_usb_c_24p_emits_mod_and_sym(tmp_path: Path):
    res = generate_connector("USB_C_24P", 24, out_dir=tmp_path / "usbc24",
                             run_kicad_drc=False)
    assert res.ok, res.error
    assert res.kicad_mod_path.is_file()
    assert res.kicad_sym_path.is_file()
    # Full 24-contact land emitted.
    assert res.kicad_mod_path.read_text().count("smd rect") == 24


def test_generate_connector_usb_c_24p_wrong_pincount_errors(tmp_path: Path):
    res = generate_connector("USB_C_24P", 16, out_dir=tmp_path / "bad24",
                             run_kicad_drc=False)
    assert not res.ok
    assert "24 SMD signal pins" in (res.error or "")


# --- kicad-cli sym upgrade on new connector symbols ---------------------


@need_kicad_cli
def test_new_connector_symbols_parse_via_kicad_cli(tmp_path: Path):
    cases = [
        ("FFC", {"pincount": 30, "pitch_mm": 0.5}),
        ("USB_C_16P", {"pincount": 16}),
        ("USB_C_24P", {"pincount": 24}),
    ]
    for fam, kw in cases:
        result = generate_connector(fam, out_dir=tmp_path / fam,
                                     run_kicad_drc=False, **kw)
        assert result.ok, result.error
        r = subprocess.run(
            ["kicad-cli", "sym", "upgrade", str(result.kicad_sym_path)],
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 0, (
            f"kicad-cli rejected {fam} symbol:\n{r.stderr}\n{r.stdout}"
        )
