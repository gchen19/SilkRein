"""Phase 10d — external footprint backend tests.

All offline / CI-safe. No live HTTP: network-touching backends are exercised
through injected fakes or by mocking the DigiKey HTTP boundary (mirrors
``test_digikey_backend.py`` + ``test_datasheets.py``'s opener-injection
pattern).

Coverage:
  * Protocol conformance — every registered backend isinstance(FootprintBackend).
  * Registry / dispatch — register/get/unknown-name diagnostic.
  * Env-var-missing diagnostics — DigiKey + SnapEDA report cleanly when unset.
  * Owned-output .pretty write + provenance sidecar (deterministic timestamp).
  * SnapEDA stub structured-blocker path.
  * UltraLibrarian offline local-bundle adoption (reproduces the
    solar_charger ul_*/ shape with a synthetic bundle).
  * fetch_footprint multi-backend dispatch with a fake backend.
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from kicad_mcp.footprints import (
    DigiKeyBackend, FetchResult, FootprintArtifact, FootprintBackend,
    FootprintQuery, LCSCBackend, SnapedaBackend, UltraLibrarianBackend,
    adopt_artifact, fetch_footprint, get_backend, register_backend,
    registered_backends, write_provenance,
)
from kicad_mcp.footprints import registry as reg


# --- a minimal fake backend for dispatch tests -----------------------------


class _FakeBackend:
    """In-memory backend that writes a trivial .kicad_mod on fetch."""

    name = "fake"

    def __init__(self, *, ok: bool = True, available: bool = True,
                 reason: str = "fake unavailable"):
        self._ok = ok
        self._available = available
        self._reason = reason

    def available(self) -> tuple[bool, str]:
        return (self._available, "fake ready" if self._available else self._reason)

    def fetch(self, query: FootprintQuery, out_dir: Path) -> FootprintArtifact:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        if not self._ok:
            return FootprintArtifact(ok=False, source=self.name, reason="fetch failed")
        mod = out_dir / "fake.kicad_mod"
        mod.write_text("(footprint \"FAKE\" (layer F.Cu))")
        sym = out_dir / "fake.kicad_sym"
        sym.write_text("(kicad_symbol_lib)")
        return FootprintArtifact(
            ok=True, source=self.name,
            kicad_mod_path=mod, symbol_path=sym,
            raw_metadata={"matched": query.part_number},
        )


# --- protocol conformance ---------------------------------------------------


@pytest.mark.parametrize("backend", [
    LCSCBackend(), DigiKeyBackend(), UltraLibrarianBackend(), SnapedaBackend(),
])
def test_backends_conform_to_protocol(backend):
    assert isinstance(backend, FootprintBackend)
    # name attr + the two protocol methods exist and are callable.
    assert isinstance(backend.name, str) and backend.name
    avail = backend.available()
    assert isinstance(avail, tuple) and len(avail) == 2
    assert isinstance(avail[0], bool) and isinstance(avail[1], str)


def test_fake_backend_conforms():
    assert isinstance(_FakeBackend(), FootprintBackend)


# --- registry / dispatch ----------------------------------------------------


def test_default_backends_registered():
    names = registered_backends()
    for expected in ("lcsc", "digikey", "ultralibrarian"):
        assert expected in names


def test_snapeda_not_registered():
    """Issue SR-251 — SnapEDA is a retired, unverified stub. It must NOT be in
    the default backend registry (nor the fetch order) so it can't be invoked
    on any default path and doesn't imply coverage."""
    assert "snapeda" not in registered_backends()
    assert "snapeda" not in reg.DEFAULT_BACKEND_ORDER
    # The class survives for future verification but is flagged retired.
    from kicad_mcp.footprints import snapeda as snapeda_mod
    assert snapeda_mod.ENABLED is False


def test_get_backend_returns_instance():
    be = get_backend("lcsc")
    assert isinstance(be, LCSCBackend)
    assert isinstance(be, FootprintBackend)


def test_get_backend_unknown_name_diagnostic():
    with pytest.raises(KeyError) as ei:
        get_backend("does-not-exist")
    msg = str(ei.value)
    assert "does-not-exist" in msg
    # Lists known backends so the agent can correct itself.
    assert "lcsc" in msg


def test_register_backend_roundtrip():
    register_backend("unittest_fake", lambda: _FakeBackend())
    try:
        assert "unittest_fake" in registered_backends()
        assert isinstance(get_backend("unittest_fake"), _FakeBackend)
    finally:
        reg._FACTORIES.pop("unittest_fake", None)


# --- env-var-missing diagnostics --------------------------------------------


def test_digikey_unavailable_without_creds(monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    ok, why = DigiKeyBackend().available()
    assert ok is False
    assert "DIGIKEY_CLIENT_ID" in why and "DIGIKEY_CLIENT_SECRET" in why


def test_snapeda_unavailable_without_key(monkeypatch):
    monkeypatch.delenv("SNAPEDA_API_KEY", raising=False)
    ok, why = SnapedaBackend().available()
    assert ok is False
    assert "SNAPEDA_API_KEY" in why


def test_snapeda_available_with_key(monkeypatch):
    # With a key the backend is usable (endpoint shapes flagged UNVERIFIED in
    # the message but available() reports True so it can be attempted).
    monkeypatch.setenv("SNAPEDA_API_KEY", "pretend-key")
    ok, why = SnapedaBackend().available()
    assert ok is True
    assert "UNVERIFIED" in why


def test_ultralibrarian_unavailable_without_digikey(monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    ok, why = UltraLibrarianBackend().available()
    assert ok is False
    # Should mention the offline escape hatch.
    assert "ul_bundle" in why


# --- SnapEDA key-gated refusal path -----------------------------------------


def test_snapeda_fetch_refuses_without_key(monkeypatch, tmp_path):
    monkeypatch.delenv("SNAPEDA_API_KEY", raising=False)
    art = SnapedaBackend().fetch(FootprintQuery("LM358"), tmp_path)
    assert art.ok is False
    assert art.source == "snapeda"
    assert "SNAPEDA_API_KEY" in (art.reason or "")
    # No files written when refused.
    assert list(tmp_path.iterdir()) == []


def test_snapeda_via_fetch_footprint_is_unknown_backend(monkeypatch, tmp_path):
    # Issue SR-251 — snapeda is retired / unregistered, so explicitly asking for
    # it fails at lookup (not at the availability gate).
    monkeypatch.delenv("SNAPEDA_API_KEY", raising=False)
    res = fetch_footprint("LM358", tmp_path / "lib.pretty", backend="snapeda")
    assert res.ok is False
    assert any(a["backend"] == "snapeda" and a["stage"] == "lookup"
               for a in res.attempts)


# --- provenance sidecar (deterministic, no live clock) ----------------------


def test_write_provenance_uses_explicit_timestamp(tmp_path):
    art = FootprintArtifact(
        ok=True, source="lcsc",
        kicad_mod_path=tmp_path / "C1.kicad_mod",
        raw_metadata={"lcsc_id": "C1"},
    )
    prov = write_provenance(
        tmp_path, part_number="LM358", backend="lcsc", artifact=art,
        manufacturer="TI", timestamp="2026-05-28T00:00:00Z",
    )
    data = json.loads(prov.read_text())
    assert data["part_number"] == "LM358"
    assert data["manufacturer"] == "TI"
    assert data["source_backend"] == "lcsc"
    assert data["timestamp"] == "2026-05-28T00:00:00Z"
    assert data["vendor_metadata"]["lcsc_id"] == "C1"


def test_write_provenance_no_timestamp_is_null(tmp_path):
    art = FootprintArtifact(ok=True, source="lcsc", raw_metadata={})
    prov = write_provenance(tmp_path, part_number="X", backend="lcsc", artifact=art)
    data = json.loads(prov.read_text())
    assert data["timestamp"] is None


def test_write_provenance_falls_back_to_metadata_timestamp(tmp_path):
    art = FootprintArtifact(
        ok=True, source="lcsc",
        raw_metadata={"timestamp": "2024-01-01T00:00:00Z"},
    )
    prov = write_provenance(tmp_path, part_number="X", backend="lcsc", artifact=art)
    data = json.loads(prov.read_text())
    assert data["timestamp"] == "2024-01-01T00:00:00Z"


def test_provenance_is_deterministic(tmp_path):
    """Same inputs → byte-identical sidecar (sorted keys, no live clock)."""
    art = FootprintArtifact(ok=True, source="lcsc", raw_metadata={"lcsc_id": "C1"})
    p1 = write_provenance(tmp_path / "a", part_number="X", backend="lcsc",
                          artifact=art, timestamp="T")
    p2 = write_provenance(tmp_path / "b", part_number="X", backend="lcsc",
                          artifact=art, timestamp="T")
    assert p1.read_bytes() == p2.read_bytes()


# --- owned-output adoption --------------------------------------------------


def test_adopt_artifact_writes_pretty_and_provenance(tmp_path):
    # Backend wrote files in a scratch dir with arbitrary names.
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (scratch / "weird-name.kicad_mod").write_text("(footprint \"X\")")
    (scratch / "weird-name.kicad_sym").write_text("(kicad_symbol_lib)")
    art = FootprintArtifact(
        ok=True, source="lcsc",
        kicad_mod_path=scratch / "weird-name.kicad_mod",
        symbol_path=scratch / "weird-name.kicad_sym",
        raw_metadata={"lcsc_id": "C123"},
    )
    pretty = tmp_path / "mylib.pretty"
    res = adopt_artifact(art, pretty, part_number="LM358", backend="lcsc",
                         manufacturer="TI", timestamp="2026-05-28")
    assert res.ok
    # File renamed to the part number stem and dropped in the owned dir.
    assert (pretty / "LM358.kicad_mod").is_file()
    assert (pretty / "LM358.kicad_sym").is_file()
    assert (pretty / "LM358.provenance.json").is_file()
    # Provenance names the owned files, not the scratch ones.
    data = json.loads((pretty / "LM358.provenance.json").read_text())
    assert data["files"]["kicad_mod"] == "LM358.kicad_mod"


def test_safe_stem_sanitizes_slashes(tmp_path):
    scratch = tmp_path / "s"
    scratch.mkdir()
    (scratch / "x.kicad_mod").write_text("(footprint \"X\")")
    art = FootprintArtifact(ok=True, source="digikey",
                            kicad_mod_path=scratch / "x.kicad_mod")
    res = adopt_artifact(art, tmp_path / "lib.pretty",
                         part_number="MCP2221A-I/SL", backend="digikey")
    # The '/' must not create a subdirectory.
    assert res.kicad_mod_path is not None
    assert res.kicad_mod_path.parent == (tmp_path / "lib.pretty")
    assert "MCP2221A-I_SL" in res.kicad_mod_path.name


# --- fetch_footprint dispatch -----------------------------------------------


def test_fetch_footprint_with_explicit_fake_backend(tmp_path):
    register_backend("unittest_fake_ok", lambda: _FakeBackend(ok=True))
    try:
        res = fetch_footprint("LM358", tmp_path / "lib.pretty",
                              backend="unittest_fake_ok", timestamp="T")
        assert res.ok
        assert res.backend == "unittest_fake_ok"
        assert (tmp_path / "lib.pretty" / "LM358.kicad_mod").is_file()
        assert (tmp_path / "lib.pretty" / "LM358.provenance.json").is_file()
    finally:
        reg._FACTORIES.pop("unittest_fake_ok", None)


def test_fetch_footprint_falls_through_to_working_backend(tmp_path, monkeypatch):
    """First backend unavailable, second fails fetch, third succeeds."""
    register_backend("u_unavail", lambda: _FakeBackend(available=False))
    register_backend("u_failfetch", lambda: _FakeBackend(ok=False))
    register_backend("u_ok", lambda: _FakeBackend(ok=True))
    monkeypatch.setattr(reg, "DEFAULT_BACKEND_ORDER",
                        ("u_unavail", "u_failfetch", "u_ok"))
    try:
        res = fetch_footprint("LM358", tmp_path / "lib.pretty")
        assert res.ok
        assert res.backend == "u_ok"
        # Both prior failures recorded.
        stages = {(a["backend"], a["stage"]) for a in res.attempts}
        assert ("u_unavail", "available") in stages
        assert ("u_failfetch", "fetch") in stages
    finally:
        for n in ("u_unavail", "u_failfetch", "u_ok"):
            reg._FACTORIES.pop(n, None)


def test_fetch_footprint_all_fail_returns_structured(tmp_path, monkeypatch):
    register_backend("u_bad", lambda: _FakeBackend(available=False))
    monkeypatch.setattr(reg, "DEFAULT_BACKEND_ORDER", ("u_bad",))
    try:
        res = fetch_footprint("NOPART", tmp_path / "lib.pretty")
        assert res.ok is False
        assert "NOPART" in res.reason
        assert res.attempts and res.attempts[0]["backend"] == "u_bad"
    finally:
        reg._FACTORIES.pop("u_bad", None)


# --- UltraLibrarian offline bundle adoption ---------------------------------


def _make_ul_bundle_dir(root: Path) -> Path:
    """Build a synthetic UL bundle mirroring solar_charger's ul_*/ layout:
    KiCADv6/<ts>.kicad_sym + KiCADv6/footprints.pretty/X.kicad_mod + X.stp."""
    bundle = root / "ul_BQ25622RYKR"
    kv6 = bundle / "KiCADv6"
    pretty = kv6 / "footprints.pretty"
    pretty.mkdir(parents=True)
    (kv6 / "2025-05-18_23-55-37.kicad_sym").write_text("(kicad_symbol_lib)")
    (pretty / "WQFN-HR18__RYK_TEX.kicad_mod").write_text("(footprint \"WQFN-HR18\")")
    (bundle / "RYK0018A.stp").write_text("ISO-10303-21;")
    return bundle


def test_ultralibrarian_adopts_local_bundle_dir(tmp_path):
    bundle = _make_ul_bundle_dir(tmp_path)
    out = tmp_path / "out"
    art = UltraLibrarianBackend().fetch(
        FootprintQuery("BQ25622RYKR", extra={"ul_bundle": str(bundle)}), out,
    )
    assert art.ok, art.reason
    assert art.kicad_mod_path is not None and art.kicad_mod_path.is_file()
    assert art.symbol_path is not None and art.symbol_path.is_file()
    assert art.step_path is not None and art.step_path.is_file()
    assert art.raw_metadata["mode"] == "local_bundle"


def test_ultralibrarian_local_bundle_via_fetch_footprint(tmp_path):
    bundle = _make_ul_bundle_dir(tmp_path)
    res = fetch_footprint(
        "BQ25622RYKR", tmp_path / "owned.pretty",
        backend="ultralibrarian",
        extra={"ul_bundle": str(bundle)}, timestamp="2026-05-28",
    )
    assert res.ok, res.reason
    assert (tmp_path / "owned.pretty" / "BQ25622RYKR.kicad_mod").is_file()
    assert (tmp_path / "owned.pretty" / "BQ25622RYKR.kicad_sym").is_file()
    assert (tmp_path / "owned.pretty" / "BQ25622RYKR.step").is_file()
    prov = json.loads(
        (tmp_path / "owned.pretty" / "BQ25622RYKR.provenance.json").read_text())
    assert prov["source_backend"] == "ultralibrarian"


def test_ultralibrarian_adopts_zip_bundle(tmp_path):
    zip_path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("KiCADv6/foo.kicad_sym", "(kicad_symbol_lib)")
        zf.writestr("KiCADv6/footprints.pretty/foo.kicad_mod", "(footprint \"F\")")
    art = UltraLibrarianBackend().fetch(
        FootprintQuery("PART1", extra={"ul_bundle": str(zip_path)}), tmp_path / "o",
    )
    assert art.ok, art.reason
    assert art.kicad_mod_path.is_file()


def test_ultralibrarian_missing_bundle_path(tmp_path):
    art = UltraLibrarianBackend().fetch(
        FootprintQuery("X", extra={"ul_bundle": str(tmp_path / "nope")}), tmp_path / "o",
    )
    assert art.ok is False
    assert "does not exist" in art.reason


def test_ultralibrarian_bundle_without_kicad_mod(tmp_path):
    bundle = tmp_path / "empty_bundle"
    bundle.mkdir()
    (bundle / "readme.txt").write_text("nothing useful")
    art = UltraLibrarianBackend().fetch(
        FootprintQuery("X", extra={"ul_bundle": str(bundle)}), tmp_path / "o",
    )
    assert art.ok is False
    assert "no .kicad_mod" in art.reason


# --- LCSC availability (offline — just checks the dep-present branch) --------


def test_lcsc_available_reports_dep_state():
    ok, why = LCSCBackend().available()
    # easyeda2kicad is installed in this venv, so this should be True; but the
    # test asserts the contract shape either way (no network touched).
    assert isinstance(ok, bool)
    if not ok:
        assert "easyeda2kicad" in why
