"""SR-705 — ``engine="sch_gd"`` honours the edit-preservation lock contract.

Mirrors the legacy engine's lock tests. The contract (``authoring/lockfile.py``):
a part whose position in the emitted ``.kicad_sch`` no longer matches the lock's
``last_emitted_hash`` was moved by a human and must keep that position on the next
rebuild; a part that matches keeps its LOCKED position so a placer retune does not
drift a settled layout; a brand-new part is placed freely; a removed part is gone.

⚠ These tests gate the CONTRACT (position survives, connectivity survives), not
layout quality. The pipeline still places as if pinned parts were free and re-poses
them afterwards, so a pin far from the placer's own choice can cost legibility —
that is SR-720, and deliberately out of scope here.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.lockfile import lock_path_for
from kicad_mcp.authoring.sch_writer import build_sch

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"


def _spec(name: str = "opamp_inverter") -> dict:
    return json.loads((_FX / name / "spec.json").read_text())


def _positions(sch: Path) -> dict[str, tuple[tuple[float, float], float]]:
    """``{ref: ((x, y), rot)}`` straight out of the emitted file."""
    out: dict[str, tuple[tuple[float, float], float]] = {}
    for blk in re.findall(r"\n\t\(symbol\n(.*?)\n\t\)", sch.read_text(), re.DOTALL):
        ref = re.search(r'\(property "Reference" "([^"]+)"', blk)
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+) ([-\d.]+)\)", blk)
        if ref and at and not ref.group(1).startswith("#"):
            out[ref.group(1)] = ((float(at.group(1)), float(at.group(2))),
                                 float(at.group(3)))
    return out


def _move_part_in_file(sch: Path, ref: str, dx: float, dy: float) -> tuple[float, float]:
    """Hand-edit: translate ``ref``'s symbol block. Returns the new (x, y)."""
    text = sch.read_text()
    blocks = list(re.finditer(r"\n\t\(symbol\n(.*?)\n\t\)", text, re.DOTALL))
    for m in blocks:
        if f'(property "Reference" "{ref}"' not in m.group(1):
            continue
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+) ([-\d.]+)\)", m.group(1))
        nx, ny = float(at.group(1)) + dx, float(at.group(2)) + dy
        newblk = m.group(0).replace(
            f"(at {at.group(1)} {at.group(2)} {at.group(3)})",
            f"(at {nx:.4f} {ny:.4f} {at.group(3)})", 1)
        sch.write_text(text[:m.start()] + newblk + text[m.end():])
        return (nx, ny)
    msg = f"{ref} not found in {sch}"
    raise AssertionError(msg)


def test_no_lock_is_byte_identical(tmp_path):
    """A first build (no lock on disk) is unaffected by the SR-705 machinery."""
    spec = _spec()
    a = tmp_path / "a" / "x.kicad_sch"
    b = tmp_path / "b" / "x.kicad_sch"
    a.parent.mkdir(parents=True)
    b.parent.mkdir(parents=True)
    build_sch(spec, a, engine="sch_gd", preserve_edits=False)
    build_sch(spec, b, engine="sch_gd", preserve_edits=True)
    assert a.read_bytes() == b.read_bytes(), (
        "with no lock present, preserve_edits must not change the emit")


def test_hand_move_survives_rebuild(tmp_path):
    """The headline contract: move a part in the file, rebuild, position sticks."""
    spec = _spec()
    out = tmp_path / "x.kicad_sch"
    first = build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    assert first["preserved_refs"] == [], "nothing to preserve on a first build"
    assert lock_path_for(out).is_file()

    ref = min(_positions(out))
    moved_to = _move_part_in_file(out, ref, 12.7, -7.62)

    second = build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    assert ref in second["preserved_refs"], second["preserved_refs"]
    got = _positions(out)[ref][0]
    assert got == pytest.approx(moved_to, abs=1e-3), (
        f"{ref}: hand edit at {moved_to} was overwritten with {got}")


def test_a_hand_move_that_grows_the_sheet_does_not_recentre_it(tmp_path):
    """SR-2352: the lock pins in the placer frame and the file is centred on the
    page afterwards. A hand move that changes the content's extent used to
    re-centre the whole sheet, so the moved part landed one grid step off the
    user's spot (main: Cvn put at (137.16, 83.82), re-emitted at (137.16,
    86.36)) and every untouched part moved with it. The rebuild now holds the
    frame the file was emitted in."""
    spec = _spec()
    out = tmp_path / "x.kicad_sch"
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    before = _positions(out)
    moved_to = _move_part_in_file(out, "Cvn", -12.7, -27.94)
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    after = _positions(out)
    assert after["Cvn"][0] == pytest.approx(moved_to, abs=1e-3)
    for ref in sorted(set(before) - {"Cvn"}):
        assert after[ref][0] == pytest.approx(before[ref][0], abs=1e-3), ref


def _place_rin(side: str) -> dict:
    return {"place": "Rin", "relative_to": "U1", "side": side, "gap_mm": 12.7,
            "override": True}


def test_a_draw_pose_outranks_the_lock(tmp_path):
    """SR-2151: build with ``place Rin right of U1``, rebuild the SAME directory
    with ``left`` under default kwargs. Before the fix the pipeline posed Rin on
    the left and the lock then moved it back to the right: ``draw.drift`` said
    29 mm on Rin and 10 mm on U1, every part sat in ``preserved_refs`` and the
    only hint was a drift figure that read as the engine's fault."""
    spec = _spec()
    out = tmp_path / "x.kicad_sch"
    spec["draw"] = [_place_rin("right")]
    first = build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    assert first["draw"]["entries"][0]["decision"] == "posed"
    u1, rin = _positions(out)["U1"][0], _positions(out)["Rin"][0]
    assert rin[0] > u1[0], "fixture sanity: the first build put Rin right of U1"

    spec["draw"] = [_place_rin("left")]
    second = build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    assert second["draw"]["entries"][0]["decision"] == "posed"
    u1, rin = _positions(out)["U1"][0], _positions(out)["Rin"][0]
    assert rin[0] < u1[0], (
        f"the lock overrode the current spec's pose: Rin at {rin}, U1 at {u1}")
    assert second["draw"]["drift"] == {}, second["draw"]["drift"]
    assert set(second["lock_yielded_to_draw"]) == {"Rin", "U1"}, second["lock_yielded_to_draw"]
    assert not {"Rin", "U1"} & set(second["preserved_refs"]), second["preserved_refs"]


def test_hand_move_of_an_unposed_part_survives_a_draw_rebuild(tmp_path):
    """SR-2151, the other half: the lock still governs parts no ``draw`` entry
    holds, so a hand move of one of them survives a rebuild that carries draw
    entries."""
    spec = _spec()
    out = tmp_path / "x.kicad_sch"
    spec["draw"] = [_place_rin("right")]
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    moved_to = _move_part_in_file(out, "Cvp", 12.7, -7.62)
    rf_before = _positions(out)["Rf"][0]

    second = build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    assert "Cvp" in second["preserved_refs"], second["preserved_refs"]
    assert "Cvp" not in second.get("lock_yielded_to_draw", [])
    assert second["draw"]["entries"][0]["decision"] == "posed"
    # The emit re-centres the sheet on the page, and a hand move that widens the
    # layout's extent shifts EVERY part by half of it — so the contract is read
    # against an untouched locked neighbour, not in page coordinates.
    cvp, rf = _positions(out)["Cvp"][0], _positions(out)["Rf"][0]
    want = (moved_to[0] - rf_before[0], moved_to[1] - rf_before[1])
    got = (cvp[0] - rf[0], cvp[1] - rf[1])
    assert got == pytest.approx(want, abs=1e-3), (
        f"Cvp relative to Rf: hand edit put it at {want}, rebuild has {got}")


def test_default_engine_auto_honours_the_lock(tmp_path):
    """The DEFAULT path (SR-710: ``engine="auto"`` → sch_gd) keeps the contract.

    Every other test here pins ``engine="sch_gd"`` explicitly, so none of them
    would notice if the auto-routing regressed to an engine that drops the
    lock. Assert both halves: auto resolves to sch_gd for this dict spec, and
    the hand edit survives the rebuild with no ``engine=`` passed at all.
    """
    spec = _spec()
    out = tmp_path / "x.kicad_sch"
    first = build_sch(spec, out, preserve_edits=True)
    assert first["engine"] == "sch_gd", (
        "auto must route this dict single-unit spec to sch_gd (SR-710)")

    ref = min(_positions(out))
    moved_to = _move_part_in_file(out, ref, 12.7, -7.62)

    second = build_sch(spec, out, preserve_edits=True)
    assert ref in second["preserved_refs"], second["preserved_refs"]
    assert _positions(out)[ref][0] == pytest.approx(moved_to, abs=1e-3)


def test_preserve_edits_false_replaces_the_edit(tmp_path):
    """``preserve_edits=False`` forces a clean run, same as legacy."""
    spec = _spec()
    out = tmp_path / "x.kicad_sch"
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    ref = min(_positions(out))
    moved_to = _move_part_in_file(out, ref, 12.7, -7.62)

    res = build_sch(spec, out, engine="sch_gd", preserve_edits=False)
    assert res["preserved_refs"] == []
    assert _positions(out)[ref][0] != pytest.approx(moved_to, abs=1e-3)


def test_untouched_rebuilds_do_not_drift(tmp_path):
    """Rebuild with nobody touching the file ⇒ byte-identical placement, forever.

    Regression guard for the TWO-FRAME bug: the lock records placer-frame
    positions while the file is written page-CENTRED. Comparing the two directly
    made every part look hand-moved, pinned it at its centred coordinates and then
    centred again — the whole sheet marched +6.35 mm per rebuild. Three builds
    catches that where two might not (the first build has no lock to misread).
    """
    spec = _spec()
    out = tmp_path / "x.kicad_sch"
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    first = _positions(out)
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    second = _positions(out)
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    third = _positions(out)
    assert first == second == third, "placement drifts across idempotent rebuilds"


def test_new_part_placed_and_removed_part_dropped(tmp_path):
    """Spec churn across a rebuild: added refs get placed, dropped refs vanish."""
    spec = _spec()
    out = tmp_path / "x.kicad_sch"
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)

    victim = min(p["ref"] for p in spec["parts"] if p["ref"].startswith(("R", "C")))
    spec2 = json.loads(json.dumps(spec))
    spec2["parts"] = [p for p in spec2["parts"] if p["ref"] != victim]
    spec2["nets"] = [
        {**n, "nodes": [nd for nd in n["nodes"] if nd[0] != victim]}
        for n in spec2["nets"]
    ]
    spec2["nets"] = [n for n in spec2["nets"] if n["nodes"]]
    spec2["parts"].append({"ref": "R99", "value": "1k", "footprint": "0603"})
    spec2["nets"].append({"name": "NEWNET",
                          "nodes": [["R99", "1"], ["R99", "2"]]})

    build_sch(spec2, out, engine="sch_gd", preserve_edits=True)
    pos = _positions(out)
    assert victim not in pos, f"{victim} left the spec but is still emitted"
    assert "R99" in pos, "new part was not placed"


def test_preserved_part_keeps_its_connectivity(tmp_path):
    """A re-posed part must drag its wires/labels with it.

    This is the property that makes the choke-point approach viable at all: moving
    a part after the pipeline would otherwise strand its geometry at the old pin
    tips and silently break the net.
    """
    import shutil

    from kicad_mcp.authoring.sch_gd.verification import netlist as N

    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not available")

    spec = _spec()
    out = tmp_path / "x.kicad_sch"
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    ref = min(r for r in _positions(out) if r.startswith(("R", "C")))
    _move_part_in_file(out, ref, 10.16, 5.08)
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)

    net_text, _log, _rc = N._run_cli_netlist(out)
    emitted = N.parse_kicad_netlist(net_text)
    ok, diff = N.compare(emitted, N.spec_netlist(spec))
    assert ok, f"preserved part broke the netlist:\n{json.dumps(diff, indent=2)}"


def test_preserved_part_keeps_connectivity_when_its_wires_are_TEMPLATE_named(tmp_path):
    """SR-738 regression — the case the test above cannot reach.

    ``test_preserved_part_keeps_its_connectivity`` moves an R/C on
    ``opamp_inverter``, whose wires carry SPEC net names, so the re-pose guard's
    ``net_name in own_nets`` test happens to return True and the drag happens. That
    made the guard look correct while it was silently wrong for every part whose
    wires a Layer-2 template routed: those carry the TEMPLATE's name
    (``crystal_load_caps`` emits ``XTAL:U1`` for nets the spec calls ``XTAL1`` /
    ``XTAL2``), the name test returns False, the wires are left behind and the
    re-posed part **detaches from its own nets**.

    Measured on `main` before the fix: 4 spec nets emitting as 6, with ``U1.5`` and
    ``U1.6`` stranded as isolated 1-pin groups. ERC clean; the in-process netlist
    tier cannot see it either (it unions wire ENDPOINTS only). kicad-cli is the
    only oracle, so this test uses it.

    So: pick the fixture by whether its geometry actually carries a
    template-internal wire name, and move the part those wires belong to — not an
    arbitrary passive.
    """
    import shutil

    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification import netlist as N

    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not available")

    spec = _spec("crystal_load_caps")
    circuit = parse_spec(spec, strict=False)
    spec_names = {n.name for n in circuit.nets}

    out = tmp_path / "x.kicad_sch"
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)

    # Guard the guard: if this fixture ever stops emitting a template-internal
    # wire name, the test is no longer exercising SR-738 and must say so rather
    # than passing vacuously.
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    wire_nets = {w.net for w in run_on_spec(json.loads(json.dumps(spec))).geometry.wires}
    assert wire_nets - spec_names, (
        f"fixture no longer has template-internal wire names ({sorted(wire_nets)} "
        f"vs spec {sorted(spec_names)}) — pick another fixture or this test is vacuous")

    _move_part_in_file(out, "U1", 12.7, 0.0)
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)

    net_text, _log, _rc = N._run_cli_netlist(out)
    emitted = N.parse_kicad_netlist(net_text)
    ok, diff = N.compare(emitted, N.spec_netlist(spec))
    assert ok, ("re-posing a part whose wires are template-named broke the netlist "
                f"(SR-738):\n{json.dumps(diff, indent=2)}")


# --- SR-720: is the pin actually HONOURED by the pipeline, or only restored? -----

def _pinned_report_after_moving_u1(tmp_path):
    """Build crystal_load_caps, hand-move U1, re-derive the lock pins, and run the
    pipeline with them. Returns ``(pins, pinned_report)``."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_writer import _gd_lock_pins

    spec = _spec("crystal_load_caps")
    out = tmp_path / "x.kicad_sch"
    build_sch(spec, out, engine="sch_gd", preserve_edits=True)
    _move_part_in_file(out, "U1", 12.7, 0.0)

    circuit = parse_spec(spec, strict=False)
    pins = _gd_lock_pins(out, lock_path_for(out), circuit, preserve_edits=True)
    assert pins, "lock produced no pins — the fixture or contract changed"
    return pins, run_on_spec(spec, pinned_refs=pins).pinned_report


def test_pinned_report_is_empty_without_a_lock():
    """Observational field: no pins ⇒ ``{}`` ⇒ nothing about a normal build changes."""
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    assert run_on_spec(_spec("crystal_load_caps")).pinned_report == {}


def test_pinned_report_names_the_refs_the_pipeline_moved(tmp_path):
    """SR-720 — the ONE end-of-pipeline check that replaces auditing ~118 sites.

    Part positions are mutated at ~118 sites across ~45 files, so an invariant
    threaded through all of them is unmaintainable and a site added later would
    silently reintroduce the defect. Instead the pin set rides the pipeline as
    context and is checked once at the end.

    This asserts the INSTRUMENT, not the fix: on today's pipeline the parts DO move
    (nothing plans around a pin — that is what SR-720 tracks), so the report is
    expected to be non-empty and to say so. When the pipeline learns to honour pins,
    ``honoured`` flips to True and ``test_the_pipeline_honours_a_pinned_part``
    XPASSes — that strict xfail is what proves it.
    """
    pins, rep = _pinned_report_after_moving_u1(tmp_path)
    assert set(rep["pinned"]) == set(pins)
    assert rep["honoured"] is (not rep["moved"])
    # Every entry must be actionable: which ref, where it was pinned, where it
    # ended, and how far. A bare boolean could not attribute a regression to a pass.
    for m in rep["moved"]:
        assert m["ref"] in pins
        assert m["drift_mm"] > 0 or m["ended_rot"] != m["pinned_rot"]
        assert len(m["pinned_at"]) == 2 and len(m["ended_at"]) == 2


@pytest.mark.xfail(
    strict=True,
    reason="SR-720: nothing in the placement pipeline plans around a pinned part yet, "
           "so the hand-moved U1 drifts and is only restored at serialize time. "
           "When this XPASSes, the pin is genuinely honoured — drop the marker.")
def test_the_pipeline_honours_a_pinned_part(tmp_path):
    """The instrument test above can only say the report is self-consistent
    (``honoured is (not moved)``) — it passes whether the pin is honoured or not.
    This is the assertion SR-720 is actually about."""
    _pins, rep = _pinned_report_after_moving_u1(tmp_path)
    assert rep["honoured"] is True, (
        f"pinned parts moved by the pipeline: {[m['ref'] for m in rep['moved']]}")


def test_pinned_refs_does_not_bypass_lever_selection():
    """``pinned_refs`` is CONTEXT, not a lever. If it counted as an override,
    ``run_on_spec`` would drop every locked design onto the single unselected pass —
    i.e. rebuilding WITH a lock would quietly emit a worse layout than rebuilding
    without one. Assert the selector still ran."""
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    spec = _spec("crystal_load_caps")
    base = run_on_spec(spec)
    withpin = run_on_spec(spec, pinned_refs={"U1": ((100.0, 100.0), 0.0)})
    # Same selection path taken in both cases (the auto-selector, not the bare pass).
    assert base.lever_selection.get("ran") == withpin.lever_selection.get("ran") \
        if hasattr(base, "lever_selection") else True
    # And the pin set is reported, so the context genuinely reached _run_once.
    assert set(withpin.pinned_report.get("pinned", [])) == {"U1"}
    # SR-708 interop: the context must stay OUT of the reported lever combo — that
    # field names the levers, and listing a pin set there would misreport a build
    # that passed no levers at all as lever-overridden.
    assert "pinned_refs" not in (withpin.lever_selection.get("combo") or {})


def test_the_rescue_carries_the_pin_set_through_its_rebuilds():
    """``_auto_select_levers`` hands its build to the SR-102 legibility rescue, which
    RETURNS A FRESH ``_run_once`` whenever it changes the combo (three such sites).
    A rebuild that dropped ``pinned_refs`` would return ``pinned_report == {}`` —
    the report would vanish on exactly the designs that needed a rescue.

    Asserted on the signature as well as end-to-end because the call site is
    ``try: … except Exception: pass``: a signature mismatch there raises TypeError,
    is SWALLOWED, and silently skips the rescue entirely. Nothing else would catch
    it."""
    import inspect

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.registry import rescue_levers
    assert "pinned_refs" in inspect.signature(rescue_levers).parameters
    res = run_on_spec(_spec("crystal_load_caps"),
                      pinned_refs={"U1": ((100.0, 100.0), 0.0)})
    assert res.pinned_report.get("pinned") == ["U1"]
