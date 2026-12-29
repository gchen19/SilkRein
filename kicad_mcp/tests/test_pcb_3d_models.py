"""SR-318 — emitted synthetic footprints carry ``(model …)`` 3D references.

Contract under test:
* every static ``FOOTPRINT_CATALOG`` key resolves to a KiCad-bundled 3D
  shape that actually exists on disk (except the documented no-counterpart
  key ``LQFN-40_RVF``);
* chip passives pick their body by ref prefix (C → capacitor, L → inductor,
  D → diode, with the missing D_0402 falling back to the generic R chip);
* ``build_pcb`` writes one ``(model "${KICAD10_3DMODEL_DIR}/…")`` block per
  footprint;
* ``KiCadCli`` exports define ``KICAD10_3DMODEL_DIR`` when unset so the
  substitution resolves headlessly, and ``kicad-cli pcb export step`` then
  produces a board with component solids (well beyond bare-board size).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import (
    FOOTPRINT_3D_MODEL,
    FOOTPRINT_CATALOG,
    STATIC_FOOTPRINT_FAMILIES,
    build_pcb,
    footprint_namespace_for,
    model_3d_for,
)
from kicad_mcp.threed.index import detect_kicad_3dmodel_dir

_MODELS_ROOT = detect_kicad_3dmodel_dir()
needs_3dmodels = pytest.mark.skipif(
    _MODELS_ROOT is None, reason="no KiCad 3dmodels dir on this machine")


def _has_kicad_cli() -> bool:
    try:
        from kicad_mcp.cli import find_kicad_cli
        return find_kicad_cli() is not None
    except Exception:
        return False


needs_kicad = pytest.mark.skipif(not _has_kicad_cli(), reason="kicad-cli not found")

# Keys with no bundled 3D counterpart (documented in pcb_writer): the only
# catalog entries allowed to emit no (model) block.
#
# SR-1301 — the four chip-passive sizes SR-1227 added are no longer here. SR-1287
# declared them because this box had no 3dmodels library to verify against;
# that blocker is gone (the KiCad 10 AppImage's 2.1 GB / 7,236-model tree
# extracts via `install_3d_library`, and `detect_kicad_3dmodel_dir` finds the
# cache with no env var), so they are now MAPPED and checked against real
# files by `test_every_mapped_step_exists_on_disk` below.
_KNOWN_UNMAPPED = {"LQFN-40_RVF"}

#: Chip-passive sizes deliberately absent from ``_PASSIVE_3D_STEM``. Kept
#: separate from ``_KNOWN_UNMAPPED`` so the guard below reads as what it is: a
#: decision about the passive table, not about the catalog at large. Empty
#: since SR-1301 — every land size has a verified body — but the mechanism stays:
#: it is what makes the next unmapped size fail on purpose.
_PASSIVE_SIZES_WITHOUT_A_3D_STEM: set[str] = set()

_SPEC = {
    "parts": [
        {"ref": "U1", "value": "NE555", "footprint": "SOIC-8", "at_mm": [100, 50]},
        {"ref": "U2", "value": "REG", "footprint": "SOT-23-6", "at_mm": [112, 50]},
        {"ref": "R1", "value": "10k", "footprint": "0805", "at_mm": [100, 60]},
        {"ref": "C1", "value": "100n", "footprint": "0603", "at_mm": [106, 60]},
        {"ref": "L1", "value": "10u", "footprint": "0603", "at_mm": [112, 60]},
        {"ref": "D1", "value": "LED", "footprint": "0402", "at_mm": [118, 60]},
    ],
    "nets": [
        {"name": "GND", "nodes": [["U1", "1"], ["R1", "2"], ["C1", "2"]]},
        {"name": "VCC", "nodes": [["U1", "8"], ["R1", "1"], ["C1", "1"],
                                  ["U2", "1"], ["L1", "1"], ["D1", "1"]]},
    ],
}


def test_every_catalog_key_is_mapped_or_documented():
    # STATIC_FOOTPRINT_FAMILIES, not the live FOOTPRINT_CATALOG (SR-382 §B / SR-514):
    # register_footprint() mutates the catalog process-globally with no teardown,
    # so iterating it here made this assertion depend on whatever ran earlier in
    # the same xdist worker (the reported "extra" key differed every run —
    # {'RWL0009A'}, {'LQFN-40_RVF'}, {'01005','0201'}…). Runtime-registered
    # entries come from external libraries and carry their own model refs; the
    # invariant this test asserts is about the families this module SHIPS.
    unmapped = {
        key for key in STATIC_FOOTPRINT_FAMILIES
        if model_3d_for("U1", key) is None
    }
    assert unmapped == _KNOWN_UNMAPPED


def test_every_passive_family_decides_its_3d_stem():
    """SR-1287 — the guard the red asked for: adding a chip-passive size must
    FAIL ON PURPOSE until somebody decides its 3D body.

    `_PASSIVE_FAMILIES` (the land table) and `_PASSIVE_3D_STEM` (the body
    table) are two halves of one fact and nothing tied them together, so SR-1227
    could grow the first by four sizes and leave the second untouched — turning
    `test_every_catalog_key_is_mapped_or_documented` red for a reason that had
    nothing to do with 3D models. This is the
    `fixture_change_orphans_a_dependant_test` shape: a table is a fixture.

    Either half may legitimately move; what may not happen is moving one
    SILENTLY. A new size must be mapped, or declared here with a reason.
    """
    from kicad_mcp.authoring.pcb.footprint_catalog import _PASSIVE_FAMILIES
    from kicad_mcp.authoring.pcb.footprint_registry import _PASSIVE_3D_STEM

    undecided = (set(_PASSIVE_FAMILIES)
                 - set(_PASSIVE_3D_STEM)
                 - _PASSIVE_SIZES_WITHOUT_A_3D_STEM)
    assert not undecided, (
        f"chip-passive sizes added to _PASSIVE_FAMILIES with no 3D decision: "
        f"{sorted(undecided)}. Either add a stem to _PASSIVE_3D_STEM (verified "
        f"against a real 3dmodels library — a wrong path breaks STEP export) "
        f"or declare it in _PASSIVE_SIZES_WITHOUT_A_3D_STEM with the reason.")

    stale = _PASSIVE_SIZES_WITHOUT_A_3D_STEM & set(_PASSIVE_3D_STEM)
    assert not stale, (
        f"these now HAVE a 3D stem — drop them from "
        f"_PASSIVE_SIZES_WITHOUT_A_3D_STEM and from _KNOWN_UNMAPPED: "
        f"{sorted(stale)}")

    orphaned = _PASSIVE_SIZES_WITHOUT_A_3D_STEM - set(_PASSIVE_FAMILIES)
    assert not orphaned, (
        f"declared as body-less but no longer a passive family: "
        f"{sorted(orphaned)}")


def test_passive_body_follows_ref_prefix():
    assert "Resistor_SMD.3dshapes/R_0805" in model_3d_for("R1", "0805")[0]
    assert "Capacitor_SMD.3dshapes/C_0603" in model_3d_for("C3", "0603")[0]
    assert "Inductor_SMD.3dshapes/L_1206" in model_3d_for("L2", "1206")[0]
    assert "Diode_SMD.3dshapes/D_0603" in model_3d_for("D1", "0603")[0]
    # KiCad ships no D_0402 — falls back to the generic R chip body.
    assert "Resistor_SMD.3dshapes/R_0402" in model_3d_for("D9", "0402")[0]
    # Unknown prefix falls back to R too.
    assert "Resistor_SMD.3dshapes/R_0805" in model_3d_for("FB1", "0805")[0]


def test_passive_body_for_the_sizes_1227_added():
    """SR-1301 — the four >1206 sizes resolve, and 2220 substitutes the CAPACITOR
    body rather than the resistor one.

    2220 (5.7 x 5.0 mm) is a bulk ceramic size and `C_2220_5750Metric` is the
    only class KiCad bundles for it — so it is the one size where the historic
    "fall back to R" rule would have emitted a path to a file that does not
    exist. `_PASSIVE_3D_FALLBACK` makes the fallback class per-size for exactly
    this. (`test_every_mapped_step_exists_on_disk` is what proves the claim
    against real files; this pins the intent.)"""
    assert "Capacitor_SMD.3dshapes/C_1210" in model_3d_for("C7", "1210")[0]
    assert "Inductor_SMD.3dshapes/L_1812" in model_3d_for("L4", "1812")[0]
    assert "Resistor_SMD.3dshapes/R_2512" in model_3d_for("R9", "2512")[0]
    # No D body at these sizes → the generic R chip, as at 0402.
    assert "Resistor_SMD.3dshapes/R_1210" in model_3d_for("D3", "1210")[0]
    assert "Resistor_SMD.3dshapes/R_2512" in model_3d_for("D8", "2512")[0]
    # 2220: R/L/D all substitute the capacitor body, because R_2220 is the
    # model KiCad does NOT ship.
    assert "Capacitor_SMD.3dshapes/C_2220" in model_3d_for("C2", "2220")[0]
    for ref in ("R2", "L2", "D2", "FB2"):
        assert "Capacitor_SMD.3dshapes/C_2220" in model_3d_for(ref, "2220")[0], ref


def test_footprint_name_follows_ref_prefix():
    """SR-417 — the emitted footprint NAME carries the component class, using
    the same ref-prefix vocabulary the 3D-body picker uses."""
    assert footprint_namespace_for("R1", "0805") == "kicad_mcp:R_0805"
    assert footprint_namespace_for("C3", "0402") == "kicad_mcp:C_0402"
    assert footprint_namespace_for("L2", "0402") == "kicad_mcp:L_0402"
    assert footprint_namespace_for("D1", "0603") == "kicad_mcp:D_0603"
    # Unlike the 3D body (KiCad bundles no D_0402 model), the NAME keeps the
    # class — the model fallback is about asset availability, not identity.
    assert footprint_namespace_for("D9", "0402") == "kicad_mcp:D_0402"
    # Unknown prefixes fall back to R, matching model_3d_for.
    assert footprint_namespace_for("FB1", "0805") == "kicad_mcp:R_0805"
    # Non-passive catalog keys keep their static namespace…
    assert (footprint_namespace_for("U1", "SOIC-8")
            == FOOTPRINT_CATALOG["SOIC-8"]["namespace"])
    # …and unknown ids pass through verbatim.
    assert footprint_namespace_for("J1", "Connector:USB_X") == "Connector:USB_X"


def test_build_pcb_emits_class_correct_passive_names(tmp_path):
    """SR-417 — a cap/inductor/diode on a chip land is no longer named R_*."""
    pcb = tmp_path / "i417.kicad_pcb"
    assert build_pcb(_SPEC, pcb)["ok"]
    names = re.findall(r'\(footprint "([^"]+)"', pcb.read_text())
    for expected in ("kicad_mcp:R_0805", "kicad_mcp:C_0603",
                     "kicad_mcp:L_0603", "kicad_mcp:D_0402"):
        assert expected in names, (expected, names)


def test_model_paths_use_kicad10_path_variable():
    for key in FOOTPRINT_CATALOG:
        resolved = model_3d_for("U1", key)
        if resolved is None:
            continue
        path, offset = resolved
        assert path.startswith("${KICAD10_3DMODEL_DIR}/"), (key, path)
        assert path.endswith(".step"), (key, path)
        assert len(offset) == 3


@needs_3dmodels
def test_every_mapped_step_exists_on_disk():
    """The map was hand-verified against the installed library; keep it honest."""
    missing = []
    # Static IC/package map…
    for key in FOOTPRINT_3D_MODEL:
        rel = FOOTPRINT_3D_MODEL[key]
        if not (_MODELS_ROOT / rel).is_file():
            missing.append((key, rel))
    # …and every passive prefix × size combination the resolver can emit.
    #
    # SR-1301: driven off `_PASSIVE_3D_STEM` itself, not a hard-coded size list.
    # The old literal ("0402","0603","0805","1206") had both failure modes of
    # `fixture_change_orphans_a_dependant_test` at once — it never checked
    # 01005/0201, which WERE mapped, and it could not have caught a new size's
    # bad path, which is exactly what this test is for. It is also what proves
    # the `_PASSIVE_3D_FALLBACK` substitution resolves: a (class, size) hole
    # that fell back to a non-existent body would land here.
    from kicad_mcp.authoring.pcb.footprint_registry import _PASSIVE_3D_STEM
    for prefix in ("R", "C", "L", "D"):
        for size in sorted(_PASSIVE_3D_STEM):
            path, _ = model_3d_for(f"{prefix}1", size)
            rel = path.split("${KICAD10_3DMODEL_DIR}/", 1)[1]
            if not (_MODELS_ROOT / rel).is_file():
                missing.append((f"{prefix}_{size}", rel))
    assert not missing, f"mapped 3D models missing on disk: {missing}"


def test_build_pcb_emits_model_block_per_part(tmp_path):
    pcb = tmp_path / "i318.kicad_pcb"
    res = build_pcb(_SPEC, pcb)
    assert res["ok"]
    txt = pcb.read_text()
    models = re.findall(r'\(model "([^"]+)"', txt)
    assert len(models) == len(_SPEC["parts"])
    assert all(m.startswith("${KICAD10_3DMODEL_DIR}/") for m in models)
    # Ref-prefix-aware passive bodies made it into the file.
    assert any("Capacitor_SMD.3dshapes/C_0603" in m for m in models)
    assert any("Inductor_SMD.3dshapes/L_0603" in m for m in models)
    assert any("Package_SO.3dshapes/SOIC-8" in m for m in models)


@needs_kicad
@needs_3dmodels
def test_step_export_contains_component_solids(tmp_path):
    """End-to-end: bare-board STEP was ~9 KB (SR-318); with model refs the
    export must grow well beyond that and name the component shapes."""
    from kicad_mcp.cli import KiCadCli

    pcb = tmp_path / "i318.kicad_pcb"
    assert build_pcb(_SPEC, pcb)["ok"]
    out = tmp_path / "i318.step"
    res = KiCadCli().export_pcb_3d(pcb, out, fmt="step")
    assert res.ok, res.stderr
    assert out.is_file()
    size = out.stat().st_size
    assert size > 100_000, f"STEP is {size} bytes — looks like a bare board"
    txt = out.read_text(errors="replace")
    for solid in ("SOIC-8", "SOT-23-6", "R_0805", "C_0603"):
        assert solid in txt, f"missing component solid {solid!r} in STEP"


def test_subprocess_env_defines_3dmodel_dir(monkeypatch):
    from kicad_mcp.cli import _subprocess_env

    # Both set → inherit parent env unchanged (None).
    monkeypatch.setenv("KICAD10_3DMODEL_DIR", "/somewhere")
    monkeypatch.setenv("KICAD_3DMODEL_DIR", "/elsewhere")
    assert _subprocess_env() is None

    # KiCad never defines the unversioned name: it follows the versioned one.
    monkeypatch.delenv("KICAD_3DMODEL_DIR")
    env = _subprocess_env()
    assert (env["KICAD10_3DMODEL_DIR"], env["KICAD_3DMODEL_DIR"]) == ("/somewhere",) * 2

    monkeypatch.delenv("KICAD10_3DMODEL_DIR", raising=False)
    env = _subprocess_env()
    if _MODELS_ROOT is None:
        assert env is None  # non-fatal when KiCad isn't installed
    else:
        assert env is not None
        assert Path(env["KICAD10_3DMODEL_DIR"]).is_dir()
        # Rest of the environment is inherited, not replaced.
        assert env.get("PATH") == os.environ.get("PATH")
