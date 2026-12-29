"""SR-3506 — a part on the back is emitted the way KiCad's flip stores it.

A ``"layer": "B.Cu"`` part kept the front-side footprint-local offsets. KiCad
reads a board file as written on either side, so that copper was the land
pattern seen *through* the board — pads 1, 2, 3 … running clockwise from the
side the part is mounted on, where every package numbers its pins
counter-clockwise. A chiral package could not be soldered on with its pins on
their nets, and DRC and the netlist comparison both passed.

Three things are pinned here, each against something that is not our own
reader of our own file:

* **chirality** — the winding of pads 1, 2, 3 … as seen from the mount side;
* **KiCad's flip** — ``fixtures/backside_flip_3506/kicad_flipped.kicad_pcb``
  is what KiCad 10's ``FOOTPRINT::Flip`` made of ``front.kicad_pcb``
  (``make_reference.py``, run under KiCad's own Python). A back-side emission
  must have the same pads AND the same graphics;
* **file / model agreement** — where the circuit model says a back-side pad,
  courtyard and body are is where the file puts them.

The file is read here by a 15-line s-expression reader of its own
(:func:`_parse`), with the one rule KiCad's Gerber plot confirms on both
sides: ``world = footprint_at + R(-rot)·local``.
"""
from __future__ import annotations

import math
import re
import shutil
from pathlib import Path

import pytest
from silkrein.parts.authoring.pcb import back_side
from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn import _parse_graphic_polys, _parse_pads
from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, build_pcb, parse_spec

FIXTURE = Path(__file__).parent / "fixtures" / "backside_flip_3506"
CHIRAL = "Flip3506:Chiral"
STOCK_SOT = "Package_TO_SOT_SMD:SOT-23-6"
STOCK_SOIC = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"

# (footprint, rotation the BACK-side part is stored at). Catalog families and
# the hand-written library footprint only: nothing here needs KiCad installed.
ROWS = [
    ("SOT-23-6", 0), ("SOT-23-6", 90), ("SOT-23-6", 180), ("SOT-23-6", 270),
    ("SOIC-8", 0), ("SOIC-8", 90), ("SOT-223", 180), ("QFN-16", 270),
    ("SOT-23-5", 90), ("LFCSP-19_LT7826", 0), ("0603", 90),
    (CHIRAL, 0), (CHIRAL, 90), (CHIRAL, 180), (CHIRAL, 270),
]


@pytest.fixture(autouse=True)
def _own_library(monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(FIXTURE / "lib"))


def _installed(fp_id: str) -> bool:
    return lf.resolve_library_footprint_path(fp_id)[0] is not None


needs_stock = pytest.mark.skipif(
    not (_installed(STOCK_SOT) and _installed(STOCK_SOIC)),
    reason="KiCad Package_TO_SOT_SMD / Package_SO not installed")


def _spec(side: str, rows=ROWS) -> dict:
    """``back``: each row on B.Cu at its rotation. ``front``: the same parts on
    F.Cu at ``180 - rotation`` — the pose KiCad's left-right flip turns into
    the back one."""
    parts = []
    for i, (fp, rot) in enumerate(rows):
        parts.append({
            "ref": f"U{i + 1}", "value": "X", "footprint": fp,
            "layer": "B.Cu" if side == "back" else "F.Cu",
            "at_mm": [30 + (i % 5) * 20, 30 + (i // 5) * 20],
            "rotation_deg": rot if side == "back" else (180 - rot) % 360,
        })
    return {"parts": parts, "nets": []}


def _build(tmp_path, side: str, rows=ROWS) -> Path:
    out = tmp_path / f"{side}.kicad_pcb"
    build_pcb(_spec(side, rows), out, place_board=False, center_on_page=False)
    return out


def write_front_board() -> None:
    """Rewrite ``front.kicad_pcb`` (then run ``make_reference.py``). Call with
    ``KICAD_FOOTPRINT_DIR`` pointing at the fixture's ``lib``."""
    build_pcb(_spec("front"), FIXTURE / "front.kicad_pcb",
              place_board=False, center_on_page=False)


# --- an independent reading of a board file --------------------------------

_TOKEN = re.compile(r'\(|\)|"(?:\\.|[^"\\])*"|[^\s()]+')


def _parse(text: str):
    stack: list[list] = [[]]
    for m in _TOKEN.finditer(text):
        t = m.group(0)
        if t == "(":
            stack.append([])
        elif t == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(t[1:-1] if t.startswith('"') else t)
    return stack[0][0]


def _kids(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def _kid(node, name):
    found = _kids(node, name)
    return found[0] if found else None


def _r(v) -> float:
    return round(float(v), 4) + 0.0


def _footprints(path: Path) -> dict[str, list]:
    out = {}
    for fp in _kids(_parse(path.read_text()), "footprint"):
        ref = next(p[2] for p in _kids(fp, "property") if p[1] == "Reference")
        out[ref] = fp
    return out


def _pose(fp) -> tuple[float, float, float]:
    at = _kid(fp, "at")
    return float(at[1]), float(at[2]), float(at[3]) if len(at) > 3 else 0.0


def _world(fp, x: float, y: float) -> tuple[float, float]:
    fx, fy, rot = _pose(fp)
    a = math.radians(rot)
    c, s = math.cos(a), math.sin(a)
    return fx + x * c + y * s, fy - x * s + y * c


def _pad_apertures(fp) -> dict[str, list[tuple[float, float]]]:
    """Pad number → world centre of each aperture carrying it (a SOT-223's
    tab is a second pad "2")."""
    out: dict[str, list[tuple[float, float]]] = {}
    for pad in _kids(fp, "pad"):
        at = _kid(pad, "at")
        out.setdefault(pad[1], []).append(_world(fp, float(at[1]), float(at[2])))
    return out


def _pad_centres(fp) -> dict[str, tuple[float, float]]:
    """Pad number → world centre of its first aperture."""
    return {num: centres[0] for num, centres in _pad_apertures(fp).items()}


def _winding_from_front(fp) -> int:
    """+1 when pads 1, 2, 3 … run counter-clockwise as drawn (front view),
    -1 clockwise, 0 for pads in a line."""
    cs = _pad_centres(fp)
    pts = [cs[k] for k in sorted((k for k in cs if k.isdigit()), key=int)]
    area = sum(pts[i][0] * pts[(i + 1) % len(pts)][1]
               - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))
    if abs(area) < 1e-6:
        return 0
    return -1 if area > 0 else 1        # y-down: positive shoelace is clockwise


def _cyclic(pts: list) -> tuple:
    """A closed outline from a canonical vertex, in a canonical direction."""
    best = None
    for seq in (pts, pts[::-1]):
        for k in range(len(seq)):
            cand = tuple(seq[k:] + seq[:k])
            if best is None or cand < best:
                best = cand
    return best


def _xy(node) -> tuple[float, float]:
    return (_r(node[1]), _r(node[2]))


def _pad_shape(pad) -> tuple:
    at = _kid(pad, "at")
    drill = _kid(pad, "drill")
    offset = _kid(drill, "offset") if drill else None
    delta = _kid(pad, "rect_delta")
    chamfer = _kid(pad, "chamfer")
    prims = _kid(pad, "primitives")
    polys = sorted(_cyclic([_xy(p) for p in _kids(_kid(g, "pts"), "xy")])
                   for g in _kids(prims, "gr_poly")) if prims else []
    return (
        pad[1], pad[2], pad[3], _xy(at),
        (float(at[3]) if len(at) > 3 else 0.0) % 360.0,
        tuple(_r(v) for v in _kid(pad, "size")[1:3]),
        tuple(sorted(_kid(pad, "layers")[1:])),
        tuple(_r(v) for v in delta[1:3]) if delta else (0.0, 0.0),
        tuple(sorted(chamfer[1:])) if chamfer else (),
        _xy(offset) if offset else (0.0, 0.0),
        tuple(polys),
    )


def _rect_corners(g) -> list:
    (x0, y0), (x1, y1) = _xy(_kid(g, "start")), _xy(_kid(g, "end"))
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _circle(g) -> tuple:
    c, e = _xy(_kid(g, "center")), _xy(_kid(g, "end"))
    return (c, _r(math.dist(c, e)))


def _graphics(fp) -> list[tuple]:
    """Every drawn graphic, so that the same shape reads the same whichever
    way round its points are listed (KiCad saves a flipped ``fp_rect`` from its
    other corner, and may save it as a four-point ``fp_poly``)."""
    def lay(g):
        return _kid(g, "layer")[1]

    def ends(g):
        return tuple(sorted((_xy(_kid(g, "start")), _xy(_kid(g, "end")))))

    return sorted(
        [("line", lay(g), ends(g)) for g in _kids(fp, "fp_line")]
        + [("poly", lay(g), _cyclic(_rect_corners(g))) for g in _kids(fp, "fp_rect")]
        + [("poly", lay(g), _cyclic([_xy(p) for p in _kids(_kid(g, "pts"), "xy")]))
           for g in _kids(fp, "fp_poly")]
        + [("arc", lay(g), _xy(_kid(g, "mid")), ends(g)) for g in _kids(fp, "fp_arc")]
        + [("circle", lay(g), *_circle(g)) for g in _kids(fp, "fp_circle")])


def _texts(fp) -> list[tuple]:
    """Where each visible text is anchored, on which layer, mirrored or not."""
    out = []
    for g in _kids(fp, "fp_text") + _kids(fp, "property"):
        name = g[2] if g[0] == "fp_text" else g[1]
        if g[0] == "property" and name not in ("Reference", "Value"):
            continue                    # fields KiCad adds on save
        effects = _kid(g, "effects")
        justify = _kid(effects, "justify") if effects else None
        out.append((g[0], name, _kid(g, "layer")[1], _xy(_kid(g, "at")),
                    bool(justify and "mirror" in justify[1:])))
    return sorted(out)


# --- chirality --------------------------------------------------------------


def _assert_counter_clockwise_from_mount_side(path: Path, n: int) -> None:
    fps = _footprints(path)
    assert len(fps) == n
    for ref, fp in fps.items():
        back = _kid(fp, "layer")[1].startswith("B.")
        # Seen from the back the board is mirrored, so a winding flips sign.
        seen = -_winding_from_front(fp) if back else _winding_from_front(fp)
        assert seen == 1, (
            f"{ref} ({fp[1]}, {_kid(fp, 'layer')[1]}, rot {_pose(fp)[2]:g}): pads "
            f"1, 2, 3 … run clockwise seen from the side the part is mounted on")


@pytest.mark.parametrize("fp_id", ["SOT-23-6", "SOIC-8", "QFN-16", "SOT-23-5", CHIRAL])
def test_pins_run_counter_clockwise_from_the_mount_side(tmp_path, fp_id):
    """Every package numbers its pins counter-clockwise seen from above the
    part. That has to hold for the land pattern on whichever side it is on."""
    rows = [(fp_id, rot) for rot in (0, 90, 180, 270)]
    spec = _spec("back", rows)
    front = [dict(p, ref=f"F{i}", layer="F.Cu", at_mm=[p["at_mm"][0], p["at_mm"][1] + 40])
             for i, p in enumerate(spec["parts"])]
    spec["parts"] += front
    out = tmp_path / "b.kicad_pcb"
    build_pcb(spec, out, place_board=False, center_on_page=False)
    _assert_counter_clockwise_from_mount_side(out, 8)


@needs_stock
@pytest.mark.parametrize("fp_id", [STOCK_SOT, STOCK_SOIC])
def test_stock_library_pins_run_counter_clockwise_from_the_mount_side(
        tmp_path, monkeypatch, fp_id):
    monkeypatch.delenv("KICAD_FOOTPRINT_DIR")
    rows = [(fp_id, rot) for rot in (0, 90, 180, 270)]
    out = tmp_path / "b.kicad_pcb"
    build_pcb(_spec("back", rows), out, place_board=False, center_on_page=False)
    _assert_counter_clockwise_from_mount_side(out, 4)


def test_kicad_drawn_board_has_the_same_handedness():
    """The rule the tests above hold our emission to, on a board drawn in
    KiCad: solar_charger has chiral parts on both sides."""
    board = Path(__file__).parents[2] / "solar_charger" / "solar_charger.kicad_pcb"
    seen = {"F": 0, "B": 0}
    for fp in _kids(_parse(board.read_text()), "footprint"):
        nums = {p[1] for p in _kids(fp, "pad") if p[1].isdigit()}
        if len(nums) < 3:
            continue
        side = _kid(fp, "layer")[1][0]
        winding = _winding_from_front(fp)
        if winding == 0:
            continue                    # a single-row connector
        assert (winding if side == "F" else -winding) == 1, fp[1]
        seen[side] += 1
    assert seen["F"] >= 3 and seen["B"] >= 3, seen


# --- KiCad's own flip -------------------------------------------------------


def test_the_reference_is_kicads_flip_of_what_the_emitter_writes_on_the_front(tmp_path):
    """``kicad_flipped.kicad_pcb`` was made from ``front.kicad_pcb``. If the
    front-side emission moves, the reference no longer describes it: rewrite
    both (``write_front_board``, then ``make_reference.py``)."""
    now = _footprints(_build(tmp_path, "front"))
    stored = _footprints(FIXTURE / "front.kicad_pcb")
    assert set(now) == set(stored)
    for ref in now:
        assert [_pad_shape(p) for p in _kids(now[ref], "pad")] == \
               [_pad_shape(p) for p in _kids(stored[ref], "pad")], ref
        assert _graphics(now[ref]) == _graphics(stored[ref]), ref
        assert _pose(now[ref]) == _pose(stored[ref]), ref


def test_back_side_footprints_match_kicads_flip_pads_and_graphics(tmp_path):
    ours = _footprints(_build(tmp_path, "back"))
    kicad = _footprints(FIXTURE / "kicad_flipped.kicad_pcb")
    assert set(ours) == set(kicad) and len(ours) == len(ROWS)
    for i, (fp_id, rot) in enumerate(ROWS):
        ref = f"U{i + 1}"
        a, b = ours[ref], kicad[ref]
        assert _kid(a, "layer")[1] == _kid(b, "layer")[1] == "B.Cu", ref
        fx, fy, frot = _pose(a)
        kx, ky, krot = _pose(b)
        assert (fx, fy) == (kx, ky) and (frot - krot) % 360 == 0 and frot % 360 == rot, ref
        assert sorted(_pad_shape(p) for p in _kids(a, "pad")) == \
               sorted(_pad_shape(p) for p in _kids(b, "pad")), f"{ref} {fp_id}: pads"
        assert _graphics(a) == _graphics(b), f"{ref} {fp_id}: graphics"
        if fp_id == CHIRAL:
            # A library footprint's texts are the library's: they follow the
            # flip. (A catalog footprint's designators are the emitter's own
            # and stay at the offset ``silk_labels`` models.)
            assert _texts(a) == _texts(b), f"{ref}: text anchors"


def test_the_reference_is_not_its_own_mirror_image():
    """Guard on the fixture: were the footprints symmetric, an un-flipped
    emission would pass the comparison above."""
    front = _footprints(FIXTURE / "front.kicad_pcb")
    back = _footprints(FIXTURE / "kicad_flipped.kicad_pcb")
    moved = [ref for ref in front
             if sorted((p[1], _pad_shape(p)[3]) for p in _kids(front[ref], "pad"))
             != sorted((p[1], _pad_shape(p)[3]) for p in _kids(back[ref], "pad"))]
    assert len(moved) == len(ROWS) - 1, moved      # every pad map but the 0603's


# --- the file and the in-memory model agree ---------------------------------


def _close(a, b, tol=1e-6) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def test_model_pad_positions_are_where_the_file_puts_them(tmp_path):
    out = _build(tmp_path, "back")
    fps = _footprints(out)
    circuit = parse_spec(_spec("back"))
    read = _parse_pads(sexpr.load(out))
    for part in circuit.parts:
        fp = fps[part.ref]
        fx, fy, rot = _pose(fp)
        file_pads = _pad_apertures(fp)
        model = geom.pad_world_positions(part, at=(fx, fy), rot_deg=rot)
        assert set(model) == set(file_pads), part.ref
        for num, centre in model.items():
            assert any(_close(centre, c, 1e-4) for c in file_pads[num]), (
                part.ref, num, centre, file_pads[num])
            # … and the board reader the analyses use says the same.
            assert any(_close(read[(part.ref, num)].world_at, c, 1e-4)
                       for c in file_pads[num]), (part.ref, num)


def test_model_pad_boxes_are_the_files_pad_boxes_angle_included(tmp_path):
    """SR-3460 meets SR-3506: the stitcher's pad box (catalog size turned by the
    footprint rotation plus the entry's ``pad_angles``) against the box of the
    pad as the file stores it (``pad_rect_of``: the pad's own absolute angle).
    The chiral footprint has a pad at 30°. (An axis-aligned box cannot tell an
    angle from its negative, so this pins the centre and the turned extent on
    both sides, not the sign of the back-side angle — the KiCad-flip reference
    above pins that.)

    Pad 11 has a drill ``(offset 0.3 0.15)``: ``pad_rect_of`` is the box of its
    COPPER, which sits that offset away from the pad's position (SR-3503, KiCad's
    DRC agrees), and since SR-3531 the catalog model carries the offset, so the
    stitcher's box is that box too — on either side, at every rotation.

    Pad 8 is a trapezoid (``rect_delta 0 0.3``): both readers give the box that
    holds its wide side (SR-3531 item 2), so it is compared like the rest. Only
    the custom pad 10 is left out — its copper is its primitives."""
    from silkrein.core.analysis.pdn_parse import pad_rect_of

    from kicad_mcp.authoring.pcb.stitching import _circuit_pad_boxes
    rows = [(CHIRAL, rot) for rot in (0, 90, 180, 270)]
    for side in ("back", "front"):
        out = _build(tmp_path, side, rows)
        read = _parse_pads(sexpr.load(out))
        circuit = parse_spec(_spec(side, rows))
        boxes = {name: box for *box, _net, name in _circuit_pad_boxes(circuit)}
        checked = 0
        for (ref, num), pad in read.items():
            if num == "10":
                continue        # a custom pad is not its (size w h) box
            assert _close(boxes[f"{ref}.{num}"], pad_rect_of(pad).aabb(), 1e-4), (side, ref, num)
            checked += 1
        assert checked == 4 * 10


def _file_courtyard_world(fp) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for g in _kids(fp, "fp_rect") + _kids(fp, "fp_line"):
        if not _kid(g, "layer")[1].endswith(".CrtYd"):
            continue
        for end in ("start", "end"):
            node = _kid(g, end)
            xs.append(float(node[1]))
            ys.append(float(node[2]))
    corners = [_world(fp, x, y) for x in (min(xs), max(xs)) for y in (min(ys), max(ys))]
    return (min(c[0] for c in corners), min(c[1] for c in corners),
            max(c[0] for c in corners), max(c[1] for c in corners))


def test_model_courtyard_and_body_are_where_the_file_puts_them(tmp_path):
    out = _build(tmp_path, "back")
    fps = _footprints(out)
    circuit = parse_spec(_spec("back"))
    offset_bodies = 0
    for part in circuit.parts:
        fp = fps[part.ref]
        fx, fy, rot = _pose(fp)
        assert _kid(_kids(fp, "fp_rect")[0], "layer")[1].startswith("B."), part.ref
        drawn = _file_courtyard_world(fp)
        rects = geom.library_courtyard_rects(part, rot)
        assert rects is not None and len(rects) == 1, part.ref
        x0, y0, x1, y1 = rects[0]
        assert _close((fx + x0, fy + y0, fx + x1, fy + y1), drawn, 1e-4), part.ref
        centre = geom.body_centre_world(part, at=(fx, fy), rot_deg=rot)
        want = ((drawn[0] + drawn[2]) / 2, (drawn[1] + drawn[3]) / 2)
        assert _close(centre, want, 2e-3), (part.ref, centre, want)
        offset_bodies += math.dist(want, (fx, fy)) > 0.05
    assert offset_bodies >= 4       # the chiral footprint's courtyard is off-centre


def test_copper_graphics_reader_does_not_mirror_a_second_time(tmp_path):
    """``_parse_graphic_polys`` negated a back-side footprint's local ``y`` on
    top of the mirror already in the file: a back-side antenna's radiator read
    5 mm from where KiCad plots it."""
    out = _build(tmp_path, "back", [(CHIRAL, 90)])
    fp = _footprints(out)["U1"]
    poly = next(g for g in _kids(fp, "fp_poly") if _kid(g, "layer")[1] == "B.Fab")
    want = [_world(fp, float(p[1]), float(p[2])) for p in _kids(_kid(poly, "pts"), "xy")]
    got = [g for g in _parse_graphic_polys(sexpr.load(out), [], layers=["B.Fab"])
           if g.source == "fp_poly"]
    # it is not filled, so it comes as one stroke per side (#1069)
    assert {len(g.outline) for g in got} == {2}
    assert all(_close(g.outline[0], b, 1e-6) for g, b in zip(got, want, strict=True))


# --- the two entry points ---------------------------------------------------


class _Part:
    def __init__(self, footprint, layer):
        self.ref, self.footprint, self.layer = "U1", footprint, layer


def test_catalog_entry_is_the_stored_frame_on_the_back_and_untouched_on_the_front():
    front = catalog_entry(_Part("SOT-23-6", "F.Cu"))
    assert front is FOOTPRINT_CATALOG["SOT-23-6"]
    back = catalog_entry(_Part("SOT-23-6", "B.Cu"))
    assert back is not front and back is catalog_entry(_Part("SOT-23-6", "B.Cu"))
    assert [(n, (x, -y), s) for n, (x, y), s in front["pads"]] == \
           [(n, (x, y), s) for n, (x, y), s in back["pads"]]
    assert any(y for _n, (_x, y), _s in back["pads"])
    assert back["attr"] == front["attr"] and back["namespace"] == front["namespace"]
    x0, y0, x1, y1 = front["body_bbox"]
    assert back["body_bbox"] == (x0, -y1, x1, -y0)
    # the catalog itself is never written to
    assert FOOTPRINT_CATALOG["SOT-23-6"]["pads"][0][1][1] < 0


def test_back_entry_follows_a_replaced_value():
    entry = {"pads": [("1", (1.0, 2.0), (1.0, 1.0))], "attr": "smd", "namespace": "x",
             "pad_angles": {"1": 30.0}, "courtyard_bbox": (-1.0, -3.0, 2.0, 1.0)}
    first = back_side.back_entry(entry)
    assert first["pads"] == [("1", (1.0, -2.0), (1.0, 1.0))]
    assert first["pad_angles"] == {"1": 330.0}
    assert first["courtyard_bbox"] == (-1.0, -1.0, 2.0, 3.0)
    assert back_side.back_entry(entry) is first
    entry["pads"] = [("1", (1.0, 5.0), (1.0, 1.0))]
    assert back_side.back_entry(entry)["pads"] == [("1", (1.0, -5.0), (1.0, 1.0))]
    assert back_side.back_entry(first) is first          # already the back frame


def _flipped(text: str) -> list:
    node = sexpr.loads(text)
    back_side.flip_node(node)
    return node


def _plain(node):
    if isinstance(node, list):
        return [_plain(c) for c in node]
    return sexpr._sym(node) or node


def test_flip_node_rules_measured_against_kicad():
    """Each rule is one KiCad 10's flip was seen to apply (the corpus run in
    the PR: 604 stock library footprints and the 32 catalog families, pads and
    graphics identical)."""
    pad = _plain(_flipped(
        '(pad "8" smd trapezoid (at -0.9 2.2 90) (size 1.2 0.8) (rect_delta 0 0.3)'
        ' (chamfer top_left bottom_right) (drill 0.6 (offset 0.3 0.15))'
        ' (layers "F.Cu" "F.Mask" "F.Paste")'
        ' (primitives (gr_poly (pts (xy -0.2 -0.2) (xy 0.7 -0.5)))))'))
    assert pad[4] == ["at", -0.9, -2.2, 270]
    assert ["rect_delta", 0, -0.3] in pad
    assert ["chamfer", "bottom_left", "top_right"] in pad
    assert ["drill", 0.6, ["offset", 0.3, -0.15]] in pad
    assert ["layers", "B.Cu", "B.Mask", "B.Paste"] in pad
    assert ["primitives", ["gr_poly", ["pts", ["xy", -0.2, 0.2], ["xy", 0.7, 0.5]]]] in pad
    # a through-hole pad's wildcard layers span both sides already
    assert ["layers", "*.Cu", "*.Mask"] in _plain(_flipped(
        '(pad "1" thru_hole circle (at 0 1) (size 1 1) (drill 0.5) (layers "*.Cu" "*.Mask"))'))
    arc = _plain(_flipped('(fp_arc (start -2.6 -2.2) (mid -2.9 -2.5) (end -2.6 -2.8)'
                          ' (layer "F.SilkS"))'))
    assert arc[1:] == [["start", -2.6, 2.2], ["mid", -2.9, 2.5], ["end", -2.6, 2.8],
                       ["layer", "B.SilkS"]]
    # text: anchor mirrored, angle negated and folded upright, ``mirror`` set
    text = _plain(_flipped('(fp_text user "x" (at 0.2 0.5 180) (layer "F.Fab")'
                           ' (effects (font (size 1 1))))'))
    assert text[3] == ["at", 0.2, -0.5]
    assert ["justify", "mirror"] in text[5]
    # … and cleared again on the way to the front
    again = _plain(_flipped('(fp_text user "x" (at 0.2 0.5 90) (layer "B.Fab")'
                            ' (effects (font (size 1 1)) (justify left mirror)))'))
    assert again[3] == ["at", 0.2, -0.5, 90] and ["justify", "left"] in again[5]
    # a 3-D model is placed by side by KiCad itself
    assert _plain(_flipped('(model "m.step" (offset (xyz 0 1 0)) (rotate (xyz 0 0 90)))')) == \
        ["model", "m.step", ["offset", ["xyz", 0, 1, 0]], ["rotate", ["xyz", 0, 0, 90]]]
    # board-frame children: layers only (see ``_BOARD_FRAME_TAGS``)
    zone = _plain(_flipped('(zone (layers "F.Cu") (polygon (pts (xy 1 2) (xy 3 4))))'))
    assert zone == ["zone", ["layers", "B.Cu"], ["polygon", ["pts", ["xy", 1, 2], ["xy", 3, 4]]]]


needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


@needs_cli
def test_kicad_plots_the_back_side_pads_where_the_model_says(tmp_path):
    """KiCad's own Gerber plot names every flashed pad (``%TO.P,ref,pad*%``):
    the one reading of the emitted board that involves none of our code."""
    import subprocess
    out = _build(tmp_path, "back")
    (tmp_path / "g").mkdir()
    subprocess.run(["kicad-cli", "pcb", "export", "gerbers", "--layers", "B.Cu",
                    "-o", str(tmp_path / "g"), str(out)],
                   check=True, capture_output=True, timeout=120)
    plotted: dict[tuple[str, str], list[tuple[float, float]]] = {}
    current = None
    for line in next((tmp_path / "g").glob("*.gbl")).read_text().splitlines():
        m = re.match(r"%TO\.P,([^,]+),([^,*]+)", line)
        if m:
            current = (m.group(1), m.group(2))
        elif line.startswith("%TD"):
            current = None
        else:
            m = re.match(r"X(-?\d+)Y(-?\d+)D03\*", line)
            if m and current:
                plotted.setdefault(current, []).append(
                    (int(m.group(1)) / 1e6, -int(m.group(2)) / 1e6))
    circuit = parse_spec(_spec("back"))
    fps = _footprints(out)
    checked = 0
    for part in circuit.parts:
        fx, fy, rot = _pose(fps[part.ref])
        for num, centre in geom.pad_world_positions(part, at=(fx, fy), rot_deg=rot).items():
            if part.footprint == CHIRAL and num in ("10", "11"):
                continue        # a custom pad / an offset drill is not flashed at its centre
            assert any(_close(centre, c, 2e-3) for c in plotted[(part.ref, num)]), (
                part.ref, num, centre, plotted[(part.ref, num)])
            checked += 1
    assert checked > 80
