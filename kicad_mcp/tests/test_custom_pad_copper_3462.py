"""SR-3462 — a ``custom`` pad is its anchor AND its primitives, not its ``(size w h)``.

The via pad guard (``recipes.hot_loop_drc._pad_short_filter``) and the audit
(``pcb.via_pad_shorts.via_pad_shorts``) read every pad as its size rectangle.
For a ``custom`` pad that is only the anchor: the ``(primitives …)`` copper
reaches past it (0.25 mm on a UDFN-4 corner pad), so the guard kept a via whose
ring KiCad's DRC puts 0.017 mm from the pad, and the audit could not see a via
drilled through the drawn copper.

Both now iterate :mod:`silkroute.core.pad_copper`: the real copper — anchor ∪
each primitive, in the pad's own frame — not a bounding box, so a refusal off a
custom pad still names a real violation.

The oracle is KiCad 10.0.0's own DRC (``--all-track-errors``, a 2.5 mm
clearance rule, 0.3 mm vias): ``_MEASURED`` is a slice of the ``actual`` gap it
reports round one custom pad per footprint, for every primitive kind KiCad
accepts in a pad; ``_UDFN_MEASURED`` is the same on the library UDFN-4 through
``build_pcb``. ``test_the_reading_agrees_with_kicad_drc`` re-measures the whole
hand probe when kicad-cli is present.
"""
from __future__ import annotations

import json
import math
import re
import subprocess

import pytest

from kicad_mcp.authoring.pcb.via_pad_shorts import via_pad_shorts
from kicad_mcp.authoring.recipes.hot_loop_drc import _pad_short_filter
from kicad_mcp.autorouter.dsn_si import FixedVia

VIA_MM = 0.3
_PAD_AT = (1.2, 0.3)          # footprint-local, in every hand probe below

#: The reading may sit this far on the unsafe side of DRC (a larger gap than
#: KiCad's): 0.001 mm was measured, on a stroked arc / circle outline, which
#: KiCad polygonises a hair outside the true curve.
TOL_MM = 0.002

#: One primitive per kind, in the pad's own frame; each overlaps the anchor so
#: the padstack is valid ("must resolve to a single polygon").
_PRIMS = {
    "poly": "(gr_poly (pts (xy 0.15 0.2) (xy 0.15 -0.2) (xy 0.6 -0.2)) (width 0) (fill yes))",
    "polyw": "(gr_poly (pts (xy 0.15 0.2) (xy 0.15 -0.2) (xy 0.6 -0.2)) (width 0.1) (fill yes))",
    "line": "(gr_line (start 0 0) (end 0.7 0.5) (width 0.15))",
    "rectf": "(gr_rect (start 0.1 -0.5) (end 0.8 -0.1) (width 0) (fill yes))",
    "recto": "(gr_rect (start 0 -0.7) (end 0.8 0) (width 0.1) (fill no))",
    "circlef": "(gr_circle (center 0.4 0) (end 0.7 0) (width 0) (fill yes))",
    "circleo": "(gr_circle (center 0.4 0) (end 0.7 0) (width 0.1) (fill no))",
    "arc": "(gr_arc (start 0 0) (mid 0.3 0.3) (end 0.6 0) (width 0.12))",
    "curve": "(gr_curve (pts (xy 0 0) (xy 0.5 0) (xy 0.5 0.6) (xy 1.0 0.6)) (width 0.12))",
    # the anchor is a 0.4 mm circle, not the (size 0.4 0.4) square
    "anchorcircle": "(gr_line (start 0 0) (end 0.7 0.5) (width 0.15))",
}
#: ``(side, footprint rotation F, pad file angle A)``
_CASES = [("F", 0, 0), ("F", 90, 90), ("F", 45, 45), ("F", 0, 30), ("B", 270, 270)]

#: ``(kind, side, F, A, footprint at) -> [(via x, via y, DRC actual gap mm,
#: the gap the anchor rectangle alone gave)]`` — KiCad 10.0.0.
_MEASURED = {
    ("poly", "F", 0, 0, (20, 20)): [
        (22.3746, 19.8725, 0.468, 0.8995), (22.8742, 20.5952, 1.0328, 1.3772),
        (22.431, 20.5171, 0.6064, 0.9311), (20.0254, 20.7275, 0.8996, 0.8995)],
    ("poly", "F", 45, 45, (40, 20)): [
        (42.1534, 18.0613, 0.9448, 1.3936), (41.8641, 18.406, 0.5016, 0.9453),
        (41.3559, 17.6894, 0.9586, 1.3145), (40.2572, 20.3212, 0.9453, 0.9453)],
    ("poly", "F", 0, 30, (50, 20)): [(52.431, 20.5171, 0.8376, 0.8581)],
    ("poly", "B", 270, 270, (60, 20)): [
        (60.2814, 22.7975, 0.9179, 1.3469), (59.4048, 22.8742, 1.0328, 1.3772),
        (61.0023, 22.2927, 1.0574, 1.3004), (59.2725, 20.0254, 0.8996, 0.8995)],
    ("polyw", "F", 45, 45, (90, 20)): [(92.2917, 19.5807, 0.8002, 0.8502)],
    ("line", "F", 45, 45, (60, 30)): [(62.7348, 29.6588, 0.709, 1.3001)],
    ("line", "B", 270, 270, (80, 30)): [
        (78.6073, 32.5023, 0.62, 1.3076), (79.4048, 32.8742, 0.7705, 1.3772),
        (78.1025, 31.7814, 0.8789, 1.3126), (81.2975, 30.6186, 1.3126, 1.3126)],
    ("rectf", "F", 45, 45, (30, 40)): [
        (31.2777, 38.1326, 0.1618, 0.8654), (31.8641, 38.406, 0.2952, 0.9453),
        (30.6331, 38.189, 0.4829, 0.8567), (30.2572, 40.3212, 0.9453, 0.9453)],
    ("rectf", "B", 270, 270, (50, 40)): [
        (50.2814, 42.7975, 0.6516, 1.3469), (50.1275, 42.3746, 0.2246, 0.8995),
        (51.0023, 42.2927, 0.704, 1.3004), (49.2725, 40.0254, 0.8996, 0.8995)],
    ("recto", "F", 45, 45, (80, 40)): [
        (82.1534, 38.0613, 0.6936, 1.3936), (82.6581, 38.7822, 0.8319, 1.3342)],
    ("recto", "B", 270, 270, (20, 50)): [
        (20.6576, 52.0035, 0.0576, 0.8505), (20.1275, 52.3746, 0.1746, 0.8995),
        (19.4829, 52.431, 0.2826, 0.9311), (19.2725, 50.0254, 0.8996, 0.8995)],
    ("circlef", "B", 270, 270, (70, 50)): [
        (69.4048, 52.8742, 0.8579, 1.3772), (70.2814, 52.7975, 0.8812, 1.3469),
        (68.6073, 52.5023, 0.9671, 1.3076), (69.2725, 50.0254, 0.8996, 0.8995)],
    ("circleo", "F", 45, 45, (20, 60)): [
        (22.2917, 59.5807, 0.5719, 0.8502), (22.0182, 60.1671, 0.7788, 0.8952)],
    ("circleo", "B", 270, 270, (40, 60)): [
        (39.4829, 62.431, 0.3589, 0.9311), (40.1275, 62.3746, 0.3847, 0.8995),
        (40.6576, 62.0035, 0.5391, 0.8505), (40.931, 61.4171, 0.7445, 0.8832)],
    ("arc", "F", 45, 45, (70, 60)): [
        (72.1534, 58.0613, 0.8935, 1.3936), (72.6581, 58.7822, 0.9237, 1.3342),
        (71.3559, 57.6894, 1.0466, 1.3145), (69.9679, 60.6659, 1.3936, 1.3936)],
    ("arc", "B", 270, 270, (90, 60)): [
        (89.4048, 62.8742, 0.8955, 1.3772), (90.2814, 62.7975, 0.9446, 1.3469),
        (88.6073, 62.5023, 0.9728, 1.3076), (91.2975, 60.6186, 1.3126, 1.3126)],
    ("curve", "F", 45, 45, (40, 70)): [
        (42.2917, 69.5807, 0.2548, 0.8502), (42.0182, 70.1671, 0.7382, 0.8952)],
    ("anchorcircle", "F", 45, 45, (90, 70)): [
        (92.6581, 68.7822, 0.6436, 1.2874), (92.1534, 68.0613, 0.9613, 1.3436)],
}


def _board(footprints: list[str], vias: list[str] = ()) -> str:
    return ('(kicad_pcb (version 20241229) (generator "test")\n'
            '  (net 0 "") (net 1 "A") (net 2 "C")\n'
            + "\n".join(footprints) + "\n" + "\n".join(vias) + "\n)\n")


def _footprint(ref: str, at, side: str, frot: float, pad_angle: float, kind: str) -> str:
    """One footprint with ONE custom pad on net C at local ``_PAD_AT``: anchor
    0.3 x 0.4 (a 0.4 mm circle for ``anchorcircle``) plus ``_PRIMS[kind]``."""
    fat = f"{at[0]} {at[1]}" + (f" {frot:g}" if frot else "")
    pat = f"{_PAD_AT[0]} {_PAD_AT[1]}" + (f" {pad_angle:g}" if pad_angle else "")
    anchor, size = (("circle", "0.4 0.4") if kind == "anchorcircle"
                    else ("rect", "0.3 0.4"))
    return (f'  (footprint "t:P" (layer "{side}.Cu") (at {fat})\n'
            f'    (property "Reference" "{ref}" (at 0 0) (layer "{side}.SilkS")\n'
            f'      (effects (font (size 1 1) (thickness 0.15))))\n'
            f'    (pad "1" smd custom (at {pat}) (size {size})'
            f' (layers "{side}.Cu" "{side}.Mask")\n'
            f'      (options (clearance outline) (anchor {anchor}))\n'
            f'      (primitives {_PRIMS[kind]}) (net 2 "C")))')


#: A far-away pad on net A, so the audit can name net 1.
_NET_A_PAD = ('  (footprint "t:P" (layer "F.Cu") (at 150 150)\n'
              '    (property "Reference" "Q9" (at 0 0) (layer "F.SilkS")\n'
              '      (effects (font (size 1 1) (thickness 0.15))))\n'
              '    (pad "1" smd rect (at 0 0) (size 0.5 0.5)'
              ' (layers "F.Cu" "F.Mask") (net 1 "A")))')


def _via(x: float, y: float, net_id: int = 1) -> str:
    return (f'  (via (at {x} {y}) (size {VIA_MM}) (drill 0.15)'
            f' (layers "F.Cu" "B.Cu") (net {net_id}))')


def _copper(text: str) -> dict:
    """``{reference: PadCopper}`` of a one-pad-per-footprint board text."""
    from silkroute.core import sexpr
    from silkroute.core.pad_copper import iter_file_pad_copper
    out = {}
    for fp, _pad, copper in iter_file_pad_copper(sexpr.loads(text)):
        ref = next(str(c[2]).strip('"') for c in fp
                   if isinstance(c, list) and sexpr.tag_of(c) == "property")
        out[ref] = copper
    return out


def _measured_copper(key):
    kind, side, frot, pad_angle, at = key
    return _copper(_board([_footprint("Q1", at, side, frot, pad_angle, kind)]))["Q1"]


# ---- the reading against the oracle ------------------------------------------

@pytest.mark.parametrize("key", list(_MEASURED),
                         ids=lambda k: f"{k[0]}-{k[1]}-F{k[2]}-A{k[3]}")
def test_the_copper_reading_matches_kicads_measured_gap(key):
    """Anchor ∪ primitive gives DRC's gap for every primitive kind, turned and
    not, front and back — and is never more than ``TOL_MM`` above it."""
    copper = _measured_copper(key)
    assert copper.is_custom and copper.primitives and copper.unread == ()
    for vx, vy, actual, _rect_gap in _MEASURED[key]:
        gap = copper.distance(vx, vy) - VIA_MM / 2
        assert gap <= actual + TOL_MM, (vx, vy)
        assert gap == pytest.approx(actual, abs=TOL_MM), (vx, vy)


def test_the_anchor_rectangle_alone_overstates_the_gap():
    """What this issue removes: the size rectangle reads up to 0.79 mm more gap
    than DRC on these pads — and it is what ``PadCopper.rect`` still is, so the
    stored fourth column is reproduced exactly."""
    worst = 0.0
    for key, rows in _MEASURED.items():
        copper = _measured_copper(key)
        for vx, vy, actual, rect_gap in rows:
            if key[0] != "anchorcircle":
                assert copper.rect.distance(vx, vy) - VIA_MM / 2 == pytest.approx(
                    rect_gap, abs=1e-4)
            worst = max(worst, rect_gap - actual)
    assert worst > 0.75


@pytest.mark.parametrize("shape, extra", [
    ("rect", ""), ("roundrect", " (roundrect_rratio 0.25)"), ("oval", ""), ("circle", "")])
def test_a_pad_that_is_not_custom_reads_exactly_as_its_rectangle(shape, extra):
    """rect / roundrect / oval / circle: the same object's ``PadRect`` answers,
    bit for bit — nothing moved for them."""
    from silkroute.core import sexpr
    from silkroute.core.pad_copper import iter_file_pad_copper
    from silkroute.core.pad_rect import iter_file_pad_rects
    fps = []
    for i, (side, frot, pad_angle) in enumerate(_CASES):
        fat = f"{20 + 10 * i} 20" + (f" {frot:g}" if frot else "")
        pat = "1.2 0.3" + (f" {pad_angle:g}" if pad_angle else "")
        fps.append(f'  (footprint "t:P" (layer "{side}.Cu") (at {fat})\n'
                   f'    (pad "1" smd {shape} (at {pat}) (size 0.6 1.6)'
                   f' (layers "{side}.Cu" "{side}.Mask"){extra} (net 2 "C")))')
    doc = sexpr.loads(_board(fps))
    rects = [r for _fp, _pad, r in iter_file_pad_rects(doc)]
    coppers = [c for _fp, _pad, c in iter_file_pad_copper(doc)]
    assert len(coppers) == len(rects) == len(_CASES)
    for rect, copper in zip(rects, coppers, strict=True):
        assert copper.rect == rect and not copper.is_custom
        assert copper.primitives == () and copper.shape == shape
        for i in range(36):
            for dist in (0.1, 0.5, 0.9, 1.4):
                t = math.radians(10 * i + 3)
                x, y = rect.cx + dist * math.cos(t), rect.cy + dist * math.sin(t)
                assert copper.distance(x, y) == rect.distance(x, y)
                for reach in (0.15, 0.35, 0.5):
                    assert copper.within_reach(x, y, reach) == rect.within_reach(x, y, reach)


def test_within_reach_is_the_distance_rule_on_a_custom_pad():
    copper = _measured_copper(("poly", "F", 45, 45, (40, 20)))
    for i in range(72):
        for dist in (0.1, 0.3, 0.5, 0.7, 1.0):
            t = math.radians(5 * i + 1)
            x = copper.rect.cx + dist * math.cos(t)
            y = copper.rect.cy + dist * math.sin(t)
            d = copper.distance(x, y)
            assert d <= copper.rect.distance(x, y)        # never less copper
            for reach in (0.15, 0.35):
                if abs(d - reach) > 1e-9:
                    assert copper.within_reach(x, y, reach) == (d < reach)


def test_a_primitive_the_reader_does_not_know_is_named():
    text = _board([_footprint("Q1", (20, 20), "F", 0, 0, "poly").replace(
        "(primitives ", "(primitives (gr_text \"x\" (at 0 0)) ")])
    copper = _copper(text)["Q1"]
    assert dict(copper.unread) == {"pad_primitive_text": 1}
    assert len(copper.primitives) == 1


def _drc_via_pad_gaps(cli, work, footprints, vias) -> list[tuple[str, float, float, float]]:
    """``(pad's footprint ref, via x, via y, DRC actual gap)`` for every via-to-pad
    clearance violation KiCad reports on the probe board, under a 2.5 mm
    via-to-pad-only rule."""
    work.mkdir()
    pcb = work / "probe.kicad_pcb"
    pcb.write_text(_board(footprints, vias))
    (work / "probe.kicad_pro").write_text("{}")
    (work / "probe.kicad_dru").write_text(
        "(version 1)\n(rule wide (condition \"A.Type == 'Via' && B.Type == 'Pad'\")"
        " (constraint clearance (min 2.5mm)))\n")
    report = work / "drc.json"
    subprocess.run([cli, "pcb", "drc", "--format", "json", "--severity-all",
                    "--all-track-errors", "--units", "mm", "-o", str(report),
                    str(pcb)], capture_output=True, check=False, timeout=300)
    if not report.exists():
        pytest.skip("kicad-cli could not load the probe board")
    violations = json.loads(report.read_text())["violations"]
    # every pad here is one polygon to KiCad: the probe measures valid padstacks
    assert not [v for v in violations if v["type"] == "padstack_invalid"]
    out = []
    for v in violations:
        if v["type"] != "clearance":
            continue
        pad = next((i for i in v["items"] if i["description"].startswith("Pad")), None)
        via = next((i for i in v["items"] if i["description"].startswith("Via")), None)
        if pad is None or via is None:
            continue
        out.append((re.search(r"of (Q\d+)", pad["description"]).group(1),
                    via["pos"]["x"], via["pos"]["y"],
                    float(re.search(r"actual ([\d.]+) mm", v["description"]).group(1))))
    return out


def test_the_reading_agrees_with_kicad_drc(tmp_path):
    """Live re-measurement: every primitive kind x every case, through KiCad's
    DRC, against the product reader. Skips without kicad-cli.

    One board per primitive kind and a via-to-pad-only rule: KiCad stops
    reporting a violation type near 199 of them, so one big probe comes back
    with whole kinds missing. Every via/pad pair is accounted for: a measured
    gap, or silence where the ring is on the copper."""
    from kicad_mcp.cli import find_kicad_cli
    try:
        cli = find_kicad_cli()
    except (OSError, RuntimeError):
        pytest.skip("kicad-cli not found — the DRC oracle is unavailable")
    seen: dict[str, int] = {}
    understated = shorted = 0
    worst_over = worst_under = 0.0
    for kind in _PRIMS:
        footprints = [_footprint(f"Q{n}", (20 + 10 * n, 20), side, frot, pad_angle, kind)
                      for n, (side, frot, pad_angle) in enumerate(_CASES)]
        coppers = _copper(_board(footprints))
        unreported = {}
        for ref, copper in coppers.items():
            for radius, phase in ((1.25, 10), (1.7, 25)):
                for k in range(12):
                    t = math.radians(30 * k + phase)
                    unreported[round(copper.rect.cx + radius * math.cos(t), 4),
                               round(copper.rect.cy + radius * math.sin(t), 4)] = ref
        rows = _drc_via_pad_gaps(cli, tmp_path / kind, footprints,
                                 [_via(*at) for at in unreported])
        for ref, x, y, actual in rows:
            copper = coppers[ref]
            gap = copper.distance(x, y) - VIA_MM / 2
            unreported.pop((round(x, 4), round(y, 4)))
            assert gap <= actual + TOL_MM, (kind, ref, x, y)
            assert gap == pytest.approx(actual, abs=0.004), (kind, ref, x, y)
            worst_over = max(worst_over, gap - actual)
            worst_under = max(worst_under, actual - gap)
            understated += copper.rect.distance(x, y) - VIA_MM / 2 > actual + 0.05
        seen[kind] = len(rows)
        # A pair DRC says nothing about is a ring ON the copper — the SR-1324
        # blind spot (no ``clearance``, no ``shorting_items``), and the reason
        # this guard is geometric. The reading must call each one contact.
        for at, ref in unreported.items():
            assert coppers[ref].distance(*at) - VIA_MM / 2 <= TOL_MM, (kind, ref, at)
            assert coppers[ref].rect.distance(*at) - VIA_MM / 2 > 0.5, (kind, ref, at)
        shorted += len(unreported)
    assert min(seen.values()) >= 100, seen
    assert sum(seen.values()) + shorted == len(_PRIMS) * len(_CASES) * 24
    assert shorted <= 10, shorted                    # 5 when measured, all on the bezier
    assert understated > 400
    print(f"\nSR-3462 live: {sum(seen.values())} via/pad pairs; reading above DRC by at "
          f"most {worst_over:.5f} mm, below by at most {worst_under:.5f} mm; anchor "
          f"rectangle > DRC + 0.05 mm on {understated}; {shorted} rings on copper, "
          f"unreported by DRC")


# ---- the guard and the audit -------------------------------------------------

@pytest.mark.parametrize("key", [k for k in _MEASURED if k[0] != "anchorcircle"],
                         ids=lambda k: f"{k[0]}-{k[1]}-F{k[2]}-A{k[3]}")
def test_pad_guard_refuses_inside_kicads_gap_and_reports_it(tmp_path, key):
    """At a clearance just above DRC's measured gap the via is refused and the
    reported ``gap_mm`` is DRC's; just below it the via is kept. With the
    anchor rectangle the first was KEPT wherever the fourth column is larger."""
    kind, side, frot, pad_angle, at = key
    pcb = tmp_path / "guard.kicad_pcb"
    pcb.write_text(_board([_footprint("Q1", at, side, frot, pad_angle, kind)]))
    for vx, vy, actual, rect_gap in _MEASURED[key]:
        via = FixedVia(net="A", at_mm=(vx, vy))
        declined: list = []
        assert _pad_short_filter(pcb, [via], via_size_mm=VIA_MM,
                                 clearance_mm=actual + 0.01, declined=declined) == []
        assert declined[0]["conflicts"][0]["pad"] == "Q1.1"
        assert declined[0]["conflicts"][0]["gap_mm"] == pytest.approx(actual, abs=TOL_MM)
        assert _pad_short_filter(pcb, [via], via_size_mm=VIA_MM,
                                 clearance_mm=actual - 0.01) == [via]
        if rect_gap - actual > 0.02:
            # the anchor rectangle clears this via by more than the clearance
            # at which it is now refused
            assert rect_gap > actual + 0.01
        # its own net's pad is not an obstacle
        own = FixedVia(net="C", at_mm=(vx, vy))
        assert _pad_short_filter(pcb, [own], via_size_mm=VIA_MM,
                                 clearance_mm=actual + 0.01) == [own]


def _to_board(at, frot, pad_angle, u, v):
    """A point of the pad's own frame in board mm (the file's transform)."""
    a, t = math.radians(-frot), math.radians(-pad_angle)
    cx = at[0] + _PAD_AT[0] * math.cos(a) - _PAD_AT[1] * math.sin(a)
    cy = at[1] + _PAD_AT[0] * math.sin(a) + _PAD_AT[1] * math.cos(a)
    return (round(cx + u * math.cos(t) - v * math.sin(t), 6),
            round(cy + u * math.sin(t) + v * math.cos(t), 6))


@pytest.mark.parametrize("side, frot, pad_angle", _CASES)
def test_a_via_on_the_primitive_past_the_anchor_is_refused_and_audited(
        tmp_path, side, frot, pad_angle):
    """The triangle's tip is at (0.6, -0.2) in the pad frame — 0.45 mm past the
    anchor's edge. A via centred 0.1 mm inside the tip is ON the copper: the
    guard refuses it (it kept it: 0.2 mm clear of the anchor at 0.127 mm
    clearance) and the audit reports the short (it reported nothing). A via
    0.4 mm beyond the tip is clear by any reading."""
    at = (100, 100)
    fp = _footprint("Q1", at, side, frot, pad_angle, "poly")
    on = _to_board(at, frot, pad_angle, 0.5, -0.17)
    off = _to_board(at, frot, pad_angle, 1.15, -0.2)
    pcb = tmp_path / "tip.kicad_pcb"
    pcb.write_text(_board([fp, _NET_A_PAD], [_via(*on), _via(*off)]))
    copper = _copper(pcb.read_text())["Q1"]
    assert copper.rect.distance(*on) - VIA_MM / 2 == pytest.approx(0.2, abs=1e-6)
    assert copper.distance(*on) == 0.0
    declined: list = []
    v_on, v_off = FixedVia(net="A", at_mm=on), FixedVia(net="A", at_mm=off)
    kept = _pad_short_filter(pcb, [v_on, v_off], via_size_mm=VIA_MM,
                             clearance_mm=0.127, declined=declined)
    assert kept == [v_off]
    assert declined[0]["conflicts"] == [{"pad": "Q1.1", "net": "C", "gap_mm": -0.15}]
    assert via_pad_shorts(pcb) == [("Q1.1", "C", "A")]
    assert via_pad_shorts(pcb.read_text()) == [("Q1.1", "C", "A")]


def test_the_filter_and_the_audit_agree_round_a_custom_pad(tmp_path):
    """One rule, two callers (SR-1353), on every primitive kind."""
    for kind in _PRIMS:
        for side, frot, pad_angle in (("F", 0, 0), ("F", 45, 45), ("B", 270, 270)):
            fp = _footprint("Q1", (100, 100), side, frot, pad_angle, kind)
            cx, cy = _to_board((100, 100), frot, pad_angle, 0.0, 0.0)
            hits = 0
            for i in range(12):
                for dist in (0.35, 0.6, 0.9, 1.3):
                    t = math.radians(30 * i + 7)
                    at = (round(cx + dist * math.cos(t), 4),
                          round(cy + dist * math.sin(t), 4))
                    pcb = tmp_path / "agree.kicad_pcb"
                    pcb.write_text(_board([fp, _NET_A_PAD], [_via(*at)]))
                    kept = _pad_short_filter(pcb, [FixedVia(net="A", at_mm=at)],
                                             via_size_mm=VIA_MM, clearance_mm=0.0)
                    shorts = via_pad_shorts(pcb)
                    assert bool(kept) == (shorts == []), (kind, frot, at)
                    hits += bool(shorts)
            assert 0 < hits < 48, (kind, frot, hits)


# ---- the library part the issue measured -------------------------------------

_UDFN = "Package_DFN_QFN:UDFN-4-1EP_1x1mm_P0.65mm_EP0.48x0.48mm"

#: ``(layer, rotation, part at) -> (via, [(pad, DRC actual, anchor-rect gap)])``
#: — KiCad 10.0.0 on the board ``build_pcb`` writes, 0.3 mm via. Corner pads 1-4
#: are ``smd custom``: anchor (size 0.22 0.25) plus a ``gr_poly``.
_UDFN_MEASURED = {
    ("F.Cu", 90, (62, 48)): ((61.6205, 47.9174), [("4", 0.0174, 0.1974),
                                                  ("1", 0.1219, 0.3626)]),
    ("F.Cu", 270, (90, 48)): ((90.5891, 47.9736), [("1", 0.0572, 0.2769),
                                                   ("4", 0.1594, 0.3271)]),
    ("F.Cu", 45, (104, 48)): ((103.7286, 47.4254), [("4", 0.0024, 0.1116)]),
    # The three back-side rows were re-measured for SR-3506 on the same vias:
    # a back-side footprint is now stored the way KiCad's flip stores it (local
    # y and pad angles negated), so other corner pads sit under them. Before:
    # ("2", 0.012, 0.1634) / ("1", 0.1596, 0.3148), ("4", 0.2759, 0.4219) /
    # ("1", 0.0506, 0.1086).
    ("B.Cu", 0, (34, 90)): ((33.8834, 90.288), [("1", 0.0094, 0.1634)]),
    ("B.Cu", 270, (76, 90)): ((76.7372, 89.9355), [("2", 0.1919, 0.3148),
                                                   ("3", 0.2759, 0.4219)]),
    ("B.Cu", 45, (90, 90)): ((89.3513, 89.7286), [("2", 0.0506, 0.1086)]),
}


@pytest.mark.parametrize("key", list(_UDFN_MEASURED),
                         ids=lambda k: f"{k[0]}-{k[1]}")
def test_pad_guard_on_the_udfn4_corner_pads_as_build_pcb_writes_them(tmp_path, key):
    """The issue's part through the emitter, front and back: the via KiCad puts
    0.002 to 0.16 mm from a corner pad's drawn copper was KEPT at the 0.1 mm
    clearance (the anchor rectangle read 0.11 to 0.31 mm) and is now refused,
    with DRC's gap."""
    from silkroute.core import sexpr
    from silkroute.core.pad_copper import iter_file_pad_copper

    from kicad_mcp.authoring.pcb.board_emit import build_pcb
    from kicad_mcp.authoring.pcb.spec_parse import parse_spec

    layer, rot, at = key
    part = {"ref": "U1", "value": "x", "footprint": _UDFN, "pcb_at_mm": list(at),
            "pcb_rotation_deg": float(rot)}
    if layer == "B.Cu":
        part["layer"] = layer
    spec = {"board": {"layers": 2, "size_mm": [130, 110]}, "parts": [part],
            "nets": [{"name": f"N{p}", "nodes": [["U1", p]]} for p in "12345"]}
    try:
        parse_spec(spec)
    except Exception as e:                    # KiCad footprint libraries not installed
        pytest.skip(f"library footprints not resolvable here: {e}")
    pcb = tmp_path / "udfn.kicad_pcb"
    build_pcb(spec, pcb, place_board=False)

    coppers = {str(pad[1]).strip('"'): c
               for _fp, pad, c in iter_file_pad_copper(sexpr.load(pcb))}
    assert sum(c.is_custom for c in coppers.values()) == 4

    (vx, vy), rows = _UDFN_MEASURED[key]
    via = FixedVia(net="A", at_mm=(vx, vy))
    declined: list = []
    worst = min(actual for _pad, actual, _rect in rows)
    clearance = max(0.1, worst + 0.01)
    assert all(rect_gap > clearance for _pad, _actual, rect_gap in rows)   # was kept
    assert _pad_short_filter(pcb, [via], via_size_mm=VIA_MM, clearance_mm=clearance,
                             declined=declined) == []
    gaps = {c["pad"]: c["gap_mm"] for c in declined[0]["conflicts"]}
    for pad, actual, rect_gap in rows:
        copper = coppers[pad]
        assert copper.distance(vx, vy) - VIA_MM / 2 == pytest.approx(actual, abs=2e-4)
        assert copper.rect.distance(vx, vy) - VIA_MM / 2 == pytest.approx(rect_gap, abs=2e-4)
        if actual <= clearance:
            assert gaps[f"U1.{pad}"] == pytest.approx(actual, abs=2e-4)
    # nothing is refused that DRC clears: just under the measured gap it is kept
    if worst > 0.02:
        assert _pad_short_filter(pcb, [via], via_size_mm=VIA_MM,
                                 clearance_mm=worst - 0.01) == [via]


def test_the_guard_and_audit_iterate_pad_copper_not_the_bare_rectangle():
    """So the rectangle-only iterator does not come back into either caller."""
    from tests.util.product_tree import product_files
    files = product_files()
    for rel in ("authoring/recipes/hot_loop_drc.py", "authoring/pcb/via_pad_shorts.py"):
        (path,) = [p for r, p in files.items() if str(r).endswith(rel)]
        text = path.read_text()
        assert "iter_file_pad_copper" in text, rel
        assert "iter_file_pad_rects" not in text, rel
