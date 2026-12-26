"""Phase 11d — real footprints into the emitted board.

Covers the resolver + ``.kicad_mod``->catalog adapter (offline, fake-fetch)
and one ``kicad-cli``-gated end-to-end on the kickoff's named part (TPS62840 +
its passives): with ``use_real_footprints=True`` the emitted ``.kicad_pcb``
carries the real LCSC land patterns (pad geometry differs from the generic
catalog) and stays DRC-clean, while the default-off path is byte-identical.

The fetch is faked throughout the offline tests — no network, no key — by
serving hand-authored ``.kicad_mod`` files whose geometry deliberately differs
from our generic catalog so "real geometry won" is observable.
"""
from __future__ import annotations

import glob
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.circuit_to_spec import circuit_to_spec
from kicad_mcp.authoring import footprint_resolver as fr

kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


@pytest.fixture(autouse=True)
def _isolate_footprint_catalog():
    """Snapshot + restore FOOTPRINT_CATALOG around every test.

    ``resolve_circuit_footprints`` registers real entries into the module-
    global catalog by design (a later ``build_project`` in the same process
    reads them). That's correct in production but would leak ``11d:*`` keys
    into other tests' catalog-iterating invariants (e.g.
    ``test_default_symbol_covers_every_multipin_family``). Restore the
    original catalog after each test so the global state stays clean.
    """
    saved = dict(pcb_writer.FOOTPRINT_CATALOG)
    try:
        yield
    finally:
        pcb_writer.FOOTPRINT_CATALOG.clear()
        pcb_writer.FOOTPRINT_CATALOG.update(saved)


# --- fake-fetch scaffolding -------------------------------------------------

# A real 0805 cap land pattern (KiCad-style geometry). Pad size + center
# differ from our generic catalog 0805 (1.20 x 1.40 @ +-0.95) so a geometry
# diff is observable.
REAL_0805 = """(footprint "C_0805_2012Metric"
  (layer "F.Cu")
  (attr smd)
  (pad "1" smd roundrect (at -0.9125 0) (size 1.025 1.40) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25))
  (pad "2" smd roundrect (at 0.9125 0) (size 1.025 1.40) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25))
)"""

# A real 1008 inductor land (bigger pads than the generic 1206 we'd pick).
REAL_1008 = """(footprint "L_1008_2520Metric"
  (layer "F.Cu")
  (attr smd)
  (pad "1" smd roundrect (at -1.10 0) (size 1.20 2.20) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25))
  (pad "2" smd roundrect (at 1.10 0) (size 1.20 2.20) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25))
)"""

# A through-hole footprint — since SR-314/SR-320 the emitter renders drills, so
# this now RESOLVES (real drilled lands) instead of falling back to SMD.
THRU_HOLE = """(footprint "D_THT"
  (layer "F.Cu")
  (attr through_hole)
  (pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu" "*.Mask"))
  (pad "2" thru_hole circle (at 2.54 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu" "*.Mask"))
)"""

# Three pads stacked at the same coord with different numbers — trips the
# validator's pad_overlap error.
BROKEN_OVERLAP = """(footprint "BROKEN"
  (layer "F.Cu")
  (attr smd)
  (pad "1" smd rect (at 0 0) (size 1.0 1.0) (layers "F.Cu"))
  (pad "2" smd rect (at 0 0) (size 1.0 1.0) (layers "F.Cu"))
  (pad "3" smd rect (at 0 0) (size 1.0 1.0) (layers "F.Cu"))
)"""


class FakeResult:
    def __init__(self, kmod: Path | None, ok: bool = True, reason=None):
        self.ok = ok
        self.kicad_mod_path = kmod
        self.backend = "fake-lcsc"
        self.pretty_dir = kmod.parent if kmod else None
        self.reason = reason


def _mod(tmp: Path, name: str, text: str) -> Path:
    p = tmp / f"{name}.kicad_mod"
    p.write_text(text)
    return p


def _fetch_serving(mapping: dict[str, Path]):
    """Build a fake fetch_fn that serves a .kicad_mod per MPN (miss -> not ok)."""
    def fetch(mpn, pretty_dir, *, manufacturer=None):
        kmod = mapping.get(mpn)
        if kmod is None:
            return FakeResult(None, ok=False, reason="not on fake LCSC")
        return FakeResult(kmod)
    return fetch


# --- adapter ----------------------------------------------------------------


def test_adapter_pad_geometry_and_rotation_swap(tmp_path: Path):
    from kicad_mcp.footprints.parse import parse_kicad_mod
    text = REAL_0805.replace("(at 0.9125 0)", "(at 0.9125 0 90)")  # rotate pad 2
    fp = parse_kicad_mod(_mod(tmp_path, "c", text))
    entry, warnings = fr.footprint_to_catalog_entry(fp)
    assert entry["namespace"] == "C_0805_2012Metric"
    assert entry["attr"] == "smd"
    assert not warnings
    pads = {n: (pos, size) for (n, pos, size) in entry["pads"]}
    assert pads["1"][1] == (1.025, 1.40)          # unrotated
    assert pads["2"][1] == (1.40, 1.025)          # 90deg -> w/h swapped


def test_adapter_flags_non_orthogonal_rotation(tmp_path: Path):
    from kicad_mcp.footprints.parse import parse_kicad_mod
    text = REAL_0805.replace("(at 0.9125 0)", "(at 0.9125 0 45)")
    fp = parse_kicad_mod(_mod(tmp_path, "c", text))
    entry, warnings = fr.footprint_to_catalog_entry(fp)
    assert any("non-orthogonal" in w for w in warnings)
    # size kept as-is when we can't axis-align it
    pads = {n: size for (n, _pos, size) in entry["pads"]}
    assert pads["2"] == (1.025, 1.40)


# --- resolver: success + every fallback branch ------------------------------


def test_resolver_resolves_and_rewrites(tmp_path: Path):
    kmod = _mod(tmp_path, "c0805", REAL_0805)
    circuit = {"parts": [{"ref": "C1", "type": "capacitor", "value": "10uF",
                          "mpn": "GRM21BR71A106KA73K"}]}
    annotated, report = fr.resolve_circuit_footprints(
        circuit, tmp_path / "lib.pretty",
        fetch_fn=_fetch_serving({"GRM21BR71A106KA73K": kmod}))
    assert report.ok
    assert len(report.resolved) == 1
    key = report.resolved[0].footprint_key
    assert annotated["parts"][0]["footprint"] == key
    assert key in pcb_writer.FOOTPRINT_CATALOG
    assert pcb_writer.FOOTPRINT_CATALOG[key]["namespace"] == "C_0805_2012Metric"


def test_resolver_fallback_no_mpn(tmp_path: Path):
    circuit = {"parts": [{"ref": "C1", "type": "capacitor", "value": "1uF"}]}
    annotated, report = fr.resolve_circuit_footprints(
        circuit, tmp_path / "lib.pretty", fetch_fn=_fetch_serving({}))
    assert not report.resolved
    assert report.fallback[0]["ref"] == "C1"
    assert "no MPN" in report.fallback[0]["reason"]
    assert "footprint" not in annotated["parts"][0]   # left for generic pick


def test_resolver_fallback_fetch_failed(tmp_path: Path):
    circuit = {"parts": [{"ref": "C1", "type": "capacitor", "value": "1uF",
                          "mpn": "NOT-ON-LCSC"}]}
    annotated, report = fr.resolve_circuit_footprints(
        circuit, tmp_path / "lib.pretty", fetch_fn=_fetch_serving({}))
    assert not report.resolved
    assert "fetch failed" in report.fallback[0]["reason"]


def test_resolver_resolves_thru_hole(tmp_path: Path):
    """SR-314/SR-320: a through-hole footprint now resolves — the entry carries
    ``pad_meta`` so the emitter renders real drills instead of falling back."""
    kmod = _mod(tmp_path, "dtht", THRU_HOLE)
    circuit = {"parts": [{"ref": "D1", "type": "diode", "value": "1N4148",
                          "mpn": "1N4148-THT"}]}
    annotated, report = fr.resolve_circuit_footprints(
        circuit, tmp_path / "lib.pretty",
        fetch_fn=_fetch_serving({"1N4148-THT": kmod}))
    assert report.ok
    assert len(report.resolved) == 1
    key = report.resolved[0].footprint_key
    entry = pcb_writer.FOOTPRINT_CATALOG[key]
    # Both pads carry through-hole metadata with the parsed drill.
    assert entry["pad_meta"]["1"]["pad_type"] == "thru_hole"
    assert entry["pad_meta"]["1"]["drill_mm"] == 0.8
    assert entry["pad_meta"]["2"]["drill_mm"] == 0.8


def test_resolver_fallback_validation_overlap(tmp_path: Path):
    kmod = _mod(tmp_path, "broken", BROKEN_OVERLAP)
    circuit = {"parts": [{"ref": "U1", "type": "ic", "value": "X",
                          "mpn": "BROKEN-PART"}]}
    annotated, report = fr.resolve_circuit_footprints(
        circuit, tmp_path / "lib.pretty",
        fetch_fn=_fetch_serving({"BROKEN-PART": kmod}))
    assert not report.resolved
    assert "validation failed" in report.fallback[0]["reason"]


def test_resolver_fallback_dropped_pads(tmp_path: Path):
    """A footprint with fewer pads than the symbol's pins falls back."""
    kmod = _mod(tmp_path, "c0805", REAL_0805)  # 2 pads
    circuit = {"parts": [{"ref": "U1", "type": "ic", "value": "X",
                          "mpn": "MISSING-PADS"}]}
    annotated, report = fr.resolve_circuit_footprints(
        circuit, tmp_path / "lib.pretty",
        fetch_fn=_fetch_serving({"MISSING-PADS": kmod}),
        pin_counts={"U1": 6})  # expect 6, footprint has 2
    assert not report.resolved
    assert "pad/pin mismatch" in report.fallback[0]["reason"]


def test_resolver_never_raises_on_fetch_exception(tmp_path: Path):
    def boom(mpn, pd, *, manufacturer=None):
        raise RuntimeError("backend exploded")
    circuit = {"parts": [{"ref": "C1", "type": "capacitor", "value": "1uF",
                          "mpn": "X"}]}
    annotated, report = fr.resolve_circuit_footprints(
        circuit, tmp_path / "lib.pretty", fetch_fn=boom)
    assert "fetch error" in report.fallback[0]["reason"]


def test_resolver_deterministic(tmp_path: Path):
    kmod = _mod(tmp_path, "c0805", REAL_0805)
    circuit = {"parts": [{"ref": "C1", "type": "capacitor", "value": "10uF",
                          "mpn": "GRM21BR71A106KA73K"}]}
    fetch = _fetch_serving({"GRM21BR71A106KA73K": kmod})
    a1, r1 = fr.resolve_circuit_footprints(circuit, tmp_path / "l.pretty", fetch_fn=fetch)
    a2, r2 = fr.resolve_circuit_footprints(circuit, tmp_path / "l.pretty", fetch_fn=fetch)
    assert r1.resolved[0].footprint_key == r2.resolved[0].footprint_key
    assert (pcb_writer.FOOTPRINT_CATALOG[r1.resolved[0].footprint_key]
            == pcb_writer.FOOTPRINT_CATALOG[r2.resolved[0].footprint_key])


# --- circuit_to_spec integration --------------------------------------------


def test_circuit_to_spec_real_footprint_wins_keeps_generic_symbol(tmp_path: Path):
    kmod = _mod(tmp_path, "c0805", REAL_0805)
    circuit = {"parts": [{"ref": "C1", "type": "capacitor", "value": "10uF",
                          "mpn": "GRM21BR71A106KA73K"}],
               "nets": [{"name": "N", "nodes": [["C1", "1"]]}]}
    spec, _rep = circuit_to_spec(
        circuit, {}, use_real_footprints=True,
        footprint_pretty_dir=str(tmp_path / "lib.pretty"),
        footprint_fetch_fn=_fetch_serving({"GRM21BR71A106KA73K": kmod}))
    c1 = next(p for p in spec["parts"] if p["ref"] == "C1")
    assert c1["footprint"].startswith(fr.LIB_PREFIX + ":")   # real key
    assert c1["symbol"] == "Device:C"                         # generic symbol kept
    assert spec["_phase11"]["footprint_resolution"]["resolved_count"] == 1


def test_circuit_to_spec_requires_pretty_dir():
    circuit = {"parts": [{"ref": "C1", "type": "capacitor", "value": "1uF"}]}
    with pytest.raises(ValueError, match="footprint_pretty_dir"):
        circuit_to_spec(circuit, {}, use_real_footprints=True)


def test_circuit_to_spec_default_off_has_no_resolution():
    circuit = {"parts": [{"ref": "C1", "type": "capacitor", "value": "1uF"}],
               "nets": []}
    spec, _ = circuit_to_spec(circuit, {})
    assert spec["_phase11"]["footprint_resolution"] is None
    assert spec["parts"][0]["footprint"] == "0805"  # generic


def test_flag_on_but_nothing_resolvable_is_byte_identical(tmp_path: Path):
    """use_real_footprints=True on a circuit with NO mpns emits the same PCB
    bytes as the default path — the opt-in adds nothing when there's nothing
    to resolve (every part falls back to generic)."""
    circuit = {"parts": [{"ref": "C1", "type": "capacitor", "value": "1uF"},
                         {"ref": "R1", "type": "resistor", "value": "10k"}],
               "nets": [{"name": "N", "nodes": [["C1", "1"], ["R1", "1"]]}]}
    spec_off, _ = circuit_to_spec(circuit, {})
    spec_on, _ = circuit_to_spec(
        circuit, {}, use_real_footprints=True,
        footprint_pretty_dir=str(tmp_path / "lib.pretty"),
        footprint_fetch_fn=_fetch_serving({}))
    a = build_project(spec_off, tmp_path / "off", project_name="x")
    b = build_project(spec_on, tmp_path / "on", project_name="x")
    assert (Path(a["files"]["pcb"]).read_text()
            == Path(b["files"]["pcb"]).read_text())


# --- exit criterion (kicad-cli gated) ---------------------------------------


def _tps62840_circuit() -> dict:
    f = glob.glob(str(Path(__file__).parent /
                  "datasets/phase_11/*/tps62840_sot563/ground_truth.json"))[0]
    return json.loads(Path(f).read_text())


@kicad_cli
def test_tps62840_real_footprints_drc_clean_and_geometry_differs(tmp_path: Path):
    """Exit criterion: TPS62840 + its passives. The passive lands are the REAL
    fetched land patterns (pad geometry != generic catalog), the IC keeps its
    generic catalog footprint, and the board is DRC-clean."""
    from kicad_mcp.cli import KiCadCli

    gt = _tps62840_circuit()
    primary = gt["primary_part"]
    # Simulate 11c: stamp MPNs on the buyable passives (R1 is design-dependent
    # -> stays generic, exercising the mixed real/fallback path).
    mpns = {"C1": "GRM21BR71A106KA73K", "C2": "GRM21BR71A106KA73K",
            "L1": "LQM2HPN2R2"}
    for p in gt["parts"]:
        if p["ref"] in mpns:
            p["mpn"] = mpns[p["ref"]]
    cap = _mod(tmp_path, "c0805", REAL_0805)
    ind = _mod(tmp_path, "l1008", REAL_1008)
    fetch = _fetch_serving({"GRM21BR71A106KA73K": cap, "LQM2HPN2R2": ind})

    meta = json.loads((Path(glob.glob(str(Path(__file__).parent /
        "datasets/phase_11/*/tps62840_sot563/meta.json"))[0])).read_text())
    spec, rep = circuit_to_spec(
        gt, {primary: gt["primary_part_pinmap"]},
        packages={primary: gt.get("package")},
        pin_counts={primary: meta.get("pin_count")},
        use_real_footprints=True,
        footprint_pretty_dir=str(tmp_path / "lib.pretty"),
        footprint_fetch_fn=fetch)
    assert rep.ok, f"unresolved pins: {rep.unresolved}"
    fpr = spec["_phase11"]["footprint_resolution"]
    assert fpr["resolved_count"] == 3   # C1, C2, L1
    assert any(f["ref"] == "R1" for f in fpr["fallback"])  # design-dependent

    res = build_project(spec, tmp_path / "proj", project_name="tps62840",
                        strict_footprints=True)
    pcb = Path(res["files"]["pcb"]).read_text()
    assert "C_0805_2012Metric" in pcb   # real cap land emitted
    assert "L_1008_2520Metric" in pcb   # real inductor land emitted

    # Geometry diff: the real cap pad (1.025 x 1.40) isn't the generic 0805
    # pad (1.20 x 1.40) — prove the real land actually changed the copper.
    # The fetched file is emitted verbatim (#576): its own numbers, not %.4f.
    assert "(size 1.025 1.4)" in pcb       # real cap pad
    assert "(size 1.2000 1.4000)" not in pcb   # generic 0805 pad absent

    cli = KiCadCli()
    drc = cli.drc(res["files"]["pcb"], report_path=tmp_path / "drc.json",
                  schematic_parity=False)
    assert drc.returncode == 0
    violations = drc.report.get("violations", []) or []
    assert not violations, f"DRC violations: {sorted({v['type'] for v in violations})}"
