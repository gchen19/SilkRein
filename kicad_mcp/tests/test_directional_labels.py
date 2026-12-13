"""Phase 4d-keepout-directional-labels — direction-aware net labels.

The legacy ``_label_clear_endpoint`` defaulted every label-stub to
``pin + (+5.08mm, 0)``, regardless of the pin's actual outward
direction. For pins on the LEFT side of a body (STM32 left-side
pins, connector pins, etc.), the +X default puts the label INSIDE
the body proper, and the +X-extension loop just goes deeper.

This slice gives ``_label_clear_endpoint`` an ``outward`` kwarg so
each call site can pass the pin's actual outward unit vector (from
:func:`pin_outward_unit`). The matching label justification +
rotation are picked by :func:`_label_orientation_from_outward`.

Opt-in via ``direction_aware_labels=True`` on ``build_sch`` /
``build_multi_sheet_project`` / ``build_project`` so the legacy
+X-only callers (voltage_divider canary fixture, mcu_touch_display
round-trip reference) keep emitting byte-identical output.

See ``design/_archive/phase_4d_keepout_directional_labels_subkickoff.md``.
"""
from __future__ import annotations

from pathlib import Path


from kicad_mcp.authoring.sch.constants import PIN_STUB_LENGTH
from kicad_mcp.authoring.sch_writer import (
    _label_clear_endpoint,
    _label_orientation_from_outward,
)


# --- _label_orientation_from_outward (pure helper) -------------------------


def test_label_orientation_horizontal():
    """Axis-aligned horizontal outward → rotation 0, justify by sign of X."""
    assert _label_orientation_from_outward((1.0, 0.0)) == ("left", 0)
    assert _label_orientation_from_outward((-1.0, 0.0)) == ("right", 0)


def test_label_orientation_vertical():
    """Axis-aligned vertical outward → rotation 90, justify by sign of Y."""
    assert _label_orientation_from_outward((0.0, 1.0)) == ("left", 90)
    assert _label_orientation_from_outward((0.0, -1.0)) == ("right", 90)


def test_label_orientation_diagonal_snaps_to_dominant_axis():
    """Off-axis outward (rare; happens only on rotated symbols with
    non-cardinal pin orientations) snaps to whichever axis dominates.
    Guards against a NaN / fractional rotation slipping into the emit.
    """
    # X dominant.
    assert _label_orientation_from_outward((0.9, 0.4)) == ("left", 0)
    assert _label_orientation_from_outward((-0.9, 0.4)) == ("right", 0)
    # Y dominant.
    assert _label_orientation_from_outward((0.3, 0.95)) == ("left", 90)
    assert _label_orientation_from_outward((0.3, -0.95)) == ("right", 90)
    # Exact 45° ties prefer horizontal (>= in the predicate). Either
    # answer is visually fine; we just need determinism.
    assert _label_orientation_from_outward((0.5, 0.5)) == ("left", 0)


# --- _label_clear_endpoint outward kwarg -----------------------------------


def test_label_clear_endpoint_outward_left_default():
    """outward=(-1, 0), no obstacles → endpoint = pin + (-5.08, 0).

    Catches the STM32 left-side-pin failure mode at the helper layer:
    a pin pointing left should not get a +X stub.
    """
    pin = (100.0, 50.0)
    end = _label_clear_endpoint(
        pin, "DISPLAY_BUSY", body_bboxes=[],
        outward=(-1.0, 0.0),
    )
    assert end == (pin[0] - PIN_STUB_LENGTH, pin[1])


def test_label_clear_endpoint_outward_up_default():
    """outward=(0, 1), no obstacles → endpoint = pin + (0, 5.08).

    Vertical-outward case — relevant on connectors with top-row
    pins or default-rotation resistors (pin 1 outward = -Y, pin 2
    outward = +Y).
    """
    pin = (100.0, 50.0)
    end = _label_clear_endpoint(
        pin, "VIN", body_bboxes=[],
        outward=(0.0, 1.0),
    )
    assert end == (pin[0], pin[1] + PIN_STUB_LENGTH)


def test_label_clear_endpoint_outward_down_default():
    """outward=(0, -1) → endpoint = pin + (0, -5.08)."""
    pin = (100.0, 50.0)
    end = _label_clear_endpoint(
        pin, "GND", body_bboxes=[],
        outward=(0.0, -1.0),
    )
    assert end == (pin[0], pin[1] - PIN_STUB_LENGTH)


def test_label_clear_endpoint_default_outward_legacy_plus_x():
    """No ``outward`` kwarg → legacy +X behavior preserved.

    Critical back-compat: the synthetic test fixtures in
    ``test_trace_tighten_label_wire_aware`` etc. call without
    ``outward`` and assert specific +X coordinates.
    """
    pin = (100.0, 50.0)
    end_default = _label_clear_endpoint(pin, "L", body_bboxes=[])
    end_explicit_plus_x = _label_clear_endpoint(
        pin, "L", body_bboxes=[], outward=(1.0, 0.0),
    )
    assert end_default == end_explicit_plus_x == (pin[0] + PIN_STUB_LENGTH, pin[1])


def test_label_clear_endpoint_extends_in_outward_direction():
    """Body LEFT of pin (outward = -X). The default left-stub endpoint
    lands inside the body; the extension loop must walk FURTHER LEFT
    (more-negative X), not right.

    Body is positioned so it covers ``pin + (-5.08, 0)`` exactly,
    forcing one extension step.
    """
    pin = (100.0, 50.0)
    # Body covers x ∈ [88, 96], so default endpoint (100-5.08, 50) = (94.92, 50)
    # falls inside.
    body_bbox = (88.0, 49.0, 96.0, 51.0)
    end = _label_clear_endpoint(
        pin, "MCU_SCL", body_bboxes=[body_bbox],
        outward=(-1.0, 0.0),
    )
    # Endpoint must be further LEFT than the default (more negative X).
    assert end[0] < pin[0] - PIN_STUB_LENGTH, (
        f"expected extension in -X direction, got {end}"
    )
    # Y unchanged — horizontal-outward extension stays on the pin's row.
    assert end[1] == pin[1]


def test_label_clear_endpoint_extends_in_outward_up_direction():
    """Body ABOVE pin (outward = +Y). The default up-stub endpoint
    lands inside the body; extension must walk FURTHER UP.
    """
    pin = (100.0, 50.0)
    # Body covers y ∈ [54, 60], so default endpoint (100, 55.08) falls inside.
    body_bbox = (98.0, 54.0, 102.0, 60.0)
    end = _label_clear_endpoint(
        pin, "VBUS", body_bboxes=[body_bbox],
        outward=(0.0, 1.0),
    )
    assert end[1] > pin[1] + PIN_STUB_LENGTH, (
        f"expected extension in +Y direction, got {end}"
    )
    # X unchanged — vertical-outward extension stays on the pin's column.
    assert end[0] == pin[0]


# --- build_sch integration: direction_aware_labels flag --------------------


EXAMPLES = Path(__file__).parent.parent / "examples"


# --- Round-trip canary: mcu_touch_display under direction-aware ------------


# SR-1401: this was a NON-STRICT xfail that had been XPASSing on `main`, so the
# row asserted nothing and nobody was told its premise had died. The recorded
# reason was a specific claim about the emitter:
#
#   "flipping to outward-direction emission moves labels to positions that
#    coincide with other pins / labels and collapse nets on re-extract"
#
# ⚠ That is not what was failing. Bisected to 0333ae70 ("Phase 4 audit
# infrastructure + bus recognition"), whose only two changes are a
# `use_bus_recognition` flag that DEFAULTS OFF (this test never sets it, so it
# is inert here) and one added entry in `symbol_lib.DEFAULT_STOCK_LIBRARY_ROOTS`:
# `~/.local/opt/kicad-10.0/usr/share/kicad/symbols`. Before that entry existed,
# this test did not fail on label geometry at all — it died in
#
#   SymbolNotFound: library 'power' not found in any of:
#     ['/Applications/KiCad/...', '/usr/share/kicad/symbols',
#      '/usr/local/share/kicad/symbols']
#
# confirmed by re-running the pre-flip commit under `--runxfail`. A non-strict
# xfail swallows ANY failure, so an environment error wearing a confident
# geometry explanation sat here for ~2900 commits.
#
# MEASURED on `main` 2026-09-05, this box:
#
#   as the test runs it  (honor_spec_positions=True, direction_aware=True)
#                                                     66 nets -> 66   EQUAL
#   control              (direction_aware=False)      66 -> 66        EQUAL
#   perturbed            (honor_spec_positions=False) 66 -> 54        DIFFERS
#
# The perturbed row is the sensitivity evidence: the assertion still has teeth
# — twelve nets collapse when the geometry moves — so this is a gate, not a
# tautology. It is deliberately NOT pinned as its own test: 54 is a placement
# artefact that a better placer should be free to improve.
#
# The remaining environment dependency is handled by SKIPPING on
# SymbolNotFound rather than failing, the same idiom as test_multiunit_emit.py.
# A box with no stock symbol library cannot answer this question, and an
# unreadable red there is worse than an honest skip.


# --- Solar_charger label-body overlap drop regression ---------------------

# A label anchored exactly ON its own body's edge is the NORMAL, legible
# emission: the stub runs outward from the pin and the anchor lands at the
# body boundary, with the text drawn entirely outside. "Inside the body" means
# buried in the interior, so the predicate below is strict — but a bare `<` on
# raw floats is knife-edge, and SR-1392 is what that costs.
#
# Measured 2026-09-05 on solar_charger, direction_aware_labels=True: NINE
# labels anchor exactly on their own body's edge. Eight are not counted; the
# ninth, `Net-(U2-Pad7)` on U2.EN, IS — because U2 sits at x=238.76 with a
# half-width of 15.24, and in IEEE-754
#
#     238.76 - 15.24 == 223.51999999999998   (the label parses as 223.52)
#
# so the anchor is "inside" by 2.8e-14 mm. Its eight twins survive only because
# their own subtractions happen to land exact. The render says all nine are the
# same picture. `renders/` is gitignored, so there is no in-tree path to
# cite: regenerate with `kicad_mcp.rendering.render_schematic` on the two
# emitted sheets and crop around U2.EN (223.52, 35.56) on subsystem_1 and
# U1's right edge (111.76, 115-128) on subsystem_0.
#
# 0.01 mm is the same tolerance this function already uses to match a label
# anchor to a wire endpoint, and it is 1/254 of the finest placement grid
# (2.54 mm), so it cannot hide a label that is genuinely in the interior.
_INSIDE_BODY_TOL_MM = 0.01


def _anchor_strictly_inside(
    bbox: tuple[float, float, float, float], lx: float, ly: float,
) -> bool:
    """True when ``(lx, ly)`` is inside ``bbox`` by more than the tolerance.

    Split out from :func:`_count_label_anchor_inside_own_body` so the
    boundary rule itself is unit-testable — see
    ``test_anchor_strictly_inside_*``.
    """
    t = _INSIDE_BODY_TOL_MM
    return (bbox[0] + t < lx < bbox[2] - t
            and bbox[1] + t < ly < bbox[3] - t)


def test_anchor_strictly_inside_counts_the_interior():
    """A label genuinely buried in the body is still counted — the
    catastrophe this gate exists for must survive the tolerance."""
    bb = (10.0, 10.0, 30.0, 30.0)
    assert _anchor_strictly_inside(bb, 20.0, 20.0)
    assert _anchor_strictly_inside(bb, 10.1, 29.9)


def test_anchor_strictly_inside_ignores_the_edge():
    """On the edge, and float noise either side of it, is NOT inside."""
    bb = (10.0, 10.0, 30.0, 30.0)
    for x in (10.0, 30.0, 10.0 + 2.8e-14, 30.0 - 2.8e-14, 10.005, 29.995):
        assert not _anchor_strictly_inside(bb, x, 20.0), x
    for y in (10.0, 30.0, 10.0 + 2.8e-14, 30.0 - 2.8e-14):
        assert not _anchor_strictly_inside(bb, 20.0, y), y


def test_anchor_strictly_inside_reproduces_the_1392_case():
    """The exact U2 geometry from SR-1392: the float-noise hit is dropped
    while its 0.01 mm-deep neighbour is not."""
    bb = (238.76 - 15.24, 22.86, 254.0, 58.42)   # == 223.51999999999998, ...
    assert bb[0] != 223.52 and bb[0] < 223.52, repr(bb[0])
    assert not _anchor_strictly_inside(bb, 223.52, 35.56)
    assert _anchor_strictly_inside(bb, 223.52 + 0.02, 35.56)


def _count_label_anchor_inside_own_body(sch_path: Path) -> int:
    """Count labels whose ``(at x y)`` lies inside the body bbox of the
    SAME part the label's stub-wire connects to.

    This is the "visible catastrophe" the directional-labels slice
    targets: a label-stub from a pin lands the label INSIDE that pin's
    own part body (typical for LEFT-side MCU pins where the legacy +X
    stub pushes the anchor into the body interior). Labels that
    incidentally overlap a DIFFERENT body are a separate placement
    issue not addressed by this slice.

    Parsed inline (no LSP/CLI) so the test is hermetic.
    """
    import re
    from kicad_mcp.authoring import pcb_writer
    from kicad_mcp.authoring.sch.geometry import (
        body_world_bbox, pin_world_position,
    )
    from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
    from kicad_mcp.authoring.sch_extractor import extract_spec

    spec = extract_spec(sch_path)
    cat = SymbolCatalog(preloaded=spec.get("_lib_symbols"))
    body_bboxes: dict[str, tuple[float, float, float, float]] = {}
    pin_to_ref: dict[tuple[int, int], str] = {}
    for p in spec["parts"]:
        ref = p["ref"]
        lib_id = p.get("symbol") or pcb_writer.default_symbol_for(
            ref, p.get("footprint", ""),
        )
        try:
            cat.ensure(lib_id)
        except Exception:
            continue
        part = pcb_writer.PartSpec(
            ref=ref, value=p.get("value", ""),
            footprint=p.get("footprint", ""),
            symbol=p.get("symbol"),
            at_mm=tuple(p["at_mm"]),
            rotation_deg=float(p.get("rotation_deg", 0)),
        )
        try:
            body_bboxes[ref] = body_world_bbox(part, lib_id, cat)
        except Exception:
            continue
        for pad in cat.pin_numbers(lib_id):
            try:
                pw = pin_world_position(part, pad, cat)
                pin_to_ref[(int(round(pw[0] * 100)),
                            int(round(pw[1] * 100)))] = ref
            except Exception:
                pass

    text = sch_path.read_text()
    label_re = re.compile(
        r'\((?:hierarchical_label|global_label|label)\s+"[^"]+"\s*\n'
        r'\s*(?:\(shape \w+\)\s*\n\s*)?'
        r'\(at\s+([-\d.]+)\s+([-\d.]+)',
        re.MULTILINE,
    )
    wire_re = re.compile(
        r'\(wire\s*\n\s*\(pts\s+\(xy\s+([-\d.]+)\s+([-\d.]+)\)'
        r'\s+\(xy\s+([-\d.]+)\s+([-\d.]+)\)',
        re.MULTILINE,
    )
    wires = [
        (float(m.group(1)), float(m.group(2)),
         float(m.group(3)), float(m.group(4)))
        for m in wire_re.finditer(text)
    ]

    n = 0
    for m in label_re.finditer(text):
        lx, ly = float(m.group(1)), float(m.group(2))
        owner_ref = None
        for ax, ay, bx, by in wires:
            if abs(ax - lx) < 0.01 and abs(ay - ly) < 0.01:
                pe = (bx, by)
            elif abs(bx - lx) < 0.01 and abs(by - ly) < 0.01:
                pe = (ax, ay)
            else:
                continue
            owner_ref = pin_to_ref.get((
                int(round(pe[0] * 100)), int(round(pe[1] * 100)),
            ))
            if owner_ref is not None:
                break
        if owner_ref is None:
            continue
        own_bb = body_bboxes.get(owner_ref)
        if own_bb is None:
            continue
        if _anchor_strictly_inside(own_bb, lx, ly):
            n += 1
    return n


# NOT `@pytest.mark.slow` since SR-1392. It carried that marker from the day it
# was written, and the orphan-row audit (SR-1392) classified the row as `ungated` AND
# `marker-gated` — its own docstring calls that combination "the dangerous
# ones: a developer running `pytest tests/that_file.py` sees green and the row
# never executed", which is literally what happened here (`14 passed, 1
# deselected`). No gate lane collected it, and the one nightly shard that did
# (`nightly-heavy`'s `remainder`) was timeout-killed for seven consecutive
# nights (SR-1084), so the red below went unreported from the day it appeared.
#
# The marker never fit: measured 2026-09-05, three cold runs, 5.96 / 6.09 /
# 7.50 s wall. The PR `test` job is 1m42s-9m33s, so this buys a reporting path
# for ~6 s. `slow` in this repo means the sch_gd auto-select sweeps at
# 24-192 s/fixture; this is two solar_charger emits.
