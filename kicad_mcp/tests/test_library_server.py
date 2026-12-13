"""Tests for kicad_mcp.library_server — catalog, HTTP server, installer.

Coverage:
  - Catalog: schema, atomicity, upsert/remove, schema-version handling
  - HTTP server: probe / categories / parts-in-category / part-detail
  - Auth: token enforcement when configured, open when not
  - Installer: .kicad_httplib JSON shape, lib-table row strings
  - End-to-end: generate_part with library_dir registers in catalog, then
    HTTP server returns the part with the right symbolIdStr / footprint refs
  - Symbol library merge: append + dedup-by-name + parse old + KiCad parse
"""
from __future__ import annotations

import json
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from kicad_mcp.library_server import (
    CATALOG_FILENAME, Catalog, CatalogEntry, PartsHttpServer,
    build_install_plan, emit_install_help, register_part, write_httplib_config,
)
from kicad_mcp.symbols import (
    PinSpec, Symbol, default_properties, lay_out,
    merge_into_library, merge_library_files,
)


def _kicad_cli_available() -> bool:
    return shutil.which("kicad-cli") is not None


need_kicad_cli = pytest.mark.skipif(
    not _kicad_cli_available(), reason="kicad-cli not installed",
)


# --- catalog ---------------------------------------------------------------


def test_catalog_load_returns_empty_when_missing(tmp_path: Path):
    cat = Catalog.load(tmp_path)
    assert cat.parts == {}
    assert cat.default_library_name == "kicad_mcp_generated"


def test_catalog_upsert_and_save_round_trip(tmp_path: Path):
    cat = Catalog()
    cat.upsert(CatalogEntry(
        id="LM358", name="LM358", symbol_name="LM358",
        footprint_name="LM358_SOIC-8", mpn="LM358",
    ))
    cat.save(tmp_path)
    assert (tmp_path / CATALOG_FILENAME).is_file()

    reloaded = Catalog.load(tmp_path)
    assert "LM358" in reloaded.parts
    assert reloaded.parts["LM358"].mpn == "LM358"
    # added_iso gets populated automatically.
    assert reloaded.parts["LM358"].added_iso is not None


def test_register_part_is_atomic_and_idempotent(tmp_path: Path):
    """Two upserts of the same id leave one entry (the second).
    Atomicity: the catalog file is never partial — verified by reloading
    after a normal save."""
    register_part(tmp_path, CatalogEntry(
        id="X", name="X", description="first",
    ))
    register_part(tmp_path, CatalogEntry(
        id="X", name="X", description="second",
    ))
    cat = Catalog.load(tmp_path)
    assert len(cat.parts) == 1
    assert cat.parts["X"].description == "second"


def test_catalog_remove(tmp_path: Path):
    cat = Catalog()
    cat.upsert(CatalogEntry(id="A", name="A"))
    cat.upsert(CatalogEntry(id="B", name="B"))
    assert cat.remove("A") is True
    assert cat.remove("A") is False
    assert "B" in cat.parts
    assert "A" not in cat.parts


def test_catalog_entry_id_strings():
    e = CatalogEntry(
        id="X", name="X",
        symbol_lib="mylib", symbol_name="MyChip",
        footprint_lib="mylib", footprint_name="MyChip_SOIC8",
    )
    assert e.symbol_id_str() == "mylib:MyChip"
    assert e.footprint_id_str() == "mylib:MyChip_SOIC8"


# --- HTTP server -----------------------------------------------------------


def _fixture_catalog(library_dir: Path) -> None:
    register_part(library_dir, CatalogEntry(
        id="LM358_SOIC-8", name="LM358_SOIC-8",
        symbol_name="LM358_SOIC-8", footprint_name="LM358_SOIC-8",
        mpn="LM358", manufacturer="Texas Instruments",
        description="Dual op-amp",
    ))
    register_part(library_dir, CatalogEntry(
        id="ATMEGA328P-PU", name="MICROCHIP ATMEGA328P-PU",
        symbol_name="ATMEGA328P-PU", footprint_name="C33901",
        mpn="ATMEGA328P-PU", manufacturer="Microchip",
        description="8-bit AVR MCU",
    ))


def _get_json(url: str, token: str | None = None) -> dict:
    req = urllib.request.Request(url)
    if token:
        req.add_header("Authorization", f"Token {token}")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read())


def test_http_probe_endpoint(tmp_path: Path):
    _fixture_catalog(tmp_path)
    with PartsHttpServer(library_dir=tmp_path, port=0) as srv:
        r = _get_json(f"{srv.url}/v1/")
        assert r["status"] == "ok"
        assert r["api_version"] == "v1"


def test_http_categories_endpoint(tmp_path: Path):
    _fixture_catalog(tmp_path)
    with PartsHttpServer(library_dir=tmp_path, port=0) as srv:
        r = _get_json(f"{srv.url}/v1/categories.json")
        assert isinstance(r, list)
        assert len(r) == 1
        assert r[0]["id"] == "generated"
        # All values are strings per spec.
        assert isinstance(r[0]["name"], str)


def test_http_parts_in_category(tmp_path: Path):
    _fixture_catalog(tmp_path)
    with PartsHttpServer(library_dir=tmp_path, port=0) as srv:
        r = _get_json(f"{srv.url}/v1/parts/category/generated.json")
        assert len(r) == 2
        ids = {p["id"] for p in r}
        assert ids == {"LM358_SOIC-8", "ATMEGA328P-PU"}


def test_http_part_detail_shape(tmp_path: Path):
    """Part detail must match the KiCad HTTP-library JSON spec exactly:
    string values everywhere, ``symbolIdStr`` at top level, fields dict
    with ``footprint.value``, ``value``, ``reference``, etc."""
    _fixture_catalog(tmp_path)
    with PartsHttpServer(library_dir=tmp_path, port=0) as srv:
        r = _get_json(f"{srv.url}/v1/parts/LM358_SOIC-8.json")
        assert r["id"] == "LM358_SOIC-8"
        assert r["symbolIdStr"] == "kicad_mcp_generated:LM358_SOIC-8"
        # exclude_from_* are strings per spec, not booleans.
        for key in ("exclude_from_bom", "exclude_from_board", "exclude_from_sim"):
            assert isinstance(r[key], str)
            assert r[key] in ("true", "false")
        # Fields must exist + be string-valued.
        fields = r["fields"]
        assert fields["footprint"]["value"] == "kicad_mcp_generated:LM358_SOIC-8"
        assert fields["reference"]["value"] == "U"
        assert fields["value"]["value"] == "LM358"
        # MPN + Manufacturer + Description survive into the fields dict.
        assert fields["MPN"]["value"] == "LM358"
        assert fields["Manufacturer"]["value"] == "Texas Instruments"
        # visible flags are strings, not booleans.
        assert fields["footprint"]["visible"] == "false"


def test_http_unknown_part_returns_404(tmp_path: Path):
    _fixture_catalog(tmp_path)
    with PartsHttpServer(library_dir=tmp_path, port=0) as srv:
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            _get_json(f"{srv.url}/v1/parts/MYSTERY.json")
        assert exc_info.value.code == 404


def test_http_unknown_endpoint_returns_404(tmp_path: Path):
    _fixture_catalog(tmp_path)
    with PartsHttpServer(library_dir=tmp_path, port=0) as srv:
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            _get_json(f"{srv.url}/some/random/path")
        assert exc_info.value.code == 404


def test_http_auth_required_when_token_set(tmp_path: Path):
    _fixture_catalog(tmp_path)
    with PartsHttpServer(library_dir=tmp_path, port=0, token="secret") as srv:
        # No token → 401
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            _get_json(f"{srv.url}/v1/categories.json")
        assert exc_info.value.code == 401
        # Wrong token → 401
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            _get_json(f"{srv.url}/v1/categories.json", token="wrong")
        assert exc_info.value.code == 401
        # Correct token → 200
        r = _get_json(f"{srv.url}/v1/categories.json", token="secret")
        assert isinstance(r, list)


def test_http_no_auth_when_token_unset(tmp_path: Path):
    """When the server is started without a token, requests without an
    Authorization header succeed. Matches the spec — token is optional."""
    _fixture_catalog(tmp_path)
    with PartsHttpServer(library_dir=tmp_path, port=0, token=None) as srv:
        r = _get_json(f"{srv.url}/v1/categories.json")
        assert isinstance(r, list)


def test_http_picks_up_new_parts_without_restart(tmp_path: Path):
    """The default reload_per_request=True means every HTTP call re-reads
    catalog.json — so a generate_part call added in another process is
    visible to KiCad on the next chooser refresh, no server restart."""
    _fixture_catalog(tmp_path)
    with PartsHttpServer(library_dir=tmp_path, port=0) as srv:
        before = _get_json(f"{srv.url}/v1/parts/category/generated.json")
        assert len(before) == 2

        register_part(tmp_path, CatalogEntry(
            id="ADDED_AFTER_START", name="Late Bloomer",
        ))

        after = _get_json(f"{srv.url}/v1/parts/category/generated.json")
        assert len(after) == 3
        assert {"ADDED_AFTER_START"} <= {p["id"] for p in after}


# --- installer -------------------------------------------------------------


def test_write_httplib_config_emits_valid_json(tmp_path: Path):
    out = tmp_path / "test.kicad_httplib"
    write_httplib_config(
        out, server_url="http://example.com:9000",
        name="Test Lib", token="xyz",
    )
    data = json.loads(out.read_text())
    assert data["meta"]["version"] == 1.0
    assert data["name"] == "Test Lib"
    assert data["source"]["type"] == "REST_API"
    assert data["source"]["root_url"] == "http://example.com:9000"
    assert data["source"]["token"] == "xyz"
    assert data["source"]["api_version"] == "v1"


def test_write_httplib_config_omits_token_when_none(tmp_path: Path):
    out = tmp_path / "x.kicad_httplib"
    write_httplib_config(out, server_url="http://localhost:8088", token=None)
    data = json.loads(out.read_text())
    assert "token" not in data["source"]


def test_build_install_plan_writes_config_and_returns_rows(tmp_path: Path):
    plan = build_install_plan(
        tmp_path, server_url="http://localhost:8088",
        library_name="my_test_lib",
    )
    assert plan.httplib_path.is_file()
    assert "my_test_lib" in plan.sym_lib_table_row
    assert 'type "KiCad"' in plan.sym_lib_table_row
    assert "my_test_lib" in plan.fp_lib_table_row
    assert 'type "HTTP"' in plan.httplib_lib_table_row
    # URI paths in lib-table rows are absolute (resolved during install).
    assert str(plan.library_dir.resolve() / "my_test_lib.kicad_sym") in plan.sym_lib_table_row


def test_emit_install_help_includes_all_three_rows(tmp_path: Path):
    plan = build_install_plan(tmp_path, server_url="http://localhost:8088")
    help_text = emit_install_help(plan)
    assert "Manage Symbol Libraries" in help_text
    assert "Manage Footprint" in help_text
    assert plan.sym_lib_table_row in help_text
    assert plan.fp_lib_table_row in help_text
    assert plan.httplib_lib_table_row in help_text


# --- symbol library merge --------------------------------------------------


def _mksym(name: str, pin_names: list[str]) -> Symbol:
    pins = [PinSpec(number=str(i + 1), name=n, function="digital_io")
            for i, n in enumerate(pin_names)]
    layout = lay_out(pins)
    return Symbol(
        name=name, layout=layout,
        properties=default_properties(
            name=name, ref_prefix="U",
            body_half_height=layout.body_half_height,
        ),
    )


def test_merge_into_library_appends_new(tmp_path: Path):
    lib = tmp_path / "shared.kicad_sym"
    merge_into_library([_mksym("A", ["IN", "OUT"])], lib)
    merge_into_library([_mksym("B", ["X", "Y"])], lib)
    text = lib.read_text()
    # Two top-level symbols (one tab indent + "(symbol \"").
    outers = sum(1 for line in text.splitlines() if line.startswith('\t(symbol "'))
    assert outers == 2
    assert '\t(symbol "A"' in text
    assert '\t(symbol "B"' in text


def test_merge_into_library_replaces_duplicate(tmp_path: Path):
    """Re-adding a symbol with the same name overwrites the previous entry."""
    lib = tmp_path / "shared.kicad_sym"
    merge_into_library([_mksym("A", ["OLD_PIN"])], lib)
    merge_into_library([_mksym("A", ["NEW_PIN_1", "NEW_PIN_2"])], lib)
    text = lib.read_text()
    outers = sum(1 for line in text.splitlines() if line.startswith('\t(symbol "'))
    assert outers == 1  # only one A
    assert "NEW_PIN_1" in text
    assert "OLD_PIN" not in text


def test_merge_library_files_combines_two_libraries(tmp_path: Path):
    target = tmp_path / "target.kicad_sym"
    source = tmp_path / "source.kicad_sym"
    merge_into_library([_mksym("TARGET_A", ["P1"])], target)
    merge_into_library([_mksym("SOURCE_B", ["P2"]),
                        _mksym("SOURCE_C", ["P3"])], source)
    merge_library_files(target, source)
    text = target.read_text()
    outers = sum(1 for line in text.splitlines() if line.startswith('\t(symbol "'))
    assert outers == 3


@need_kicad_cli
def test_merged_library_parses_via_kicad_cli(tmp_path: Path):
    lib = tmp_path / "shared.kicad_sym"
    merge_into_library(
        [_mksym(name, ["IN", "OUT"]) for name in ["A", "B", "C", "D"]], lib,
    )
    r = subprocess.run(
        ["kicad-cli", "sym", "upgrade", str(lib)],
        capture_output=True, text=True, timeout=30,
    )
    assert r.returncode == 0, f"kicad-cli rejected merged lib:\n{r.stderr}"


# --- end-to-end: generate_part → library → HTTP --------------------------


def test_generate_part_with_library_dir_registers_and_serves(tmp_path: Path):
    """LM358 (checkpoint tier-1 hit) with library_dir set → catalog
    populated → HTTP server returns it with the right symbolIdStr."""
    from kicad_mcp.extraction import generate_part

    lib = tmp_path / "lib"
    res = generate_part(
        "LM358", out_dir=tmp_path / "out",
        library_dir=lib, allow_fetch=False,
    )
    assert res.ok, res.error
    assert res.source == "checkpoint"

    # Shared library + catalog populated.
    assert (lib / "kicad_mcp_generated.kicad_sym").is_file()
    assert (lib / "kicad_mcp_generated.pretty").is_dir()
    catalog = Catalog.load(lib)
    assert len(catalog.parts) == 1
    part_id = next(iter(catalog.parts))
    # HTTP server returns the part.
    with PartsHttpServer(library_dir=lib, port=0) as srv:
        detail = _get_json(f"{srv.url}/v1/parts/{part_id}.json")
        assert detail["symbolIdStr"].startswith("kicad_mcp_generated:")
        assert detail["fields"]["footprint"]["value"].startswith(
            "kicad_mcp_generated:",
        )


def test_generate_part_without_library_dir_does_not_create_catalog(tmp_path: Path):
    """Backward-compat: when library_dir is not passed, generate_part
    behaves exactly as before — no catalog, no shared library."""
    from kicad_mcp.extraction import generate_part

    res = generate_part(
        "LM358", out_dir=tmp_path / "out", allow_fetch=False,
    )
    assert res.ok
    # No catalog or shared library files outside out_dir.
    assert not list(tmp_path.glob("**/catalog.json"))
    assert not list(tmp_path.glob("**/kicad_mcp_generated.kicad_sym"))
