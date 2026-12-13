"""SR-791 — an unregistered footprint is a typed, strict-aware failure.

`build_project`/`build_pcb` used to die with a bare ``KeyError('RVC0020A')``
from whichever ``FOOTPRINT_CATALOG[part.footprint]`` subscript ran first
(historically ``_compute_pad_bbox``), *after* the schematic had already been
written, and ``strict_footprints=False`` did not protect that path at all —
that flag only relaxed ``parse_spec``'s schematic-side check.

Now there is exactly one policy point:

* ``strict_footprints=True`` (default) → :class:`UnregisteredFootprintError`
  naming every offending ``(ref, footprint)`` plus how to register a land
  pattern, raised before any geometry pass runs.
* ``strict_footprints=False`` → the offending parts (and their net nodes) are
  dropped from the board, reported in ``result["skipped_parts"]`` and one
  warning each, and the emit completes.

Registered footprints are untouched in both modes.

⚠ HERMETICITY. ``FOOTPRINT_CATALOG`` is a process-global dict that sibling test
modules mutate *without teardown* — ``test_tps25810_genuine._register()`` inserts
the real ``RVC0020A`` land pattern and never removes it, and several others do
the same for ``RWL0009A``/``BQ25622RYKR``. Since that module sorts before this
one, a whole-suite run reaches these tests with a catalog that an isolated run
does not have (exactly how the first cut of this file passed locally and failed
10 ways in CI). So: never name a real vendor footprint when what the test means
is "absent from the catalog". Use :data:`UNREGISTERED_FP`, a synthetic key no
product code or fixture can ever register, and pin its absence explicitly.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring import library_footprint as _library_footprint
from kicad_mcp.authoring.pcb_writer import (
    FOOTPRINT_CATALOG,
    UnregisteredFootprintError,
    build_pcb,
    catalog_entry,
    footprint_parts,
    parse_spec,
    unregistered_footprint_parts,
)

REPO = Path(__file__).resolve().parents[2]

#: A footprint key nothing registers — not a catalog family, not a
#: ``Lib:Footprint`` id (no colon), not a TH catalog alias, and not any real
#: vendor package a fixture might seed into the global catalog.
UNREGISTERED_FP = "TEST_UNREGISTERED_FOOTPRINT_896497"

#: Static catalog families, defined in ``pcb_writer``'s literal — always present.
REGISTERED_FP = "0603"
REGISTERED_IC_FP = "SOIC-8"


@pytest.fixture(autouse=True)
def _pin_catalog_state():
    """Pin exactly the catalog membership every test here assumes.

    Guarantees ``UNREGISTERED_FP`` is absent (and restores whatever was there,
    so a test that deliberately registers it cannot leak — the very failure mode
    this module is defending against), and asserts the two static families the
    control tests rely on really are present.
    """
    saved = FOOTPRINT_CATALOG.pop(UNREGISTERED_FP, None)
    for fam in (REGISTERED_FP, REGISTERED_IC_FP):
        assert fam in FOOTPRINT_CATALOG, f"static catalog family {fam!r} missing"
    try:
        yield
    finally:
        FOOTPRINT_CATALOG.pop(UNREGISTERED_FP, None)
        if saved is not None:
            FOOTPRINT_CATALOG[UNREGISTERED_FP] = saved


def _spec(footprint: str = UNREGISTERED_FP) -> dict:
    """Two parts, one net pair: R1 on a catalog family, U1 on ``footprint``.

    U1 carries an explicit ``symbol`` so the schematic side never depends on
    ``DEFAULT_SYMBOL_FOR_FOOTPRINT`` — another process-global that sibling
    fixtures write into.
    """
    return {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": REGISTERED_FP},
            {"ref": "U1", "value": "U", "footprint": footprint,
             "symbol": "Connector_Generic:Conn_01x02"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"], ["U1", "1"]]},
            {"name": "GND", "nodes": [["R1", "2"], ["U1", "2"]]},
        ],
    }


# --- the typed error itself -------------------------------------------------

def test_error_is_both_keyerror_and_valueerror():
    """Legacy handlers on either side keep working.

    ``parse_spec``'s strict refusal has always been a ``ValueError``; the bare
    catalog subscripts raised ``KeyError`` and ``board_score`` catches that to
    skip an unmeasurable part. The new type must satisfy both, and must not
    inherit ``KeyError``'s repr-quoting of the message.
    """
    err = UnregisteredFootprintError([("U1", UNREGISTERED_FP)])
    assert isinstance(err, KeyError)
    assert isinstance(err, ValueError)
    assert not str(err).startswith("'")
    assert err.parts == [("U1", UNREGISTERED_FP)]
    assert err.footprints == [UNREGISTERED_FP]


def test_catalog_entry_registered_footprint_is_unchanged():
    """The choke point returns the very same entry object for a known key."""
    part = parse_spec({"parts": [{"ref": "R1", "value": "1k",
                                  "footprint": REGISTERED_FP}],
                       "nets": []}).parts[0]
    assert catalog_entry(part) is FOOTPRINT_CATALOG[REGISTERED_FP]


def test_catalog_entry_names_ref_footprint_and_remedy():
    part = type("P", (), {"ref": "U1", "footprint": UNREGISTERED_FP})()
    with pytest.raises(UnregisteredFootprintError) as exc:
        catalog_entry(part)
    msg = str(exc.value)
    assert UNREGISTERED_FP in msg      # which footprint
    assert "U1" in msg                 # which part
    assert "fetch_footprint" in msg    # how to register it
    assert "generate_footprint_qfn" in msg


def test_unregistered_footprint_parts_is_spec_ordered():
    circuit = parse_spec(_spec(), strict=False)
    assert unregistered_footprint_parts(circuit.parts) == [("U1", UNREGISTERED_FP)]


def test_the_gate_keys_off_catalog_membership_only(tmp_path):
    """Registering the same key flips every verdict — no name lists anywhere.

    This is the hermeticity guard in test form: the product decides purely on
    ``key in FOOTPRINT_CATALOG``, so a fixture that seeds a key changes the
    outcome. That is correct product behavior and precisely why the rest of this
    module must not lean on ambient catalog state.
    """
    spec = _spec()
    circuit = parse_spec(spec, strict=False)
    assert unregistered_footprint_parts(circuit.parts) == [("U1", UNREGISTERED_FP)]

    FOOTPRINT_CATALOG[UNREGISTERED_FP] = dict(FOOTPRINT_CATALOG[REGISTERED_IC_FP])
    assert unregistered_footprint_parts(circuit.parts) == []
    # ...and a strict build now sails straight through.
    result = build_pcb(dict(spec), tmp_path / "ok.kicad_pcb")
    assert result["ok"] and result["part_count"] == 2
    assert "skipped_parts" not in result


# --- strict mode ------------------------------------------------------------

def test_parse_spec_strict_raises_typed_error_naming_the_ref():
    with pytest.raises(UnregisteredFootprintError) as exc:
        parse_spec(_spec())
    msg = str(exc.value)
    assert UNREGISTERED_FP in msg
    assert "U1" in msg
    assert "fetch_footprint" in msg
    # Historical message contract kept (test_th_catalog_families asserts these).
    assert "not in catalog" in msg and "Catalog keys" in msg


def test_build_pcb_strict_raises_before_writing_anything(tmp_path):
    out = tmp_path / "board.kicad_pcb"
    with pytest.raises(UnregisteredFootprintError) as exc:
        build_pcb(_spec(), out)
    assert UNREGISTERED_FP in str(exc.value)
    assert not out.exists(), "strict mode must fail before emitting a board"


def test_build_pcb_strict_on_a_prepared_circuit_still_refuses(tmp_path):
    """A CircuitSpec parsed leniently, then handed to a strict build_pcb, hits
    build_pcb's own up-front gate rather than a mid-emit subscript."""
    circuit = parse_spec(_spec(), strict=False)
    out = tmp_path / "board.kicad_pcb"
    with pytest.raises(UnregisteredFootprintError) as exc:
        build_pcb(circuit, out, strict_footprints=True)
    assert exc.value.parts == [("U1", UNREGISTERED_FP)]
    assert "PCB emission" in str(exc.value)
    assert not out.exists()


def test_strict_failure_is_not_a_bare_keyerror(tmp_path):
    """The SR-791 regression guard: whatever else changes, the message must
    carry the footprint name rather than being ``KeyError('<footprint>')``."""
    with pytest.raises(KeyError) as exc:
        build_pcb(_spec(), tmp_path / "board.kicad_pcb")
    assert type(exc.value) is not KeyError
    assert len(str(exc.value)) > len(repr(UNREGISTERED_FP))


# --- non-strict mode --------------------------------------------------------

def test_build_pcb_non_strict_completes_and_reports_the_skip(tmp_path):
    out = tmp_path / "board.kicad_pcb"
    result = build_pcb(_spec(), out, strict_footprints=False)

    assert result["ok"] and out.exists()
    assert result["part_count"] == 1            # R1 only; U1 has no land pattern
    assert result["skipped_parts"] == [
        {"ref": "U1", "footprint": UNREGISTERED_FP,
         "reason": "unregistered_footprint"},
    ]
    warn = "\n".join(result["warnings"])
    assert "U1" in warn and UNREGISTERED_FP in warn and "fetch_footprint" in warn

    # The dropped part leaves no trace in the emitted board — no footprint
    # block, and no dangling net node pointing at it.
    text = out.read_text()
    assert UNREGISTERED_FP not in text
    assert '"U1"' not in text


def test_non_strict_keeps_the_dropped_parts_nets_alive_for_the_rest(tmp_path):
    """Dropping U1 must not drop VIN/GND — R1 still sits on both."""
    out = tmp_path / "board.kicad_pcb"
    result = build_pcb(_spec(), out, strict_footprints=False)
    assert result["net_count"] == 2
    text = out.read_text()
    assert "VIN" in text and "GND" in text


def test_registered_footprints_are_unaffected_by_either_mode(tmp_path):
    """No behavior change for a catalog-complete spec: same bytes both ways,
    and no ``skipped_parts`` / warning keys added to the result."""
    spec = _spec(footprint=REGISTERED_IC_FP)
    strict_out = tmp_path / "strict.kicad_pcb"
    lenient_out = tmp_path / "lenient.kicad_pcb"
    r_strict = build_pcb(dict(spec), strict_out)
    r_lenient = build_pcb(dict(spec), lenient_out, strict_footprints=False)

    assert strict_out.read_bytes() == lenient_out.read_bytes()
    assert r_strict["part_count"] == r_lenient["part_count"] == 2
    assert "skipped_parts" not in r_strict and "skipped_parts" not in r_lenient


# --- build_project (the layer the issue reported against) -------------------

def test_build_project_strict_refuses_before_writing_the_schematic(tmp_path):
    """The pre-SR-791 shape wrote the ``.kicad_sch`` and *then* died in the PCB
    writer, leaving a partial bundle. Strict mode must not get that far."""
    from kicad_mcp.authoring.project_builder import build_project

    out = tmp_path / "proj"
    with pytest.raises(UnregisteredFootprintError) as exc:
        build_project(_spec(), str(out), project_name="p")
    assert UNREGISTERED_FP in str(exc.value) and "U1" in str(exc.value)
    assert not list(out.glob("*.kicad_sch"))
    assert not list(out.glob("*.kicad_pcb"))


def test_build_project_non_strict_completes_the_whole_bundle(tmp_path):
    from kicad_mcp.authoring.project_builder import build_project

    out = tmp_path / "proj"
    result = build_project(_spec(), str(out), project_name="p",
                           strict_footprints=False)

    assert result["ok"]
    emitted = {p.suffix for p in out.glob("p.*")}
    assert {".kicad_pro", ".kicad_sch", ".kicad_pcb"} <= emitted
    # Structured + prose, both hoisted to the one result the caller reads.
    assert result["skipped_parts"] == [
        {"ref": "U1", "footprint": UNREGISTERED_FP,
         "reason": "unregistered_footprint"},
    ]
    assert any(UNREGISTERED_FP in w for w in result["warnings"])
    # The schematic keeps the part; only the board drops it.
    assert "U1" in (out / "p.kicad_sch").read_text()
    assert "U1" not in (out / "p.kicad_pcb").read_text()


# --- the integration testbed ------------------------------------------------

def test_solar_charger_pcb_emit_completes_instead_of_keyerror(tmp_path):
    """The issue's repro, minus the (slow) schematic emit.

    ``extract_multi_sheet_spec`` + ``build_pcb`` on the real 115-part testbed
    runs in well under a second; it used to raise ``KeyError('RVC0020A')`` from
    ``_compute_pad_bbox``.

    ⚠ Which of solar_charger's external-library footprints are registered is
    process- and machine-dependent (sibling modules seed some; a box may ship
    more libraries). So this asserts only the machine-independent property —
    the emit completes, and the parts it skipped are *exactly* the parts whose
    footprints this process's catalog genuinely lacks — never a specific
    package name.
    """
    from kicad_mcp.authoring.sch_extractor import extract_multi_sheet_spec

    sch = REPO / "solar_charger" / "solar_charger.kicad_sch"
    if not sch.exists():
        pytest.skip("solar_charger.kicad_sch not available")

    spec = extract_multi_sheet_spec(str(sch))
    # Parse first: parse_spec REGISTERS resolvable library ids as a side effect,
    # so the expected set has to be read after that has happened, exactly as
    # build_pcb's own gate sees it.
    circuit = parse_spec(spec, strict=False)
    board_parts = footprint_parts(circuit.parts)   # multi-unit collapse, as build_pcb does
    expected = unregistered_footprint_parts(board_parts)
    if not expected:
        pytest.skip(
            "every solar_charger footprint is registered in this process — "
            "nothing for SR-791's skip path to do here")

    out = tmp_path / "solar_charger.kicad_pcb"
    result = build_pcb(spec, out, strict_footprints=False)

    assert result["ok"] and out.exists()
    skipped = [(s["ref"], s["footprint"]) for s in result.get("skipped_parts", [])]
    assert sorted(skipped) == sorted(expected)
    # Every skipped footprint really is absent from the catalog right now.
    for _ref, fp in skipped:
        assert fp not in FOOTPRINT_CATALOG
    assert result["part_count"] == len(board_parts) - len(skipped)

    # A PRE-PARSED circuit reaches build_pcb's own gate, which lists every
    # offender — deterministic regardless of which footprints this process has.
    expected_fps = {fp for _r, fp in expected}
    with pytest.raises(UnregisteredFootprintError) as exc:
        build_pcb(circuit, tmp_path / "strict_parsed.kicad_pcb",
                  strict_footprints=True)
    assert exc.value.footprints == sorted(expected_fps)
    assert sorted(exc.value.parts) == sorted(expected)

    # A DICT spec refuses earlier, inside parse_spec — and WHICH typed error it
    # gets depends on the shape of whichever part is first-unregistered, which
    # is not machine-independent: a ``Lib:Footprint``-shaped id fails SR-320's
    # resolver (FootprintResolutionError, naming the id + the paths tried),
    # anything else falls through to SR-791's UnregisteredFootprintError. Both are
    # actionable and name the footprint; the property SR-791 actually fixed is
    # that neither is a bare KeyError from a catalog subscript mid-emit.
    with pytest.raises((UnregisteredFootprintError,
                        _library_footprint.FootprintResolutionError)) as exc:
        build_pcb(spec, tmp_path / "strict_dict.kicad_pcb", strict_footprints=True)
    assert type(exc.value) is not KeyError
    assert any(fp in str(exc.value) for fp in expected_fps)
