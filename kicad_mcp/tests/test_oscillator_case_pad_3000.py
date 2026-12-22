"""SR-3000 — the oscillator motif on a four-pad crystal (``Device:Crystal_GND24``).

``detect_oscillator_motifs`` required a two-pin crystal, so every board with a
grounded-can crystal (the three BGA fixtures, RP2040) got it placed as an ordinary
part: 216 mm from the OSC pins on ``ufbga81_stm32u073_hdi``. The Layer-2 stage
alone is enough to see it, so these tests stop there (under a second a sheet).
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest

from kicad_mcp.authoring import symbol_lib
from kicad_mcp.authoring.sch import oscillator_template as osc
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd.verification import golden

_HERE = Path(__file__).resolve().parent
UFBGA81 = _HERE / "datasets" / "bga_2549" / "ufbga81_stm32u073_hdi.spec.json"
BGA100 = _HERE / "datasets" / "bga_2549" / "bga100_stm32f103.spec.json"
BGA216 = _HERE / "datasets" / "bga_2549" / "bga216_stm32f429_sdram.spec.json"
RP2040 = _HERE / "fixtures" / "placement_1899" / "rp2040_min.json"


def _stock() -> bool:
    try:
        symbol_lib.extract_symbol_block("MCU_ST_STM32U0:STM32U073MCIx")
        symbol_lib.extract_symbol_block("MCU_RaspberryPi:RP2040")
    except Exception:
        return False
    return True


_OSC_NETS = {"OSC_IN", "OSC_OUT", "XIN", "XOUT", "XTAL_R"}
needs_stock = pytest.mark.skipif(not _stock(), reason="KiCad stock symbols not installed")


class _Stop(Exception):
    pass


def _layer2(monkeypatch, path: Path, stage: str = "_stage_layer2_templates"):
    """Run one pass up to and including ``stage``; return its inputs and result."""
    from kicad_mcp.authoring.sch_gd import glue
    real, seen = getattr(glue, stage), {}

    def stop(opts, **kw):
        seen["result"] = real(opts, **kw)
        seen.update(kw)
        raise _Stop

    monkeypatch.setattr(glue, stage, stop)
    with pytest.raises(_Stop):
        glue._run_once(json.loads(path.read_text()))
    return seen


def _tip(seen, ref, pad):
    return pin_world_position(seen["parts"][ref], pad, seen["catalog"])


def _case_pad_spec(fixture: str) -> dict:
    """``fixture`` with its two-pin crystal swapped for the four-pad one."""
    spec = copy.deepcopy(golden.load_spec(fixture))
    for p in spec["parts"]:
        if p["ref"] == "Y1":
            p["symbol"] = "Device:Crystal_GND24"
    for n in spec["nets"]:
        n["nodes"] = [["Y1", "3"] if list(x) == ["Y1", "2"] else x for x in n["nodes"]]
        if n["name"] == "GND":
            n["nodes"] += [["Y1", "2"], ["Y1", "4"]]
    return spec


def _detect(spec):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd._util import _catalog_for
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    return circuit, catalog, osc.detect_oscillator_motifs(circuit, catalog)


def _emit(spec):
    circuit, catalog, (motif,) = _detect(spec)
    parts = {p.ref: p for p in circuit.parts}
    return motif, osc.emit_oscillator(
        motif, parts[motif.chip_ref], catalog,
        lambda r, p: pin_world_position(parts[r], p, catalog),
        lambda r: parts[r].symbol)


@needs_stock
def test_case_pads_are_not_signal_pads():
    _c, _cat, (m,) = _detect(_case_pad_spec("crystal_load_caps"))
    assert (m.crystal_ref, m.crystal_in_pad, m.crystal_out_pad) == ("Y1", "1", "3")


@needs_stock
def test_a_third_live_pad_declines():
    spec = _case_pad_spec("crystal_load_caps")
    for n in spec["nets"]:
        n["nodes"] = [x for x in n["nodes"] if list(x) != ["Y1", "4"]]
    spec["nets"].append({"name": "CASE", "nodes": [["Y1", "4"]]})
    assert _detect(spec)[2] == []


@needs_stock
def test_canonical_frame_draws_the_four_pad_crystal():
    _m, two = _emit(golden.load_spec("crystal_load_caps"))
    _m, four = _emit(_case_pad_spec("crystal_load_caps"))
    # Same pitch between the resonator pads, so the same drawing to the wire.
    assert four.wires == two.wires
    assert four.positions["Y1"] == two.positions["Y1"]


@needs_stock
def test_a_case_pad_on_a_leg_is_seen():
    """crystal_rotated's XTAL_OUT jog passes where a case pad turned towards the
    chip has its tip: drawing it would put GND on the XTAL net."""
    _circuit, catalog, (m,) = _detect(_case_pad_spec("crystal_rotated"))
    sym = "Device:Crystal_GND24"
    (x, y), rot = osc._place_part_from_pins(
        sym, catalog, "1", (109.22, 116.84), "3", (116.84, 116.84))
    jog = [((111.76, 111.76), (116.84, 111.76))]
    hits = [osc._case_pad_on_wire(m, sym, ((x, y), (rot + turn) % 360.0), catalog, jog)
            for turn in (0.0, 180.0)]
    assert sorted(hits) == [False, True]


@needs_stock
@pytest.mark.parametrize("path, osc_in, osc_out, caps", [
    (UFBGA81, "D2", "D1", ("C12", "C13")),
    (BGA100, "C1", "D1", ("C13", "C14")),
    (RP2040, "20", "21", ("C1", "C2")),
], ids=["ufbga81", "bga100", "rp2040"])
def test_crystal_and_load_caps_stand_at_the_osc_pins(monkeypatch, path, osc_in, osc_out, caps):
    seen = _layer2(monkeypatch, path)
    for pad, chip_pad in (("1", osc_in), ("3", osc_out)):
        tip, pin = _tip(seen, "Y1", pad), _tip(seen, "U1", chip_pad)
        assert math.dist(tip, pin) <= 12.0, (path.name, pad)
    for cap in caps:
        assert min(math.dist(_tip(seen, cap, p), _tip(seen, "Y1", y))
                   for p in "12" for y in "13") <= 12.0, cap


@needs_stock
@pytest.mark.parametrize("path, ends", [
    (UFBGA81, (("U1", "D2"), ("U1", "D1"))),
    (RP2040, (("U1", "20"), ("R1", "1"))),
], ids=["ufbga81", "rp2040"])
def test_each_leg_starts_on_its_pin(monkeypatch, path, ends):
    """RP2040's XIN and XOUT are 10.16 mm apart; the reference drew them 2.54."""
    seen = _layer2(monkeypatch, path)
    pts = [p for w in seen["result"][0] if w.net in _OSC_NETS for p in (w.a, w.b)]
    for ref, pad in (*ends, ("U1", "21")) if path is RP2040 else ends:
        assert any(math.dist(_tip(seen, ref, pad), p) < 0.06 for p in pts), (ref, pad)


@needs_stock
def test_rc_lowpass_leaves_the_damping_resistor_alone(monkeypatch):
    """R1 + C2 (XOUT -> 1k -> XTAL_R -> 15p -> GND) have an RC low-pass's shape;
    taking them un-drew the XTAL_OUT half of the oscillator."""
    seen = _layer2(monkeypatch, RP2040)
    assert {"XIN", "XOUT", "XTAL_R"} <= set(seen["result"][5])
    assert math.dist(seen["parts"]["R1"].at_mm, seen["parts"]["Y1"].at_mm) <= 12.0


@needs_stock
def test_vdda_filter_yields_to_a_drawn_oscillator(monkeypatch):
    """Its cap columns drop past the whole pin column, through the oscillator."""
    seen = _layer2(monkeypatch, UFBGA81)
    wires, handled = seen["result"][0], seen["result"][5]
    assert any(w.net in _OSC_NETS for w in wires)
    assert "VDDA" not in handled and not any(w.net == "VDDA" for w in wires)


@needs_stock
@pytest.mark.parametrize("path, pin", [(BGA100, "VDDA"), (BGA216, "VDDA")],
                         ids=["bga100", "bga216"])
def test_vdda_filter_is_drawn_at_its_pin_beside_the_oscillator(monkeypatch, path, pin):
    """#55: a boot strap's resistor stood in front of the pin, so the filter fell back
    to the long column and was withdrawn. It now registers before ``boot_strap`` and
    reserves its room; both groups are drawn and no VDDA wire drops past the bound."""
    from silkroute.schematic.authoring.sch_gd.layer2_templates import vdda_supply_filter as v
    seen = _layer2(monkeypatch, path)
    wires, handled = seen["result"][0], seen["result"][5]
    assert any(w.net in _OSC_NETS for w in wires)
    ys = [p[1] for w in wires if w.net == pin for p in (w.a, w.b)]
    assert pin in handled and ys
    assert max(ys) - min(ys) <= v._MAX_DROP


@needs_stock
@pytest.mark.parametrize("path", [UFBGA81, BGA100], ids=["ufbga81", "bga100"])
def test_no_decap_stands_on_the_crystal(monkeypatch, path):
    seen = _layer2(monkeypatch, path, stage="_stage_post_template_placement")
    from kicad_mcp.authoring.sch.geometry import body_world_bbox
    parts, catalog = seen["parts"], seen["catalog"]

    def box(ref):
        return body_world_bbox(parts[ref], parts[ref].symbol, catalog)
    yb = box("Y1")
    for ref in (r for r in parts if r[0] == "C"):
        b = box(ref)
        assert not (b[0] < yb[2] and yb[0] < b[2] and b[1] < yb[3] and yb[1] < b[3]), ref


def _hit(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _group(seen):
    """Bodies, caption boxes and wire boxes of the drawn oscillator."""
    from silkroute.schematic.authoring.sch.oscillator_case_pad import _seg_box, _text_box

    from kicad_mcp.authoring.sch.geometry import body_world_bbox
    entry = next(e for e in seen["_l2_engaged"] if e["template"] == "oscillator")
    parts, wires, hints = seen["parts"], seen["result"][0], seen["result"][4]
    bodies = {r: body_world_bbox(parts[r], parts[r].symbol, seen["catalog"])
              for r in entry["owns_refs"]}
    texts = []
    for r in entry["owns_refs"]:
        (x, y), p = parts[r].at_mm, parts[r]
        for (dx, dy, just), text in zip(hints[r], (p.ref, p.value), strict=True):
            assert just == "left"
            texts.append((f"{r}:{text}", _text_box((x + dx, y + dy), text)))
    segs = [_seg_box(w.a, w.b, pad=0.1) for w in wires if w.net in _OSC_NETS]
    return entry, bodies, texts, segs


@needs_stock
@pytest.mark.parametrize("path", [UFBGA81, BGA100, RP2040], ids=["ufbga81", "bga100", "rp2040"])
def test_every_caption_of_the_group_has_its_own_room(monkeypatch, path):
    """What the blind judge read: Y1 / C1 / C2 / R1's values on each other and the legs."""
    entry, bodies, texts, segs = _group(_layer2(monkeypatch, path))
    (box,) = entry["reserved"]
    # The chip side of the box leaves the pins' own 2.54 mm escape band free.
    assert all(box[0] - 2.55 <= b[0] and b[2] <= box[2] + 2.55
               and box[1] <= b[1] and b[3] <= box[3]
               for b in [*bodies.values(), *(t for _n, t in texts)])
    assert len(texts) == 2 * len(entry["owns_refs"])
    for i, (name, box) in enumerate(texts):
        for other, box2 in texts[i + 1:]:
            assert not _hit(box, box2), (name, other)
        for ref, body in bodies.items():
            assert not _hit(box, body), (name, ref)
        assert not any(_hit(box, s) for s in segs), name


def _toy(side: str, swap: bool, gap: float, damp: bool = False):
    """The pose on a bare chip: two OSC pins ``gap`` apart on one edge."""
    from types import SimpleNamespace

    from silkroute.schematic.authoring.sch.oscillator_case_pad import pose_case_pad

    from kicad_mcp.authoring.pcb.spec_model import PartSpec
    from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

    sym = "Connector_Generic:Conn_01x06"          # pins down one edge, outward -x
    pads = ("1", str(1 + round(gap / 2.54)))
    chip = PartSpec(ref="U1", value="x", symbol=sym, footprint="", at_mm=(100.33, 100.33),
                    rotation_deg=0.0, mirror="y" if side == "right" else None)
    mk = {"Y1": "Device:Crystal_GND24", "C1": "Device:C", "C2": "Device:C", "R1": "Device:R"}
    parts = {r: PartSpec(ref=r, value="12MHz" if r == "Y1" else "20pF", symbol=s, footprint="",
                         at_mm=(0.0, 0.0), rotation_deg=0.0) for r, s in mk.items()}
    catalog = SymbolCatalog()
    for s in (sym, *mk.values()):
        catalog.pin_numbers(s)
    motif = osc.OscillatorMotif(
        chip_ref="U1", xtal_in_pin=pads[swap], xtal_out_pin=pads[not swap],
        xtal_in_net="XIN", xtal_out_net="XR" if damp else "XOUT", crystal_ref="Y1",
        crystal_in_pad="1", crystal_out_pad="3", cap_in_ref="C1", cap_in_sig_pad="1",
        cap_in_gnd_pad="2", cap_out_ref="C2", cap_out_sig_pad="1", cap_out_gnd_pad="2",
        **({"damp_r_ref": "R1", "damp_r_chip_pad": "1", "damp_r_xtal_pad": "2",
            "damp_chip_net": "XOUT"} if damp else {}))
    if not damp:
        del parts["R1"]
    pose = pose_case_pad(motif, chip, parts, catalog,
                         lambda r, p: pin_world_position(chip, p, catalog),
                         SimpleNamespace(nets=[]))
    return motif, chip, parts, catalog, pose


def _bonds(motif, chip, parts, catalog, pose):
    """{net: pins its wires end on}, over the posed parts and the chip."""
    import dataclasses
    tips = {}
    for pad in (motif.xtal_in_pin, motif.xtal_out_pin):
        tips["U1", pad] = pin_world_position(chip, pad, catalog)
    for r, (xy, rot) in pose.positions.items():
        p = dataclasses.replace(parts[r], at_mm=xy, rotation_deg=rot, mirror=pose.mirrors.get(r))
        for pad in catalog.pin_numbers(p.symbol):
            tips[r, pad] = pin_world_position(p, pad, catalog)
    out = {}
    for a, b, net in pose.wires:
        out.setdefault(net, set()).update(
            k for k, t in tips.items() if min(math.dist(t, a), math.dist(t, b)) < 0.02)
    # A pin no wire reaches bonds to a pin standing on it (R1's far end on the crystal).
    return out, tips


@needs_stock
@pytest.mark.parametrize("damp", [False, True], ids=["bare", "damped"])
@pytest.mark.parametrize("gap", [2.54, 5.08, 10.16])
@pytest.mark.parametrize("swap", [False, True])
@pytest.mark.parametrize("side", ["left", "right"])
def test_the_pose_connects_the_spec_and_turns_the_case_pad_away(side, swap, gap, damp):
    motif, chip, parts, catalog, pose = _toy(side, swap, gap, damp)
    assert pose is not None
    nets, tips = _bonds(motif, chip, parts, catalog, pose)
    assert nets["XIN"] == {("U1", motif.xtal_in_pin), ("Y1", "1"), ("C1", "1")}
    if damp:
        assert nets["XR"] | {k for k in (("R1", "2"), ("Y1", "3"))
                             if math.dist(tips["R1", "2"], tips["Y1", "3"]) < 0.02} \
            == {("R1", "2"), ("Y1", "3"), ("C2", "1")}
        assert nets["XOUT"] == {("U1", motif.xtal_out_pin), ("R1", "1")}
    else:
        assert nets["XOUT"] == {("U1", motif.xtal_out_pin), ("Y1", "3"), ("C2", "1")}
    out = -1 if side == "left" else 1
    assert (tips["Y1", "2"][0] - tips["Y1", "1"][0]) * out > 0
    for osc_pin, pad in ((motif.xtal_in_pin, "1"), (motif.xtal_out_pin, "3")):
        assert math.dist(tips["U1", osc_pin], tips["Y1", pad]) <= 12.0


@needs_stock
@pytest.mark.parametrize("damp, gap", [(False, 2.54), (False, 5.08), (False, 10.16), (True, 10.16)])
@pytest.mark.parametrize("side", ["left", "right"])
def test_every_flag_and_glyph_of_the_group_has_its_own_room(side, damp, gap):
    """rp2040_min: Y1's value planned on its own GND glyph, moved by the ship repair onto
    the place the XOUT flag then needed; rp2350a: XTAL_R's flag on C2, XOUT's on SWCLK."""
    from silkroute.schematic.authoring.sch.oscillator_case_pad import _gnd_box, _seg_box, _text_box
    _m, _chip, parts, _catalog, pose = _toy(side, False, gap, damp)
    nets, tips = _bonds(_m, _chip, parts, _catalog, pose)
    texts = {f"{r}/{i}": _text_box((pose.positions[r][0][0] + h[0],
                                   pose.positions[r][0][1] + h[1]), s)
             for r in pose.positions
             for i, (h, s) in enumerate(zip(pose.hints[r], (r, parts[r].value), strict=True))}
    assert set(pose.flags) == set(nets)
    glyphs = [_gnd_box(*tips[r, p]) for r, p in (("Y1", "2"), ("C1", "2"), ("C2", "2"))]
    items = {**texts, **{f"flag {n}": b for n, b in pose.flags.items()}}
    for k, (name, box) in enumerate(items.items()):
        for other, box2 in list(items.items())[k + 1:]:
            assert not _hit(box, box2), (name, other)
        assert not any(_hit(box, g) for g in glyphs), name
        for a, b, net in pose.wires:
            if name != f"flag {net}":
                assert not _hit(box, _seg_box(a, b, pad=0.05)), (name, net)


@needs_stock
def test_no_leg_touches_the_crystal_pins_numbers():
    """Every wire of a leg turns a grid step outside the crystal's pin tips; only the one
    straight up to the tip reaches it."""
    for gap in (2.54, 5.08, 10.16):
        motif, chip, parts, catalog, pose = _toy("left", False, gap)
        _nets, tips = _bonds(motif, chip, parts, catalog, pose)
        for pad in "13":
            ends = [(a, b) for a, b, _n in pose.wires
                    if min(math.dist(a, tips["Y1", pad]), math.dist(b, tips["Y1", pad])) < 0.02]
            assert len(ends) == 1 and abs(ends[0][0][0] - ends[0][1][0]) < 1e-6, (gap, pad)


@needs_stock
def test_a_two_pad_crystal_keeps_its_reference_drawing():
    from types import SimpleNamespace

    from kicad_mcp.authoring.sch_gd.layer2_templates.oscillator import OscillatorPrimitive
    circuit, catalog, (motif,) = _detect(golden.load_spec("crystal_load_caps"))
    parts = {p.ref: p for p in circuit.parts}
    ctx = SimpleNamespace(part_at=parts, catalog=catalog, symbol_of=lambda r: parts[r].symbol)
    assert OscillatorPrimitive()._case_pad(motif, parts[motif.chip_ref], ctx) is None


def test_a_row_of_decaps_clears_the_group_as_a_row():
    import dataclasses

    from kicad_mcp.authoring.sch_gd.layer2_templates import decoupler

    @dataclasses.dataclass(frozen=True)
    class P:
        at_mm: tuple
        rotation_deg: float = 90.0
    parts = {f"C{i}": P((10.16 * i, 50.8)) for i in range(1, 6)}
    parts["C9"] = P((20.32, 59.69))                        # below the row, in the box
    parts["Y1"] = P((20.32, 60.96))
    halves = dict.fromkeys(parts, (2.54, 5.08))
    box = (10.16, 53.34, 30.48, 71.12)
    caps = [f"C{i}" for i in (1, 2, 3, 4, 5, 9)]
    assert decoupler.spread_caps_off_boxes(parts, caps, halves, {"Y1"}, [box]) >= 6
    ys = {parts[f"C{i}"].at_mm[1] for i in range(1, 6)}
    assert len(ys) == 1 and ys.pop() + 5.08 <= box[1] + 1e-6
    assert [parts[f"C{i}"].at_mm[0] for i in range(1, 6)] == [10.16 * i for i in range(1, 6)]
    (x, y), tol = parts["C9"].at_mm, 1e-6
    c9 = (x - 2.54 + tol, y - 5.08 + tol, x + 2.54 - tol, y + 5.08 - tol)
    assert not _hit(c9, box)
    for i in range(1, 6):
        rx, ry = parts[f"C{i}"].at_mm
        assert not _hit(c9, (rx - 2.54, ry - 5.08, rx + 2.54, ry + 5.08))
    assert parts["Y1"].at_mm == (20.32, 60.96) and not any(r[0] == "@" for r in parts)


def test_boot_strap_stands_clear_of_a_reserved_box():
    from types import SimpleNamespace

    from kicad_mcp.authoring.sch_gd.layer2_templates.boot_strap import _clear_of_reserved
    free = SimpleNamespace(reserved_so_far=[])
    assert _clear_of_reserved(free, 100.0, 50.0, -1.0, 1.0, 10.16) == 10.16
    held = SimpleNamespace(reserved_so_far=[(80.0, 55.0, 100.0, 75.0)])
    a = _clear_of_reserved(held, 100.0, 50.0, -1.0, 1.0, 10.16)
    assert a > 10.16 and 100.0 - a + 8.0 <= 80.0
    assert _clear_of_reserved(held, 100.0, 50.0, -1.0, -1.0, 10.16) == 10.16


def test_only_a_motif_that_asks_keeps_its_wires():
    from kicad_mcp.authoring.sch_gd import posed_wire_report
    from kicad_mcp.authoring.sch_gd.ir import Geometry
    geo = Geometry()
    posed_wire_report.snapshot(geo, [
        {"template": "oscillator", "owns_nets": ["XIN"], "reserved": [[0, 0, 1, 1]]},
        {"template": "oscillator", "owns_nets": ["XOUT"]}], [])
    assert geo.posed_nets == frozenset({"XIN"}) and geo.posed_wires == ()


def test_caps_still_stacked_at_their_pin_are_no_row():
    """rp2040_min: ten +3V3 caps share one height and three points before the spread;
    held as a row they shipped on top of each other."""
    from types import SimpleNamespace

    from kicad_mcp.authoring.sch_gd.layer2_templates.decoupler import cap_rows
    parts = {f"C{i}": SimpleNamespace(at_mm=(x, 50.8), rotation_deg=90.0)
             for i, x in enumerate((10.16, 10.16, 20.32, 30.48))}
    halves = dict.fromkeys(parts, (5.0, 6.8))
    assert cap_rows(parts, list(parts), halves) == []
    del parts["C1"]
    assert cap_rows(parts, list(parts), halves) == [["C0", "C2", "C3"]]


def test_a_row_steps_off_a_lone_cap_and_the_lone_cap_stays():
    """ft2232hl: the VCORE cap was pushed one step off the held row, onto the chip's escapes
    (LETHAL 0 -> 2)."""
    import dataclasses

    from kicad_mcp.authoring.sch_gd.layer2_templates import decoupler

    @dataclasses.dataclass(frozen=True)
    class P:
        at_mm: tuple
        rotation_deg: float = 90.0
    parts = {f"C{i}": P((10.16 * i, 41.91)) for i in (3, 4, 5, 6)}
    parts["C9"] = P((45.72, 54.61))
    halves = dict.fromkeys(parts, (5.032, 6.81))
    far = [(200.0, 200.0, 220.0, 220.0)]
    decoupler.spread_caps_off_boxes(parts, list(parts), halves, {"Y1"}, far)
    assert parts["C9"].at_mm == (45.72, 54.61)
    assert {parts[f"C{i}"].at_mm[1] for i in (3, 4, 5, 6)} == {40.64}


def test_a_row_standing_on_another_part_is_not_held():
    """usb2514b: a held row trapped C6 on J3's pins; the refine has to be able to move it."""
    import dataclasses

    from kicad_mcp.authoring.sch_gd.layer2_templates import decoupler

    @dataclasses.dataclass(frozen=True)
    class P:
        at_mm: tuple
        rotation_deg: float = 90.0
    parts = {f"C{i}": P((10.16 * i, 50.8)) for i in (1, 2, 3)}
    rows, halves = [["C1", "C2", "C3"]], dict.fromkeys(parts, (5.0, 6.8))
    j3 = (28.0, 30.0, 34.0, 49.0)
    assert decoupler.clear_rows(parts, rows, [j3]) == set()
    assert decoupler.clear_rows(parts, rows, []) == set(parts)
    # And it steps clear first, as a row, when a few steps do it.
    decoupler.spread_caps_off_boxes(parts, list(parts), halves, set(), [], solids=[j3])
    assert len({p.at_mm[1] for p in parts.values()}) == 1
    assert decoupler.clear_rows(parts, rows, [j3]) == set(parts)


@needs_stock
def test_a_later_motif_may_not_draw_through_the_group():
    """usb2514b: por_rc's HUB_RST column through the crystal's caps."""
    from types import SimpleNamespace

    from silkroute.schematic.authoring.sch_gd.layer2_templates.reserved import enters_reserved

    from kicad_mcp.authoring.sch_gd.ir import LocalLayout, WireSeg
    ctx = SimpleNamespace(reserved_so_far=[(10.0, 10.0, 30.0, 30.0)], part_at={},
                          symbol_of=lambda r: None, catalog=None)

    def column(x):
        return LocalLayout(wires=[WireSeg(a=(x, 0.0), b=(x, 50.0), net="HUB_RST")])
    assert enters_reserved(column(20.0), ctx)
    assert not enters_reserved(column(31.0), ctx) and not enters_reserved(column(30.0), ctx)
    assert not enters_reserved(column(20.0), SimpleNamespace(reserved_so_far=[]))


@needs_stock
def test_a_free_resistor_steps_off_the_reserved_box():
    """lan8720a: R9 (a strap pull-down the solver had put there) stood on C1."""
    import dataclasses

    from silkroute.schematic.authoring.sch_gd.layer2_templates.reserved import step_off_reserved

    from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

    @dataclasses.dataclass(frozen=True)
    class P:
        at_mm: tuple
        symbol: str = "Device:R"
        rotation_deg: float = 0.0
        mirror: object = None
        unit: int = 1
    box = (90.0, 90.0, 120.0, 110.0)
    parts = {"R9": P((115.57, 100.33)), "R8": P((130.81, 100.33)), "R7": P((10.16, 10.16))}
    catalog = SymbolCatalog()
    catalog.pin_numbers("Device:R")
    assert step_off_reserved(parts, [box], list(parts), set(), catalog) == ["R9"]
    x, y = parts["R9"].at_mm
    assert not _hit((x - 1.1, y - 2.6, x + 1.1, y + 2.6), box)
    assert math.dist((x, y), parts["R8"].at_mm) > 3.0


def test_a_motif_run_left_on_a_moved_caps_old_pin_is_dropped():
    """mcp25625 (round 3): the spread stepped t_filter's C6 off the reserved box after the
    motif had drawn SPLIT to its pin, and the sheet shipped the stranded 2.54 mm stub
    (ERC ``unconnected_wire_endpoint``). The run that ENDS on the old pin goes; a point
    two runs meet at stays; a decoupler's cap and an unmoved cap are not looked at."""
    import dataclasses

    from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
    from kicad_mcp.authoring.sch_gd.glue_stages_place import _drop_stranded_stubs
    from kicad_mcp.authoring.sch_gd.ir import WireSeg

    @dataclasses.dataclass(frozen=True)
    class P:
        at_mm: tuple
        symbol: str = "Device:C"
        rotation_deg: float = 0.0
        mirror: object = None
        unit: int = 1
    catalog = SymbolCatalog()
    catalog.pin_numbers("Device:C")
    before = {"C6": P((147.32, 87.63)), "C3": P((50.8, 50.8))}
    parts = {"C6": P((147.32, 83.82)), "C3": P((53.34, 50.8))}
    engaged = [{"template": "t_filter", "owns_refs": ["C6", "R4", "R5"], "owns_nets": ["SPLIT"]},
               {"template": "decoupler", "owns_refs": ["C3"], "owns_nets": ["+3V3"]}]
    wires = [WireSeg((144.78, 81.28), (147.32, 81.28), "SPLIT"),
             WireSeg((147.32, 81.28), (147.32, 83.82), "SPLIT"),     # to C6's old pin 1
             WireSeg((149.86, 81.28), (147.32, 81.28), "SPLIT"),
             WireSeg((50.8, 46.99), (50.8, 40.0), "+3V3")]            # to C3's old pin 1
    _drop_stranded_stubs(before, parts, engaged, wires, catalog)
    assert [w.b for w in wires] == [(147.32, 81.28), (147.32, 81.28), (50.8, 40.0)]


def test_the_snap_never_lays_one_nets_run_on_anothers():
    """sc16is752 (round 3): R2-3 left RTSB's jog on the off-grid midpoint x = 188.595 of
    pins 6.5 grid steps apart, a later pass put TXB's jog on 187.96 (0.635 mm away in the
    raw frame), and the emit's snap laid RTSB on TXB: LETHAL ``inter_net_wire_overlap``.
    The off-grid run takes the grid line on its other side; an untouched sheet is as was."""
    from kicad_mcp.authoring.sch_gd.ir import WireSeg
    from kicad_mcp.authoring.sch_gd.serialize_grid import (
        _collinear_overlap,
        _snap_endpoint,
        snap_wire_ends,
    )
    tips = {(180.34, 134.62), (180.34, 139.7), (196.85, 104.14), (196.85, 109.22)}
    wires = [
        WireSeg((180.34, 134.62), (187.96, 134.62), "TXB"),
        WireSeg((187.96, 134.62), (187.96, 104.14), "TXB"),
        WireSeg((187.96, 104.14), (196.85, 104.14), "TXB"),
        WireSeg((180.34, 139.7), (188.595, 139.7), "RTSB"),
        WireSeg((188.595, 139.7), (188.595, 109.22), "RTSB"),
        WireSeg((188.595, 109.22), (196.85, 109.22), "RTSB"),
    ]
    plain = [(_snap_endpoint(w.a, tips), _snap_endpoint(w.b, tips)) for w in wires]
    assert _collinear_overlap(plain[1], plain[4])          # the round-3 sheet
    ends = snap_wire_ends(wires, tips)
    assert not any(_collinear_overlap(ends[i], ends[j]) for i in range(3) for j in range(3, 6))
    assert ends[:3] == plain[:3]
    assert ends[4] == ((189.23, 139.7), (189.23, 109.22))
    assert ends[3][1] == ends[4][0] and ends[4][1] == ends[5][0]     # still one run
    assert snap_wire_ends(wires[:3], tips) == plain[:3]
