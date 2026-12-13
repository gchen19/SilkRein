"""SR-2450 — every power glyph's keep-out box sits on the side KiCad draws it.

``label_geometry.is_rail_glyph`` classed a ``-``-prefixed name with the GND
triangles ("KiCad draws negative-rail arrows downward"). It does not: KiCad
10's stock ``-12V`` is

    (xy 0 0) (xy 0 1.27) (xy 0.762 1.27) (xy 0 2.54) (xy -0.762 1.27) (xy 0 1.27)

— the ``+12V`` arrow with a closed head, pointing toward lib +Y, UP at rot 0.
So ``bboxes_for_power_symbol_rotations("-12V", …, lib_id="power:-12V")[0]``
reserved the body and the Value text BELOW the anchor while the arrow was
drawn ABOVE it, and ``rotation_for_outward`` (same table) emitted rot 0 on a
pin facing down: the arrow was drawn back up the pin's own wire, the name
hung below it in a box nobody had reserved for an arrow.

The oracle here is KiCad itself, as SR-1954's census was for GND / rail /
PWR_FLAG: one instance of every stock ``power:`` glyph the emitter can draw
(the :data:`POWER_SYMBOLS` aliases, :data:`STOCK_POWER_NAMES` behind
``STOCK_RAIL_GLYPHS``, ``PWR_FLAG``) at each of the four rotations, exported
with ``kicad-cli sch export svg``; the drawn strokes must lie inside the rot's
box and the drawn Value text must be centred in it. Skips — never passes —
when kicad-cli or the stock ``power`` library is missing.
"""
from __future__ import annotations

import re
import subprocess

import pytest

from kicad_mcp.authoring.sch.label_geometry import (
    bboxes_for_power_symbol_rotations,
    is_rail_glyph,
)
from kicad_mcp.authoring.sch.power_glyph_ink import _is_ground
from kicad_mcp.authoring.sch.power_symbols import (
    POWER_SYMBOLS,
    STOCK_POWER_NAMES,
    emit_power_symbol,
)
from kicad_mcp.authoring.sch_gd.occupancy import rotation_for_outward

_ROTS = (0, 90, 180, 270)
_PITCH_MM = 15.24
_COLS = 16
#: Graphic ink is attributed to the instance whose anchor it is nearest; the
#: biggest stock glyph (Earth_Protective) reaches ~3.6 mm from its anchor.
_ATTRIB_MM = 6.0
#: KiCad strokes the outline with a 0.1524 mm default pen: half of it may lie
#: past the box edge the outline itself touches.
_PEN_TOL_MM = 0.1

_NEGATIVE = sorted(n for n in STOCK_POWER_NAMES if n.startswith("-"))


def _lib_ids() -> list[str]:
    names = set(POWER_SYMBOLS.values())
    names.update(f"power:{n}" for n in STOCK_POWER_NAMES)
    names.add("power:PWR_FLAG")
    return sorted(names)


# --- the table (no KiCad needed) --------------------------------------------

@pytest.mark.parametrize("name", _NEGATIVE)
def test_negative_rails_are_arrows(name):
    """Every stock negative rail is drawn as an up-arrow at rot 0."""
    assert is_rail_glyph(f"power:{name}")
    bb = bboxes_for_power_symbol_rotations(name, (100.0, 100.0), lib_id=f"power:{name}")[0]
    assert bb[1] < 100.0 and abs(bb[3] - 100.0) < 1e-9, (name, bb)


@pytest.mark.parametrize("name", ["VSS", "VEE", "VSSA"])
def test_vss_vee_are_arrows_in_both_tables(name):
    """The stock VSS / VEE / VSSA are the open up-arrow: rail-classed by the
    keep-out table AND by SR-2155's ink model (which had them as triangles)."""
    assert is_rail_glyph(f"power:{name}")
    assert not _is_ground(f"power:{name}")


def test_a_down_facing_negative_rail_is_emitted_at_180():
    """The emitter's rotation pick follows the table: a ``-12V`` hanging below
    a pin that faces down is an arrow turned 180°, its box below the anchor —
    on main it was rot 0, drawn up the pin's own wire."""
    rot = rotation_for_outward("-12V", (0.0, 1.0))
    assert rot == 180
    bb = bboxes_for_power_symbol_rotations("-12V", (100.0, 100.0), lib_id="power:-12V")[rot]
    assert abs(bb[1] - 100.0) < 1e-9 and bb[3] > 100.0, bb
    # and the conventional cases are untouched
    assert rotation_for_outward("+12V", (0.0, -1.0)) == 0
    assert rotation_for_outward("GND", (0.0, 1.0)) == 0


# --- the oracle: KiCad's own drawing ----------------------------------------

def _sheet(lib_blocks: list[str], body: list[str]) -> str:
    return (
        "(kicad_sch\n\t(version 20250114)\n\t(generator \"test_2450\")\n"
        "\t(generator_version \"0.1\")\n"
        "\t(uuid \"aaaaaaaa-0000-0000-0000-000000002450\")\n"
        "\t(paper \"A0\")\n"
        "\t(lib_symbols\n" + "\n".join(lib_blocks) + "\n\t)\n"
        + "\n".join(body) + "\n"
        "\t(sheet_instances (path \"/\" (page \"1\")))\n)\n")


def _graphic_points(doc: str) -> list[tuple[float, float]]:
    """Every vertex KiCad drew outside a stroked-text group, in sheet mm."""
    doc = re.sub(r'<g class="stroked-text">.*?</g>', "", doc, flags=re.DOTALL)
    pts = []
    for d in re.findall(r'<path\b[^>]*?\bd="([^"]*)"', doc, flags=re.DOTALL):
        nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", d)]
        pts.extend(zip(nums[0::2], nums[1::2], strict=False))
    for m in re.finditer(r'<circle\b[^>]*?cx="([-\d.]+)"[^>]*?cy="([-\d.]+)"[^>]*?r="([\d.]+)"',
                         doc):
        cx, cy, r = (float(v) for v in m.groups())
        pts.extend([(cx - r, cy), (cx + r, cy), (cx, cy - r), (cx, cy + r)])
    return pts


def _text_ink(doc: str) -> dict[str, list[tuple[float, float, float, float]]]:
    out: dict[str, list] = {}
    for m in re.finditer(r'<g class="stroked-text"><desc>([^<]*)</desc>(.*?)</g>',
                         doc, re.DOTALL):
        nums = [float(v) for v in re.findall(
            r"-?\d+(?:\.\d+)?", " ".join(re.findall(r'd="([^"]*)"', m.group(2))))]
        if nums:
            out.setdefault(m.group(1), []).append(
                (min(nums[0::2]), min(nums[1::2]), max(nums[0::2]), max(nums[1::2])))
    return out


@pytest.fixture(scope="module")
def census(tmp_path_factory):
    from kicad_mcp.authoring.symbol_lib import extract_symbol_block
    from kicad_mcp.cli import find_kicad_cli

    cli = find_kicad_cli()
    if cli is None:
        pytest.skip("kicad-cli not found — the ink oracle is unavailable")
    try:
        libs = {lib: extract_symbol_block(lib) for lib in _lib_ids()}
    except Exception as exc:  # any lookup failure means no oracle
        pytest.skip(f"stock power library unavailable: {exc}")

    cases, body = [], []
    for n, (lib, rot) in enumerate((lib, rot) for lib in sorted(libs) for rot in _ROTS):
        at = (20.32 + (n % _COLS) * _PITCH_MM, 20.32 + (n // _COLS) * _PITCH_MM)
        name = lib.split(":", 1)[1]
        body.append(emit_power_symbol(
            lib, name, at, rot, f"00000000-0000-0000-0000-{n:012d}",
            "aaaaaaaa-0000-0000-0000-000000002450", f"c2450/{n}"))
        cases.append((lib, name, rot, at))

    out = tmp_path_factory.mktemp("glyph2450")
    sch = out / "glyphs.kicad_sch"
    sch.write_text(_sheet(list(libs.values()), body))
    r = subprocess.run([str(cli), "sch", "export", "svg", "--no-background-color",
                        "-o", str(out), str(sch)],
                       capture_output=True, text=True, timeout=300, check=False)
    svg = out / "glyphs.svg"
    if r.returncode != 0 or not svg.exists():
        pytest.skip(f"kicad-cli could not render the census: {r.stderr[-300:]}")
    doc = svg.read_text()
    return cases, _graphic_points(doc), _text_ink(doc)


def _inside(pt, bb, tol) -> bool:
    return bb[0] - tol <= pt[0] <= bb[2] + tol and bb[1] - tol <= pt[1] <= bb[3] + tol


def test_every_glyph_is_drawn_inside_its_box(census):
    """The drawn strokes of every stock glyph, at every rotation, lie inside
    the box the placers and the scorer reserve for that rotation."""
    cases, pts, _ = census
    anchors = [c[3] for c in cases]
    owned: dict[int, list] = {}
    for p in pts:
        best = min(range(len(anchors)),
                   key=lambda i: (p[0] - anchors[i][0]) ** 2 + (p[1] - anchors[i][1]) ** 2)
        ax, ay = anchors[best]
        if abs(p[0] - ax) <= _ATTRIB_MM and abs(p[1] - ay) <= _ATTRIB_MM:
            owned.setdefault(best, []).append(p)
    bad = []
    for i, (lib, name, rot, at) in enumerate(cases):
        ink = owned.get(i)
        assert ink, f"{lib} rot {rot}: no ink drawn near {at}"
        bb = bboxes_for_power_symbol_rotations(name, at, lib_id=lib)[rot]
        out = [p for p in ink if not _inside(p, bb, _PEN_TOL_MM)]
        if out:
            worst = max(out, key=lambda p: max(bb[0] - p[0], p[0] - bb[2],
                                               bb[1] - p[1], p[1] - bb[3]))
            bad.append(f"{lib} rot {rot}: box {tuple(round(v, 2) for v in bb)} "
                       f"misses ink at {tuple(round(v, 2) for v in worst)}")
    assert not bad, f"{len(bad)} glyph/rotation(s) drawn outside the box:\n" + "\n".join(bad)


def test_every_visible_value_is_centred_in_its_box(census):
    """The drawn Value text (rails and negative rails show it) is centred
    inside the reserved box: the name hangs off the arrow tip the box models,
    not off the other side of the anchor."""
    cases, _, texts = census
    bad = []
    for lib, name, rot, at in cases:
        boxes = texts.get(name)
        if not boxes:
            continue                       # hidden (GND, PWR_FLAG)
        bb = bboxes_for_power_symbol_rotations(name, at, lib_id=lib)[rot]
        mine = min(boxes, key=lambda b: abs((b[0] + b[2]) / 2 - at[0])
                   + abs((b[1] + b[3]) / 2 - at[1]))
        c = ((mine[0] + mine[2]) / 2, (mine[1] + mine[3]) / 2)
        if not _inside(c, bb, 0.0):
            bad.append(f"{lib} rot {rot}: text centre {tuple(round(v, 2) for v in c)} "
                       f"outside {tuple(round(v, 2) for v in bb)}")
    assert not bad, "\n".join(bad)
