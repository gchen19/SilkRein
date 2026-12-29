"""Issue SR-97 session 1 — vendor SPICE model resolution + compat probe tests.

Licensing rule: NO real vendor ``.lib`` files live in this repo (most carry
redistribution restrictions). All model fixtures below are hand-written
synthetic subckts covering the three probe classes:

* :data:`CLEAN_OPAMP` — ngspice-clean behavioral op-amp, GBW = 4 MHz
  (gain 1e5, pole 40 Hz), with a port order *deliberately different* from
  KiCad's builtin (OUT first) so the pin-mapping machinery is load-bearing.
* :data:`PSPICE_OPAMP` — the same op-amp plus a PSpice ``VSWITCH`` model
  card, which stock ngspice rejects ("unknown model type") and only parses
  under ``ngbehavior=psa``.
* :data:`BROKEN_OPAMP` / :data:`ENCRYPTED_OPAMP` — must fail loudly: one
  references an undefined model (fails every compat mode with an ngspice
  diagnostic), the other carries a Cadence encryption marker (rejected
  before the probe even runs).

The acceptance test is a real ngspice AC run: the vendor-modeled inverting
amp's -3 dB point must land at its own GBW/noise-gain (≈364 kHz), a decade
away from the generic ``kicad_builtin_opamp``'s (GBW 400 kHz → ≈36 kHz).
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from kicad_mcp import spice_models as sm
from kicad_mcp.simulation import SpiceBackend, simulate


def _ngspice_available() -> bool:
    return SpiceBackend().available()["available"]


requires_ngspice = pytest.mark.skipif(
    not _ngspice_available(),
    reason="ngspice not on PATH",
)


def _kicad_sp_available() -> bool:
    from kicad_mcp.simulation import find_kicad_spice_library
    return find_kicad_spice_library() is not None


requires_kicad_sp = pytest.mark.skipif(
    not _kicad_sp_available(),
    reason="KiCad's bundled Simulation_SPICE.sp not found",
)


# --- synthetic model fixtures -------------------------------------------------

# GBW = gain × pole = 1e5 × 40 Hz = 4 MHz. Cpole = 1/(2π·1e9·40).
CLEAN_OPAMP = """\
* synthetic vendor op-amp — ngspice-clean, GBW 4 MHz
* port order intentionally differs from kicad_builtin_opamp (OUT first)
.subckt SYN_OPA_CLEAN OUT VCC VEE INP INN
Rin INP INN 10meg
Gm 0 int INP INN 100u
Rgain int 0 1e9
Cpole int 0 3.9789e-12
Ebuf pre 0 int 0 1
Rout pre OUT 10
.ends SYN_OPA_CLEAN
"""

# Same core + a PSpice VSWITCH card: stock ngspice has no VSWITCH model type
# (its native switch model is SW), so this only parses under ngbehavior=psa.
PSPICE_OPAMP = """\
* synthetic vendor op-amp — PSpice-flavored (VSWITCH card), GBW 4 MHz
.subckt SYN_OPA_PS OUT VCC VEE INP INN
Rin INP INN 10meg
Gm 0 int INP INN 100u
Rgain int 0 1e9
Cpole int 0 3.9789e-12
Sclamp int 0 int 0 SMOD
.model SMOD VSWITCH(RON=1e9 ROFF=1e15 VON=100 VOFF=99)
Ebuf pre 0 int 0 1
Rout pre OUT 10
.ends SYN_OPA_PS
"""

# References an undefined model — fails deck parse under every compat mode.
BROKEN_OPAMP = """\
* deliberately broken vendor model
.subckt SYN_OPA_BROKEN INP INN OUT
D1 INP OUT NOSUCHMODEL
.ends
"""

ENCRYPTED_OPAMP = """\
* Copyright Vendor Inc. Encrypted model follows.
$CDNENCSTART
kf94jGm2P0aQ9zX7wLc5vB1nY3tR8sD6hU4eK0iO2pA5
mN7bV9cX1zL3kJ5hG7fD9sA1qW3eR5tY7uI9oP1aS3dF
$CDNENCFINISH
"""


def _write_lib(dir_path: Path, name: str, text: str) -> Path:
    p = Path(dir_path) / name
    p.write_text(text)
    return p


# --- subckt parsing -----------------------------------------------------------


def test_list_subckts_ports_and_continuations():
    text = (
        "* lib\n"
        ".SUBCKT OPA123 IN+ IN-\n"
        "+ VCC VEE OUT PARAMS: GAIN=1e5\n"
        "R1 IN+ IN- 1meg\n"
        ".ENDS\n"
    )
    subs = sm.list_subckts(text)
    assert subs == [{"name": "OPA123",
                     "ports": ["IN+", "IN-", "VCC", "VEE", "OUT"]}]


def test_list_subckts_stops_at_param_assignments():
    subs = sm.list_subckts(".subckt X a b c gain=10 pole=20\n.ends\n")
    assert subs[0]["ports"] == ["a", "b", "c"]


def test_list_subckts_excludes_nested():
    text = (
        ".subckt OUTER a b\n"
        ".subckt INNER x y\n"
        "R1 x y 1k\n"
        ".ends INNER\n"
        "X1 a b INNER\n"
        ".ends OUTER\n"
        ".subckt SECOND p q\n"
        ".ends\n"
    )
    names = [s["name"] for s in sm.list_subckts(text)]
    assert names == ["OUTER", "SECOND"]


def test_pick_subckt_error_loud():
    subs = sm.list_subckts(CLEAN_OPAMP + "\n" + PSPICE_OPAMP)
    with pytest.raises(ValueError, match="2 subckts"):
        sm._pick_subckt(subs, None, "twolib")
    with pytest.raises(ValueError, match="SYN_OPA_CLEAN"):
        sm._pick_subckt(subs, "NOPE", "twolib")
    assert sm._pick_subckt(subs, "syn_opa_ps", "x")["name"] == "SYN_OPA_PS"


# --- encryption detection -----------------------------------------------------


def test_detect_encryption_markers_and_binary():
    assert sm.detect_encryption(ENCRYPTED_OPAMP) is not None
    assert "encrypted" in sm.detect_encryption(ENCRYPTED_OPAMP).lower()
    assert sm.detect_encryption(".prot\ngibberish\n.unprot\n") is not None
    binary = "".join(chr(b % 256) for b in range(2, 800))
    assert sm.detect_encryption(binary) is not None
    assert sm.detect_encryption(CLEAN_OPAMP) is None


# --- quirk table --------------------------------------------------------------


def test_identify_vendor_by_url_and_manufacturer():
    ti = sm.identify_vendor(url="https://www.ti.com/lit/zip/sbomb123")
    assert ti and ti["vendor"] == "ti"
    assert ti["compat_modes"][0] == "psa"  # PSpice-first house style
    adi = sm.identify_vendor(manufacturer="Analog Devices Inc.")
    assert adi and adi["vendor"] == "adi"
    assert adi["compat_modes"][0] == ""    # mostly ngspice-clean
    assert sm.identify_vendor(url="https://example.com/x.lib") is None


@pytest.mark.parametrize(("url", "vendor"), [
    ("https://st.com/x.lib", "st"),
    ("HTTPS://WWW.ST.COM/x.lib", "st"),
    ("https://www.digest.com/x.lib", None),            # ends in "st.com"
    ("https://st.com.example.org/x.lib", None),
    ("https://example.org/x.lib?ref=ti.com", None),
    ("https://example.org/ti.com/x.lib", None),
    ("https://[ti.com/x.lib", None),                   # urlsplit raises
    ("/models/ti.com/x.lib", None),
])
def test_identify_vendor_matches_the_host_only(url, vendor):
    """#744: a domain elsewhere in the URL, or inside a longer one, is no match."""
    row = sm.identify_vendor(url=url)
    assert (row and row["vendor"]) == vendor


def test_quirk_table_rows_are_well_formed():
    for row in sm.VENDOR_QUIRKS:
        assert row["vendor"]
        assert row["match_urls"] and row["match_manufacturers"]
        assert set(row["compat_modes"]) <= {"", "psa", "ltpsa", "lta"}
        assert row["notes"]


# --- fetch + cache ------------------------------------------------------------


def test_fetch_from_file_caches_with_provenance(tmp_path):
    lib = _write_lib(tmp_path, "syn.lib", CLEAN_OPAMP)
    cache = tmp_path / "cache"
    res = sm.fetch_vendor_model("SYN-OPA/1", lib_path=lib, cache_dir=cache)
    assert res["ok"] and res["cached"] is False
    assert res["source"] == "file"
    cached = Path(res["path"])
    assert cached.is_file() and cache in cached.parents
    assert "SYN-OPA_1" in str(cached.parent)  # MPN slash sanitized
    prov = json.loads(Path(res["provenance_path"]).read_text())
    assert prov["schema"] == sm.PROVENANCE_SCHEMA
    assert prov["sha256"] == res["sha256"]
    assert prov["origin"] == str(lib)

    # Second call is a cache hit.
    res2 = sm.fetch_vendor_model("SYN-OPA/1", lib_path=lib, cache_dir=cache)
    assert res2["ok"] and res2["cached"] is True
    assert res2["sha256"] == res["sha256"]


def test_fetch_recaches_when_source_file_changes(tmp_path):
    lib = _write_lib(tmp_path, "syn.lib", CLEAN_OPAMP)
    cache = tmp_path / "cache"
    first = sm.fetch_vendor_model("SYN1", lib_path=lib, cache_dir=cache)
    lib.write_text(PSPICE_OPAMP)  # user updated their model file
    second = sm.fetch_vendor_model("SYN1", lib_path=lib, cache_dir=cache)
    assert second["cached"] is False
    assert second["sha256"] != first["sha256"]
    assert "SYN_OPA_PS" in Path(second["path"]).read_text()


def test_fetch_missing_lib_path_raises(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        sm.fetch_vendor_model("X", lib_path=tmp_path / "nope.lib",
                              cache_dir=tmp_path / "cache")


def test_fetch_without_source_fails_honestly(tmp_path):
    res = sm.fetch_vendor_model(
        "GHOST-1", cache_dir=tmp_path / "cache",
        supply_resolver=lambda mpn, manufacturer=None: None,
    )
    assert res["ok"] is False
    assert "lib_path" in res["error"]


def test_fetch_via_supply_leg_and_zip_extraction(tmp_path):
    """Injected supply resolver + fake HTTP: a vendor .zip is unpacked and
    the model member picked over the readme."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("readme.txt", "see license terms\n")
        zf.writestr("models/opa.lib", CLEAN_OPAMP)
    res = sm.fetch_vendor_model(
        "OPA-X", cache_dir=tmp_path / "cache",
        supply_resolver=lambda mpn, manufacturer=None: (
            "https://www.ti.com/lit/zip/spice_opa-x.zip", "discovered in digikey metadata"
        ),
        http_get=lambda url: buf.getvalue(),
    )
    assert res["ok"], res
    assert res["source"] == "supply"
    assert Path(res["path"]).name == "opa.lib"
    assert "SYN_OPA_CLEAN" in Path(res["path"]).read_text()
    assert "digikey" in res["origin"]



def test_supply_leg_uses_the_installed_lookup(monkeypatch):
    """SR-3092: the distributor lookup is installed by the server, not imported
    by this module. With none installed the leg finds nothing; with one, a
    model-looking URL in an offer's metadata is picked up."""
    monkeypatch.setitem(sm._SUPPLY, "lookup", None)
    assert sm._model_url_from_supply("OPA-X") is None

    seen = {}

    def lookup(mpn, manufacturer=None):
        seen["args"] = (mpn, manufacturer)
        return {"offers": [{"source": "digikey",
                            "datasheet_url": "https://x.com/opa-x.pdf",
                            "product_url": "https://ti.com/lit/zip/spice_opa-x.zip"}]}

    sm.use_supply_lookup(lookup)    # monkeypatch restores the original
    url, note = sm._model_url_from_supply("OPA-X", manufacturer="TI")
    assert url == "https://ti.com/lit/zip/spice_opa-x.zip"
    assert "digikey" in note
    assert seen["args"] == ("OPA-X", "TI")


def test_the_spice_tools_install_the_supply_lookup():
    import kicad_mcp.tools.spice  # noqa: F401  (installs it on import)
    from kicad_mcp.footprints.supply import resolve_supply
    assert sm._SUPPLY["lookup"] is resolve_supply

def test_looks_like_model_url():
    assert sm._looks_like_model_url("https://x.com/a/opa340.LIB")
    assert sm._looks_like_model_url("https://ti.com/lit/zip/pspice_opa.zip")
    assert not sm._looks_like_model_url("https://x.com/datasheet.pdf")
    assert not sm._looks_like_model_url("https://x.com/board.zip")
    assert not sm._looks_like_model_url("ftp://x.com/opa.lib")


# --- pin-order mapping (declared, validated, error-loud) -----------------------

PORTS = ["OUT", "VCC", "VEE", "INP", "INN"]


def test_ordered_nodes_dict_reorders_to_port_order():
    nodes = {"inp": "0", "INN": "NINV", "out": "VOUT",
             "VCC": "VCC", "VEE": "VEE"}
    assert sm.ordered_instance_nodes(nodes, PORTS, context="t") == \
        ["VOUT", "VCC", "VEE", "0", "NINV"]


def test_ordered_nodes_dict_unknown_and_missing_ports_error():
    with pytest.raises(ValueError, match=r"unknown ports \['BOGUS'\]"):
        sm.ordered_instance_nodes(
            {"BOGUS": "x", "OUT": "o", "VCC": "a", "VEE": "b",
             "INP": "c", "INN": "d"},
            PORTS, context="t")
    with pytest.raises(ValueError, match=r"unmapped ports \['INN'\]"):
        sm.ordered_instance_nodes(
            {"OUT": "o", "VCC": "a", "VEE": "b", "INP": "c"},
            PORTS, context="t")


def test_ordered_nodes_list_arity_checked():
    assert sm.ordered_instance_nodes(["a", "b", "c", "d", "e"], PORTS,
                                     context="t") == ["a", "b", "c", "d", "e"]
    with pytest.raises(ValueError, match="3 nodes given but subckt has 5"):
        sm.ordered_instance_nodes(["a", "b", "c"], PORTS, context="t")


def test_splice_instance_replaces_and_appends_only_when_asked():
    body = "R1 a b 1k\nXU1 x y OLDMODEL\n"
    out = sm.splice_instance(body, "U1", "XU1 p q NEWMODEL")
    assert "OLDMODEL" not in out
    assert "XU1 p q NEWMODEL" in out
    # This used to append without being asked, which left a candidate with a
    # mistyped ref in parallel with the part it was to replace (#586).
    with pytest.raises(ValueError, match="'U2' matches no part"):
        sm.splice_instance("R1 a b 1k\n", "U2", "XU2 p q M")
    out2 = sm.splice_instance("R1 a b 1k\n", "U2", "XU2 p q M", add=True)
    assert out2.endswith("XU2 p q M\n")


def test_validate_existing_instances():
    body = "* t\nXU1 a b c d e SYN_OPA_CLEAN\nR1 a 0 1k\n"
    assert sm.validate_existing_instances(
        body, "syn_opa_clean", PORTS, mpn="M") == ["XU1"]
    with pytest.raises(ValueError, match="4 nodes"):
        sm.validate_existing_instances(
            "* t\nXU1 a b c d SYN_OPA_CLEAN\n", "SYN_OPA_CLEAN", PORTS, mpn="M")
    with pytest.raises(ValueError, match="nothing in"):
        sm.validate_existing_instances("R1 a 0 1k\n", "SYN_OPA_CLEAN",
                                       PORTS, mpn="M")


def test_entry_validation_error_loud():
    with pytest.raises(ValueError, match="unknown vendor-model entry keys"):
        sm.resolve_vendor_model({"mpn": "X", "subkt": "typo"})
    with pytest.raises(ValueError, match="requires 'mpn'"):
        sm.resolve_vendor_model({"lib_path": "/x.lib"})
    with pytest.raises(ValueError, match="requires 'ref'"):
        sm.resolve_vendor_model({"mpn": "X", "nodes": {"A": "a"}})
    with pytest.raises(ValueError, match="fallback requires its own 'nodes'"):
        sm.resolve_vendor_model({"mpn": "X", "ref": "U1",
                                 "fallback": {"model": "opamp"}})


# --- provenance summary ---------------------------------------------------------


def _vendor_ok(**over):
    base = {"ok": True, "fidelity": "vendor", "mpn": "OPA1", "ref": "U1",
            "subckt": "OPA1", "compat_mode": "psa", "source": "file",
            "sha256": "ab" * 32}
    base.update(over)
    return base


def test_fidelity_summary_vendor_mixed_generic():
    vendor = sm.build_fidelity_summary([], [_vendor_ok()])
    assert vendor["overall"] == "vendor"
    assert vendor["devices"][0]["compat_mode"] == "psa"

    mixed = sm.build_fidelity_summary(["diode"], [_vendor_ok()])
    assert mixed["overall"] == "mixed"
    assert mixed["generic_models"] == ["diode"]

    fell = sm.build_fidelity_summary([], [{
        "ok": True, "fidelity": "generic_fallback", "mpn": "OPA1",
        "ref": "U1", "subckt": "kicad_builtin_opamp",
        "fallback_reason": "probe failed", "probe": {"ok": False},
    }])
    assert fell["overall"] == "generic"
    assert fell["fallbacks"][0]["fell_back_to"] == "kicad_builtin_opamp"
    assert fell["fallbacks"][0]["reason"] == "probe failed"

    assert sm.build_fidelity_summary([], [])["overall"] == "generic"


# --- the compat probe (real ngspice) --------------------------------------------


@requires_ngspice
def test_probe_clean_model_passes_plain(tmp_path):
    lib = _write_lib(tmp_path, "clean.lib", CLEAN_OPAMP)
    probe = sm.probe_model_compat(lib, "SYN_OPA_CLEAN")
    assert probe["ok"], probe
    assert probe["mode"] == ""
    assert probe["modes_tried"][0] == {"mode": "", "ok": True, "errors": []}


@requires_ngspice
def test_probe_pspice_model_needs_psa(tmp_path):
    lib = _write_lib(tmp_path, "ps.lib", PSPICE_OPAMP)
    probe = sm.probe_model_compat(lib, "SYN_OPA_PS")
    assert probe["ok"], probe
    assert probe["mode"] == "psa"
    plain = probe["modes_tried"][0]
    assert plain["mode"] == "" and plain["ok"] is False
    assert plain["errors"], "plain-mode failure must carry the diagnostic"


@requires_ngspice
def test_probe_broken_model_fails_all_modes_with_diagnostic(tmp_path):
    lib = _write_lib(tmp_path, "broken.lib", BROKEN_OPAMP)
    probe = sm.probe_model_compat(lib, "SYN_OPA_BROKEN")
    assert probe["ok"] is False
    assert len(probe["modes_tried"]) == len(sm.DEFAULT_COMPAT_MODES)
    assert all(not t["ok"] for t in probe["modes_tried"])
    joined = " ".join(probe["diagnostic"]).lower()
    assert "nosuchmodel" in joined or "error" in joined


@requires_ngspice
def test_resolve_encrypted_fails_before_probe(tmp_path):
    lib = _write_lib(tmp_path, "enc.lib", ENCRYPTED_OPAMP)
    res = sm.resolve_vendor_model(
        {"mpn": "ENC1", "lib_path": str(lib)},
        cache_dir=tmp_path / "cache",
    )
    assert res["ok"] is False
    assert "encrypted" in res["error"].lower()
    assert res.get("probe") is None  # never reached the probe


@requires_ngspice
def test_resolve_caches_probe_outcome(tmp_path):
    lib = _write_lib(tmp_path, "clean.lib", CLEAN_OPAMP)
    cache = tmp_path / "cache"
    entry = {"mpn": "SYN1", "lib_path": str(lib)}
    first = sm.resolve_vendor_model(entry, cache_dir=cache)
    assert first["ok"] and first["probe"]["cached"] is False
    second = sm.resolve_vendor_model(entry, cache_dir=cache)
    assert second["ok"] and second["probe"]["cached"] is True
    assert second["compat_mode"] == first["compat_mode"] == ""
    # The sidecar carries the probe record keyed by sha + ngspice version.
    prov = json.loads((cache / "SYN1" / "provenance.json").read_text())
    assert prov["probes"], "probe outcome must be persisted"
    (key,) = prov["probes"].keys()
    assert "SYN_OPA_CLEAN" in key and "ngspice-" in key


# --- simulate() integration -----------------------------------------------------


def _inverting_amp_cir(tmp_path, name="inv.cir", x_line: str = "") -> Path:
    """Inverting amp, gain -Rf/Rin = -10 (noise gain 11). The op-amp X line
    is either injected by the vendor-model machinery or passed explicitly."""
    cir = tmp_path / name
    cir.write_text(
        ".title inverting amp\n"
        "Vin VIN 0 DC 0 AC 1\n"
        "Vcc VCC 0 DC 15\n"
        "Vee VEE 0 DC -15\n"
        "Rin VIN NINV 10k\n"
        "Rf VOUT NINV 100k\n"
        + (x_line + "\n" if x_line else "")
        + ".end\n"
    )
    return cir


def _f3db(freqs: list, mags: list) -> float:
    """First frequency where the response drops 3.01 dB below its LF value."""
    target = mags[0] - 3.0103
    for f, m in zip(freqs, mags):
        if m <= target:
            return f
    raise AssertionError("no -3 dB crossover in sweep")


AC = {"kind": "ac", "start_hz": 10, "stop_hz": 1e7, "points_per_decade": 20}

VENDOR_NODES = {"INP": "0", "INN": "NINV", "OUT": "VOUT",
                "VCC": "VCC", "VEE": "VEE"}


@requires_ngspice
@requires_kicad_sp
def test_acceptance_vendor_gbw_differs_from_generic(tmp_path):
    """THE acceptance test: the realized AC response reflects the vendor
    subckt. Vendor GBW 4 MHz → f₋₃dB ≈ 4e6/11 ≈ 364 kHz; the generic
    kicad_builtin_opamp (GBW 400 kHz) → ≈36 kHz. Same circuit, a decade
    apart — and the vendor X line is emitted from the validated port map
    (vendor port order is OUT-first, unlike the builtin)."""
    lib = _write_lib(tmp_path, "syn.lib", CLEAN_OPAMP)

    vendor = simulate(
        _inverting_amp_cir(tmp_path, "vendor.cir"),
        AC,
        models=[{"mpn": "SYN-OPA", "lib_path": str(lib),
                 "subckt": "SYN_OPA_CLEAN", "ref": "U1", "add": True,
                 "nodes": VENDOR_NODES, "fidelity": "vendor"}],
        probes=["VOUT"],
        out_dir=tmp_path / "vendor_run",
    )
    assert vendor["ok"], vendor
    assert vendor["model_fidelity"]["overall"] == "vendor"
    dev = vendor["model_fidelity"]["devices"][0]
    assert dev["mpn"] == "SYN-OPA" and dev["fidelity"] == "vendor"

    generic = simulate(
        _inverting_amp_cir(tmp_path, "generic.cir",
                           x_line="XU1 0 NINV VCC VEE VOUT kicad_builtin_opamp"),
        AC,
        models=["opamp"],
        probes=["VOUT"],
        out_dir=tmp_path / "generic_run",
    )
    assert generic["ok"], generic
    assert generic["model_fidelity"]["overall"] == "generic"

    for res in (vendor, generic):
        mag0 = res["data"]["VOUT"]["magnitude_db"][0]
        assert abs(mag0 - 20.0) < 0.5, f"flat-band gain should be 20 dB, got {mag0}"

    f_vendor = _f3db(vendor["freq_hz"], vendor["data"]["VOUT"]["magnitude_db"])
    f_generic = _f3db(generic["freq_hz"], generic["data"]["VOUT"]["magnitude_db"])
    # Vendor: GBW/noise-gain = 4 MHz / 11 ≈ 364 kHz.
    assert abs(f_vendor - 4e6 / 11) / (4e6 / 11) < 0.25, f_vendor
    # Generic: 400 kHz / 11 ≈ 36 kHz.
    assert abs(f_generic - 4e5 / 11) / (4e5 / 11) < 0.25, f_generic
    assert f_vendor / f_generic > 5, (
        f"vendor GBW must move the -3 dB point: {f_vendor} vs {f_generic}"
    )


@requires_ngspice
def test_simulate_pspice_model_end_to_end(tmp_path):
    """A PSpice-flavored vendor model runs under the probed compat mode and
    the result records it."""
    lib = _write_lib(tmp_path, "ps.lib", PSPICE_OPAMP)
    res = simulate(
        _inverting_amp_cir(tmp_path),
        AC,
        models=[{"mpn": "SYN-PS", "lib_path": str(lib), "ref": "U1", "add": True,
                 "nodes": VENDOR_NODES}],
        probes=["VOUT"],
        out_dir=tmp_path / "run",
    )
    assert res["ok"], res
    assert res["artifacts"]["compat_mode"] == "psa"
    assert res["model_fidelity"]["overall"] == "user_supplied"      # a local file (#1005)
    assert res["model_fidelity"]["devices"][0]["compat_mode"] == "psa"
    mag0 = res["data"]["VOUT"]["magnitude_db"][0]
    assert abs(mag0 - 20.0) < 0.5


@requires_ngspice
def test_simulate_broken_model_fails_honestly(tmp_path):
    """No fallback declared → ok=False with the ngspice diagnostic; the
    simulation itself never ran on the broken model."""
    lib = _write_lib(tmp_path, "broken.lib", BROKEN_OPAMP)
    res = simulate(
        _inverting_amp_cir(tmp_path),
        {"kind": "op"},
        models=[{"mpn": "BAD-1", "lib_path": str(lib), "ref": "U1", "add": True,
                 "nodes": {"INP": "0", "INN": "NINV", "OUT": "VOUT"}}],
        out_dir=tmp_path / "run",
    )
    assert res["ok"] is False
    joined = " ".join(res["errors"]).lower()
    assert "compat probe" in joined
    assert "bad-1" in joined
    assert res["model_fidelity"]["overall"] == "generic"  # nothing vendor ran
    assert res["vendor_models"][0]["probe"]["ok"] is False


@requires_ngspice
@requires_kicad_sp
def test_simulate_fallback_to_generic_is_recorded(tmp_path):
    """A broken vendor model with a declared fallback runs the generic model
    — and the result says so, with the probe diagnostic attached."""
    lib = _write_lib(tmp_path, "broken.lib", BROKEN_OPAMP)
    res = simulate(
        _inverting_amp_cir(tmp_path),
        AC,
        models=[{
            "mpn": "BAD-2", "lib_path": str(lib), "ref": "U1", "add": True,
            "nodes": {"INP": "0", "INN": "NINV", "OUT": "VOUT"},
            "fallback": {
                "model": "opamp",
                "nodes": {"in+": "0", "in-": "NINV", "vcc": "VCC",
                          "vee": "VEE", "out": "VOUT"},
            },
        }],
        probes=["VOUT"],
        out_dir=tmp_path / "run",
    )
    assert res["ok"], res
    fid = res["model_fidelity"]
    assert fid["overall"] == "generic"
    fb = fid["fallbacks"][0]
    assert fb["mpn"] == "BAD-2"
    assert fb["fell_back_to"] == "kicad_builtin_opamp"
    assert "probe" in fb and fb["probe"]["ok"] is False
    # The realized response is the GENERIC GBW (400 kHz / 11 ≈ 36 kHz) —
    # proof the fallback was actually rewired, not just labeled.
    f_c = _f3db(res["freq_hz"], res["data"]["VOUT"]["magnitude_db"])
    assert abs(f_c - 4e5 / 11) / (4e5 / 11) < 0.25, f_c


@requires_ngspice
def test_simulate_preinstantiated_netlist_validated(tmp_path):
    """Entry without ref/nodes: the netlist's own X line is validated
    against the vendor port list — matching arity runs, mismatch is loud."""
    lib = _write_lib(tmp_path, "syn.lib", CLEAN_OPAMP)
    ok = simulate(
        _inverting_amp_cir(tmp_path, "pre.cir",
                           x_line="XU1 VOUT VCC VEE 0 NINV SYN_OPA_CLEAN"),
        {"kind": "op"},
        models=[{"mpn": "SYN-PRE", "lib_path": str(lib)}],
        out_dir=tmp_path / "run_ok",
    )
    assert ok["ok"], ok
    assert ok["model_fidelity"]["overall"] == "user_supplied"       # a local file (#1005)

    with pytest.raises(ValueError, match="3 nodes"):
        simulate(
            _inverting_amp_cir(tmp_path, "bad.cir",
                               x_line="XU1 VOUT 0 NINV SYN_OPA_CLEAN"),
            {"kind": "op"},
            models=[{"mpn": "SYN-PRE", "lib_path": str(lib)}],
            out_dir=tmp_path / "run_bad",
        )

    with pytest.raises(ValueError, match="nothing in"):
        simulate(
            _inverting_amp_cir(tmp_path, "none.cir"),
            {"kind": "op"},
            models=[{"mpn": "SYN-PRE", "lib_path": str(lib)}],
            out_dir=tmp_path / "run_none",
        )


@requires_ngspice
def test_simulate_bad_port_mapping_is_loud(tmp_path):
    lib = _write_lib(tmp_path, "syn.lib", CLEAN_OPAMP)
    with pytest.raises(ValueError, match="unknown ports"):
        simulate(
            _inverting_amp_cir(tmp_path),
            {"kind": "op"},
            models=[{"mpn": "SYN-OPA", "lib_path": str(lib), "ref": "U1", "add": True,
                     "nodes": {"IN+": "0", "INN": "NINV", "OUT": "VOUT",
                               "VCC": "VCC", "VEE": "VEE"}}],
            out_dir=tmp_path / "run",
        )


@requires_ngspice
def test_simulate_mixed_fidelity(tmp_path):
    """A vendor op-amp + generic diode in one run → overall 'mixed'."""
    lib = _write_lib(tmp_path, "syn.lib", CLEAN_OPAMP)
    cir = tmp_path / "mixed.cir"
    cir.write_text(
        ".title mixed\n"
        "Vin VIN 0 DC 1\n"
        "R1 VIN A 1k\n"
        "D1 A 0 Dgen\n"
        "Rin VIN NINV 10k\n"
        "Rf VOUT NINV 100k\n"
        ".end\n"
    )
    res = simulate(
        cir, {"kind": "op"},
        models=["diode",
                {"mpn": "SYN-OPA", "lib_path": str(lib), "ref": "U1", "add": True,
                 "nodes": {"INP": "0", "INN": "NINV", "OUT": "VOUT",
                           "VCC": "0", "VEE": "0"}}],
        out_dir=tmp_path / "run",
    )
    assert res["ok"], res
    assert res["model_fidelity"]["overall"] == "mixed"
    assert res["model_fidelity"]["generic_models"] == ["diode"]
