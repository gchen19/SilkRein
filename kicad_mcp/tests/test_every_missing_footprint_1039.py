"""#1039 — a strict parse names every part whose footprint is empty or cannot be found.

It stopped at the first one, so a spec with nine missing footprints took nine tries. The
error types are as before: ``FootprintResolutionError`` when each miss is a library id,
else ``UnregisteredFootprintError``.
"""
from __future__ import annotations

import pytest
from silkrein.core import workspace
from silkrein.core.lib_id_policy import LibIdRefused
from silkrein.parts.authoring.library_footprint import FootprintResolutionError
from silkrein.parts.authoring.pcb.footprint_registry import UnregisteredFootprintError
from silkrein.parts.authoring.pcb.spec_parse import parse_spec


def _spec(*footprints, **more) -> dict:
    return {"parts": [{"ref": f"R{i}", "value": "1k", "footprint": f, **more}
                      for i, f in enumerate(footprints, 1)], "nets": []}


def _refused(kind, spec) -> tuple[Exception, str]:
    with pytest.raises(kind) as exc:
        parse_spec(spec)
    assert type(exc.value) is kind
    return exc.value, str(exc.value)


def test_empty_fields_and_unknown_ids_are_all_named_in_one_error():
    err, msg = _refused(UnregisteredFootprintError,
                        _spec("", "", "0603", "NoLib:A", "NoLib:B", "NO_SUCH_KEY"))
    assert err.parts == [("R1", ""), ("R2", ""), ("R4", "NoLib:A"), ("R5", "NoLib:B"),
                         ("R6", "NO_SUCH_KEY")]
    # R3's footprint is known, so it is not named as a part. The message also lists the
    # catalog's keys, and one of those can hold the letters (``Module:Arduino_UNO_R3``,
    # once another test in the process has resolved it), so the part's own form is read.
    assert "(R3)" not in msg
    empty, named, ids = (next(ln for ln in msg.splitlines() if word in ln)
                         for word in ("Empty", "Unknown name", "'NoLib:A'"))
    assert "parts[0] (R1)" in empty
    assert "parts[1] (R2)" in empty
    assert "R4" not in empty
    assert "parts[5] (R6) footprint 'NO_SUCH_KEY'" in named
    assert "parts[3] (R4)" in ids
    assert "parts[4] (R5)" in msg
    assert msg.count("Tried:") == 2                          # each id keeps its reason


def test_ids_that_are_not_found_are_named_with_their_parts():
    err, msg = _refused(FootprintResolutionError, _spec("NoLib:A", "NoLib:B", "NoLib:A"))
    assert err.parts == [("R1", "NoLib:A"), ("R2", "NoLib:B"), ("R3", "NoLib:A")]
    assert err.fp_id == "NoLib:A"
    assert "'NoLib:A' for parts[0] (R1), parts[2] (R3). Tried:" in msg
    assert "'NoLib:B' for parts[1] (R2). Tried:" in msg


@pytest.mark.parametrize(("kind", "footprints"), [
    (UnregisteredFootprintError, ("", "", "NoLib:A", "NoLib:B", "NO_SUCH_KEY")),
    (FootprintResolutionError, ("NoLib:A", "NoLib:B"))])
def test_the_refusal_says_how_to_get_the_schematic_without_them(kind, footprints):
    """#909: the schematic does not need the footprint. Said before the long list of names a
    footprint can have, so a shortened message still has it."""
    err, msg = _refused(kind, _spec(*footprints))
    assert [ref for ref, _f in err.parts] == [f"R{i}" for i in range(1, len(footprints) + 1)]
    assert all(f"(R{i})" in msg for i in range(1, len(footprints) + 1))
    way_out = next(ln for ln in msg.splitlines() if "strict_footprints=False" in ln)
    assert "schematic" in way_out and "board" in way_out and "skipped_parts" in way_out
    assert "Catalog keys" not in msg.partition(way_out)[0]


def test_the_build_refuses_with_it_and_taking_it_draws_the_sheet(tmp_path):
    """Both kinds in one spec, at the door a caller uses."""
    from kicad_mcp.authoring.project_builder import build_project
    spec = _spec("", "NoLib:A", "0603", "", symbol="Device:R")
    spec["nets"] = [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"], ["R3", "1"]]},
                    {"name": "B", "nodes": [["R1", "2"], ["R2", "2"], ["R3", "2"]]},
                    {"name": "C", "nodes": [["R4", "1"], ["R4", "2"]]}]
    with pytest.raises(UnregisteredFootprintError, match="strict_footprints=False") as exc:
        build_project(spec, tmp_path / "no", project_name="p")
    assert [ref for ref, _f in exc.value.parts] == ["R1", "R2", "R4"]
    assert not (tmp_path / "no" / "p.kicad_sch").exists()
    res = build_project(spec, tmp_path / "yes", project_name="p", strict_footprints=False)
    assert [d["ref"] for d in res["skipped_parts"]] == ["R1", "R2", "R4"]
    sheet = (tmp_path / "yes" / "p.kicad_sch").read_text()
    assert all(f'"R{i}"' in sheet for i in (1, 2, 3, 4))


def test_a_file_without_pads_keeps_its_own_reason(tmp_path, monkeypatch):
    lib = tmp_path / "Lib1039.pretty"
    lib.mkdir()
    (lib / "Bare.kicad_mod").write_text(
        '(footprint "Bare" (version 20241229) (generator "t") (layer "F.Cu"))')
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path))
    _err, msg = _refused(FootprintResolutionError, _spec("NoLib:A", "Lib1039:Bare"))
    assert "no numbered pads" in msg
    assert "NoLib.pretty" in msg


def test_a_missing_through_hole_family_size_says_which_name_the_spec_used():
    err, msg = _refused(FootprintResolutionError, _spec("DIP-9999"))
    assert err.parts == [("R1", "DIP-9999")]
    assert "parts[0] (R1) footprint 'DIP-9999'" in msg


def test_the_units_of_one_part_are_named_once():
    spec = _spec("", "")
    for unit, part in enumerate(spec["parts"], 1):
        part.update(ref="U1", unit=unit)
    assert _refused(UnregisteredFootprintError, spec)[0].parts == [("U1", "")]


def test_a_refused_library_path_stops_at_once(tmp_path, monkeypatch):
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path))
    _err, msg = _refused(LibIdRefused, _spec("", "Lib:a/b", "NoLib:A"))
    assert "R2" in msg
    assert "R3" not in msg


def test_a_lenient_parse_still_takes_them_all():
    footprints = ["", "NoLib:A", "NO_SUCH_KEY"]
    assert [p.footprint for p in parse_spec(_spec(*footprints), strict=False).parts] == footprints
