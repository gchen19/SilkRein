"""SR-1537 — move / rotate / mirror ONE schematic symbol, with ERC + lex deltas.

Three layers, cheapest first:

* the TRANSFORM (no kicad-cli): pin world positions after each op against
  KiCad's convention (library Y flipped, rotation then mirror — LIMITATIONS.md
  "Library pin Y must be flipped before rotation"; ``authoring.sch.geometry.
  pin_world_position``), and the group laws (four 90° turns = identity, x∘y =
  180°);
* the ORACLE (kicad-cli): every edit on lmr33630, tps65263 and a hand-wired toy
  keeps the exported netlist's pin partition, independently re-checked here, and
  an edit that would short is refused with nothing written;
* the SEAMS: the MCP tools through the server (SR-1537 is an agent-steering tool —
  ``feedback_check_the_mcp_seam_not_just_the_library``), and the
  ``build_project`` lock honouring the edit on the next rebuild.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp import schematic_edit as E
from kicad_mcp import sexpr
from kicad_mcp.authoring.lockfile import (
    LockEntry,
    extract_part_mirrors,
    extract_part_positions,
)
from kicad_mcp.schematic_edit_model import (
    Sheet,
    mirror_of,
    on_grid,
    prop,
    rot_of,
    wire_pts,
    xy_of,
)

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
_HAS_CLI = shutil.which("kicad-cli") is not None
needs_cli = pytest.mark.skipif(not _HAS_CLI, reason="kicad-cli not on PATH")


def _copy(tmp_path: Path, rel: str) -> Path:
    src = _FX / rel
    for f in src.parent.glob(src.stem + ".kicad_*"):
        shutil.copy(f, tmp_path / f.name)
    return tmp_path / src.name


def _pins(text: str, ref: str) -> dict[str, tuple[float, float]]:
    sh = Sheet.from_tree(sexpr.loads(text))
    inst = sh.instances_of(ref)[0]
    return {p.number: p.world for p in sh.pins_of(inst)}


def _inst(text: str, ref: str):
    sh = Sheet.from_tree(sexpr.loads(text))
    return sh.instances_of(ref)[0]


def _close(a, b, tol=1e-3):
    return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol


def _bare(text: str, ref: str) -> str:
    """The sheet with only ``ref`` placed — no wires, labels or neighbours — so
    every transform is legal and the test reads the transform alone."""
    from kicad_mcp.schematic_edit_verify import dumps_kicad
    tree = sexpr.loads(text)
    keep = []
    for c in tree:
        if isinstance(c, list) and str(c[0]) in ("wire", "label", "junction", "no_connect",
                                                 "global_label", "hierarchical_label"):
            continue
        if isinstance(c, list) and str(c[0]) == "symbol" and prop(c, "Reference") != ref \
                and any(isinstance(x, list) and str(x[0]) == "lib_id" for x in c):
            continue
        keep.append(c)
    return dumps_kicad(keep)


# --- the transform: KiCad's pin convention ------------------------------------

TOY = "opamp_inverter/hand_wired.kicad_sch"   # Rin, Rf: Device:R at rot 90


def test_device_r_pins_follow_kicads_convention_through_every_op():
    """Device:R's library pins are pin 1 (0, +3.81), pin 2 (0, -3.81) (Y up).
    KiCad draws them at ``at + mirror(rotate(lx, -ly, rot))``, so for Rin (rot 90,
    pins at x∓3.81): rotate 90 more → rot 180, pin 1 BELOW the origin; mirror
    y → pin 1 to the RIGHT; mirror x on a rot-90 R is the identity on its pins."""
    text = _bare((_FX / TOY).read_text(), "Rin")
    x, y = xy_of(_inst(text, "Rin"))
    assert _close(_pins(text, "Rin")["1"], (x - 3.81, y))
    rot = E.apply_symbol_edit(text, "Rin", "rotate", 90)["text"]
    assert int(rot_of(_inst(rot, "Rin"))) == 180
    assert _close(_pins(rot, "Rin")["1"], (x, y + 3.81))
    mir = E.apply_symbol_edit(text, "Rin", "mirror", "y")["text"]
    assert mirror_of(_inst(mir, "Rin")) == "y"
    assert _close(_pins(mir, "Rin")["1"], (x + 3.81, y))
    mx = E.apply_symbol_edit(text, "Rin", "mirror", "x")["text"]
    assert _close(_pins(mx, "Rin")["1"], (x - 3.81, y))


@pytest.mark.parametrize("op,arg", [("rotate", 90), ("rotate", 180), ("rotate", 270),
                                    ("mirror", "x"), ("mirror", "y")])
def test_every_pin_follows_the_rigid_map_about_the_origin(op, arg):
    """U1 is an 8-pin single-row connector — asymmetric, so a wrong rotation
    sense or a mirror applied in the wrong frame moves pins somewhere else."""
    import math
    text = _bare((_FX / TOY).read_text(), "U1")
    before = _pins(text, "U1")
    ox, oy = xy_of(_inst(text, "U1"))
    after = _pins(E.apply_symbol_edit(text, "U1", op, arg)["text"], "U1")
    for num, (px, py) in before.items():
        dx, dy = px - ox, py - oy
        if op == "rotate":           # visual CCW in Y-down screen coords
            c, s = math.cos(math.radians(-arg)), math.sin(math.radians(-arg))
            exp = (ox + dx * c - dy * s, oy + dx * s + dy * c)
        else:
            exp = (ox + dx, oy - dy) if arg == "x" else (ox - dx, oy + dy)
        assert _close(after[num], exp), (num, after[num], exp)


def test_group_laws_four_quarter_turns_and_two_mirrors():
    text = _bare((_FX / TOY).read_text(), "U1")
    pins0 = _pins(text, "U1")
    t = text
    for _ in range(4):
        t = E.apply_symbol_edit(t, "U1", "rotate", 90)["text"]
    assert all(_close(_pins(t, "U1")[k], v) for k, v in pins0.items())
    assert int(rot_of(_inst(t, "U1"))) % 360 == 0 and mirror_of(_inst(t, "U1")) is None
    xy = E.apply_symbol_edit(E.apply_symbol_edit(text, "U1", "mirror", "x")["text"],
                             "U1", "mirror", "y")["text"]
    r180 = E.apply_symbol_edit(text, "U1", "rotate", 180)["text"]
    assert all(_close(_pins(xy, "U1")[k], _pins(r180, "U1")[k]) for k in pins0)
    assert mirror_of(_inst(xy, "U1")) is None, "x∘y must be written as a rotation"


def test_a_mirrored_part_rotates_the_way_it_looks():
    """Under a mirror the stored angle runs backwards (M·R(a) = R(-a)·M): a
    visual +90° on a mirrored part writes rot - 90, and the pins still turn CCW."""
    text = E.apply_symbol_edit(_bare((_FX / TOY).read_text(), "U1"), "U1", "mirror",
                               "y")["text"]
    r0 = int(rot_of(_inst(text, "U1")))
    out = E.apply_symbol_edit(text, "U1", "rotate", 90)["text"]
    assert int(rot_of(_inst(out, "U1"))) == (r0 - 90) % 360
    assert mirror_of(_inst(out, "U1")) == "y"


def test_fields_keep_their_drawn_orientation():
    """KiCad draws a field at ``field_angle + symbol_rot`` (SR-1742): a horizontal
    Reference stays horizontal through a quarter turn."""
    text = (_FX / TOY).read_text()

    def drawn(t):
        inst = _inst(t, "Rin")
        for p in inst:
            if isinstance(p, list) and str(p[0]) == "property" and p[1] == "Reference":
                at = next(c for c in p if isinstance(c, list) and str(c[0]) == "at")
                return (int(at[3]) + int(rot_of(inst))) % 180
        return None

    out = E.apply_symbol_edit(text, "Rin", "rotate", 90)["text"]
    assert drawn(text) is not None and drawn(out) == drawn(text)


def test_moves_snap_the_pins_to_the_grid():
    text = (_FX / TOY).read_text()
    res = E.apply_symbol_edit(text, "Rf", "move", (1.0, 0.4))
    assert all(on_grid(p) for p in _pins(res["text"], "Rf").values())
    assert res["grid_snap_mm"] != [0.0, 0.0]


def test_unknown_ref_is_refused_with_the_refs_listed():
    with pytest.raises(E.EditError, match=r"refs on this sheet: .*Rin"):
        E.apply_symbol_edit((_FX / TOY).read_text(), "R99", "rotate", 90)


def test_bad_arguments_never_touch_the_file(tmp_path):
    sch = _copy(tmp_path, TOY)
    before = sch.read_bytes()
    assert not E.rotate_symbol(str(sch), "Rin", 45)["ok"]
    assert not E.mirror_symbol(str(sch), "Rin", "z")["ok"]
    assert not E.move_symbol(str(sch), "Rin", 2.54, 0, x_mm=1, y_mm=1)["ok"]
    assert sch.read_bytes() == before


# --- the oracle: kicad-cli netlist equivalence ---------------------------------

def _partition(sch: Path, work: Path) -> set[frozenset]:
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.schematic import parse_kicad_netlist_xml
    xml = work / f"{sch.stem}.net.xml"
    res = KiCadCli().export_netlist(sch, xml)
    assert res.ok, res.stderr
    nl = parse_kicad_netlist_xml(xml)
    return {frozenset((n["ref"], n["pin"]) for n in net["nodes"]) for net in nl["nets"]}


_CASES = {
    "lmr33630": ("lmr33630/good_placement.kicad_sch", [
        ("rotate", "R1", {"degrees": 90}), ("mirror", "C1", {"axis": "x"}),
        ("move", "U1", {"dx_mm": -10.16, "dy_mm": 2.54})]),
    "tps65263": ("tps65263/good_placement.kicad_sch", [
        ("rotate", "R1", {"degrees": 90}), ("mirror", "C5", {"axis": "x"}),
        ("move", "U1", {"dx_mm": -7.62, "dy_mm": 0})]),
    "toy": (TOY, [
        ("move", "Cvn", {"dx_mm": -2.54, "dy_mm": 0}), ("rotate", "Rf", {"degrees": 180}),
        ("mirror", "U1", {"axis": "y"})]),
}


@needs_cli
@pytest.mark.parametrize("case", sorted(_CASES))
def test_edits_keep_the_kicad_netlist(case, tmp_path):
    rel, ops = _CASES[case]
    sch = _copy(tmp_path, rel)
    original = tmp_path / "original"
    original.mkdir()
    shutil.copy(sch, original / sch.name)
    for op, ref, kw in ops:
        r = getattr(E, f"{op}_symbol")(str(sch), ref, **kw)
        assert r["ok"], (op, ref, r.get("error"))
        assert r["written"] == str(sch)
        assert r["netlist"]["equivalent"], r["netlist"]
        assert r["erc_delta"]["errors_after"] <= r["erc_delta"]["errors_before"], r["erc_delta"]
        assert set(r["lex_delta"]) >= {"before", "after", "delta", "lens"}
        assert {"before", "after", "rerouted", "carried", "label_fallbacks"} <= set(r)
    # Independently of the tool's own gate: original vs final, straight from kicad-cli.
    assert _partition(sch, tmp_path) == _partition(original / sch.name, original)


@needs_cli
def test_a_move_that_would_short_is_refused_and_writes_nothing(tmp_path):
    """Parking Cvn (V-) exactly on Cvp (V+) lands its pins on Cvp's: a short."""
    sch = _copy(tmp_path, TOY)
    before = sch.read_bytes()
    r = E.move_symbol(str(sch), "Cvn", x_mm=110.49, y_mm=99.06)   # onto Cvp
    assert not r["ok"] and "short" in r["error"]
    assert r.get("written") is None and sch.read_bytes() == before


@needs_cli
def test_apply_false_previews_the_delta_without_writing(tmp_path):
    sch = _copy(tmp_path, TOY)
    before = sch.read_bytes()
    r = E.rotate_symbol(str(sch), "Rin", 180, apply=False)
    assert r["ok"] and r["written"] is None and r["netlist"]["equivalent"]
    assert sch.read_bytes() == before


# --- the MCP seam ---------------------------------------------------------------

def test_server_registers_the_symbol_tools_with_the_delta_contract():
    import kicad_mcp.server as S
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    for name in ("move_symbol", "rotate_symbol", "mirror_symbol"):
        assert name in tools
        desc = tools[name].description or ""
        assert "erc_delta" in desc and "lex_delta" in desc and "label_fallbacks" in desc


@needs_cli
def test_rotate_through_the_mcp_server(tmp_path):
    """The agent-facing path: the registered (wrapped, offloaded) tool, called by
    name with JSON arguments, edits the file and returns the structured delta."""
    import kicad_mcp.server as S
    sch = _copy(tmp_path, TOY)
    before = sch.read_text()
    res = asyncio.run(S.mcp._tool_manager.call_tool(
        "rotate_symbol", {"sch_path": str(sch), "ref": "Rin", "degrees": 90}))
    if not isinstance(res, dict):                     # content-block form
        res = json.loads(res[0].text)
    assert res["ok"], res.get("error")
    assert res["netlist"]["equivalent"]
    assert "errors_after" in res["erc_delta"] and "after" in res["lex_delta"]
    assert sch.read_text() != before
    assert int(rot_of(_inst(sch.read_text(), "Rin"))) == 180


# --- the lock: build_project honours the edit -----------------------------------

def test_lock_entry_mirror_is_optional_and_absent_by_default():
    e = LockEntry(at_mm=(1.0, 2.0), rotation_deg=90.0, last_emitted_hash="h")
    assert "mirror" not in e.to_json(), "an unmirrored lock must stay byte-identical"
    m = LockEntry.from_json({**e.to_json(), "mirror": "y"})
    assert m.mirror == "y" and m.to_json()["mirror"] == "y"


@needs_cli
def test_build_project_keeps_the_tools_edits(tmp_path):
    """Move / rotate / mirror through the tools, rebuild with the lock: every edit
    survives (positions compared RELATIVE to an untouched part, since the emit
    re-centres the page), and a second rebuild is stable."""
    from kicad_mcp.authoring.sch_writer import build_sch
    spec = json.loads((_FX / "opamp_inverter" / "spec.json").read_text())
    sch = tmp_path / "x.kicad_sch"
    build_sch(spec, sch, engine="sch_gd", preserve_edits=True)
    assert E.move_symbol(str(sch), "Rf", 0, -5.08)["ok"]
    assert E.rotate_symbol(str(sch), "Cvp", 90)["ok"]
    assert E.mirror_symbol(str(sch), "Rin", "y")["ok"]
    pos, mir = extract_part_positions(sch), extract_part_mirrors(sch)

    def rel(p, ref, anchor="Cvn"):
        return (round(p[ref][0][0] - p[anchor][0][0], 3),
                round(p[ref][0][1] - p[anchor][0][1], 3), p[ref][1])

    res = build_sch(spec, sch, engine="sch_gd", preserve_edits=True)
    assert {"Rf", "Cvp", "Rin"} <= set(res["preserved_refs"])
    pos2, mir2 = extract_part_positions(sch), extract_part_mirrors(sch)
    for ref in ("Rf", "Cvp", "Rin", "U1"):
        assert rel(pos2, ref) == rel(pos, ref), ref
    assert mir2["Rin"] == "y" and mir == mir2
    build_sch(spec, sch, engine="sch_gd", preserve_edits=True)
    assert extract_part_positions(sch) == pos2 and extract_part_mirrors(sch) == mir2
    assert prop(_inst(sch.read_text(), "Rin"), "Reference") == "Rin"


# --- #1168: what the edit draws ----------------------------------------------------
#
# A two-pin connector J1 and, 7.62 mm right of its pins, a capacitor C1 between +3V3 and
# ground. Each pin of J1 is wired to one end of C1. The sheet has no finding.

_FONT = "(effects (font (size 1.27 1.27)))"
_NO_FILL = "(stroke (width 0) (type default)) (fill (type none))"
_J1_BOX = (38.1, 93.98, 40.64, 99.06)            # the same mirrored or not


def _lib(name: str, body: str, *pins: tuple) -> str:
    kind = "power_in" if name.startswith("power:") else "passive"
    drawn = " ".join(f'(pin {kind} line (at {x} {y} {a}) (length {n}) (name "~" {_FONT}) '
                     f'(number "{i}" {_FONT}))' for i, (x, y, a, n) in enumerate(pins, 1))
    short = name.split(":")[1]
    return (f'(symbol "{name}" {"(power)" if kind == "power_in" else ""} (pin_numbers (hide yes)) '
            f'(pin_names (offset 0) (hide yes)) (property "Reference" "X" (at 0 0 0) {_FONT}) '
            f'(property "Value" "{short}" (at 0 0 0) {_FONT}) (symbol "{short}_0_1" {body}) '
            f'(symbol "{short}_1_1" {drawn}))')


def _line(*pts: tuple) -> str:
    return f"(polyline (pts {' '.join(f'(xy {x} {y})' for x, y in pts)}) {_NO_FILL})"


_LIBS = " ".join((
    _lib("Device:C",
         _line((-2.032, 0.762), (2.032, 0.762)) + _line((-2.032, -0.762), (2.032, -0.762)),
         (0, 3.81, 270, 2.794), (0, -3.81, 90, 2.794)),
    _lib("Connector_Generic:Conn_01x02",
         f"(rectangle (start -1.27 1.27) (end 1.27 -3.81) {_NO_FILL})",
         (-5.08, 0, 0, 3.81), (-5.08, -2.54, 0, 3.81)),
    _lib("power:GND",
         _line((0, 0), (0, -1.27), (1.27, -1.27), (0, -2.54), (-1.27, -1.27), (0, -1.27)),
         (0, 0, 270, 0)),
    _lib("power:+3V3", _line((-0.762, 1.27), (0, 2.54), (0.762, 1.27)) + _line((0, 0), (0, 2.54)),
         (0, 0, 90, 0))))


def _two_pin_sheet(sch: Path, gap: float = 7.62) -> Path:
    x, n = 44.45 + gap, iter(range(1, 99))

    def uid():
        return f'(uuid "00000000-0000-4000-8000-{next(n):012d}")'

    def part(lib, ref, value, at, ref_at=None, value_at=None, mirror="", just="left"):
        def field(name, text, where, h):
            fx = _FONT if where else _FONT[:-1] + " (hide yes))"
            fx = f"{fx[:-1]} (justify {h}))" if where and h else fx
            fx_at = where or at
            return f'(property "{name}" "{text}" (at {fx_at[0]} {fx_at[1]} 0) {fx})'
        return (f'(symbol (lib_id "{lib}") (at {at[0]} {at[1]} 0) {mirror} (unit 1) '
                f'(in_bom yes) (on_board yes) (dnp no) {uid()} '
                + field("Reference", ref, ref_at, just)
                + field("Value", value, value_at, just if ref_at else "")
                + f'(instances (project "" (path "/00000000-0000-4000-8000-00000000ffff" '
                  f'(reference "{ref}") (unit 1)))))')

    def wire(*pts):
        return " ".join(
            f"(wire (pts (xy {a[0]} {a[1]}) (xy {b[0]} {b[1]})) "
            f"(stroke (width 0) (type default)) {uid()})" for a, b in itertools.pairwise(pts))

    items = [
        part("Connector_Generic:Conn_01x02", "J1", "VIN 8-24V", (39.37, 95.25), (38.1, 88.9),
             (38.1, 91.44), "(mirror y)", "right"),
        part("Device:C", "C1", "100uF 35V", (x, 99.06), (x + 3.175, 100.33), (x + 3.175, 97.79)),
        part("power:+3V3", "#PWR02", "+3V3", (x, 95.25), value_at=(x, 91.44)),
        part("power:GND", "#PWR01", "GND", (x, 102.87)),
        wire((44.45, 95.25), (x, 95.25)),
        wire((44.45, 97.79), (46.99, 97.79), (46.99, 102.87), (x, 102.87))]
    sch.write_text(
        '(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0") '
        f'(uuid "00000000-0000-4000-8000-00000000ffff") (paper "A4") (lib_symbols {_LIBS}) '
        + "\n".join(items) + ' (sheet_instances (path "/" (page "1"))) (embedded_fonts no))\n')
    return sch


def _wires_on(text: str, *boxes: tuple) -> list:
    """The wires that touch one of ``boxes``, its edge included."""
    return [(a, b) for w in sexpr.loads(text) if isinstance(w, list) and str(w[0]) == "wire"
            for a, b in [wire_pts(w)] for x0, y0, x1, y1 in boxes
            if min(a[0], b[0]) <= x1 and max(a[0], b[0]) >= x0
            and min(a[1], b[1]) <= y1 and max(a[1], b[1]) >= y0]


def _worst(sch: Path) -> list:
    from kicad_mcp.schematic_inspect import score_schematic_report
    return score_schematic_report(str(sch), lens="eyeball")["lex"][:2]


def _captions(text: str, ref: str) -> list:
    return [[c for c in p if not isinstance(c, list) or str(c[0]) in ("at", "effects")]
            for p in _inst(text, ref) if isinstance(p, list) and str(p[0]) == "property"]


@pytest.mark.parametrize("op,arg", [("mirror", "y"), ("move", (20.32, 0))])
def test_a_new_wire_keeps_off_the_outline_and_the_supply_arrow(tmp_path, op, arg):
    """Both edits turn or carry the pins of J1 away from C1, so the wire has to go round J1
    and arrive at the pin of its own supply symbol from the side."""
    sch = _two_pin_sheet(tmp_path / "a.kicad_sch")
    out = E.apply_symbol_edit(sch.read_text(), "J1", op, arg)
    dx = arg[0] if op == "move" else 0
    box = (_J1_BOX[0] + dx, _J1_BOX[1], _J1_BOX[2] + dx, _J1_BOX[3])
    arrow, ground = (51.37, 92.8, 52.77, 95.15), (51.37, 102.97, 52.77, 105.4)
    assert len(out["rerouted"]) == 2 and not out["label_fallbacks"]
    assert not _wires_on(out["text"], box, arrow, ground)


def test_a_side_with_a_wire_end_in_its_margin_gets_none():
    """A pin without a lead ends ON the outline: a margin there would shut its wire out."""
    box, glyph = (10.0, 10.0, 20.0, 20.0), (30.0, 10.0, 32.0, 14.0)
    free = E._wire_obstacles(([box], [glyph]), ((0.0, 0.0),))
    assert free == [(9.7, 9.7, 20.3, 20.3), glyph]
    assert E._wire_obstacles(([box], []), ((20.0, 15.0),)) == [(9.7, 9.7, 20.0, 20.3)]


@needs_cli
@pytest.mark.parametrize("op,ref,kw", [
    ("mirror", "J1", {"axis": "y"}), ("mirror", "C1", {"axis": "y"}),
    ("move", "J1", {"dx_mm": 2.54, "dy_mm": 7.62})])
def test_an_edit_adds_no_lethal_or_hard_finding(tmp_path, op, ref, kw):
    """The value of the part landed on its neighbour, or the wire on the ground symbol. Only
    the captions of the edited part are placed anew, and the result says so."""
    sch = _two_pin_sheet(tmp_path / "a.kicad_sch")
    before = sch.read_text()
    assert _worst(sch) == [0, 0]
    r = getattr(E, f"{op}_symbol")(str(sch), ref, **kw)
    assert r["ok"] and r["written"] and r["netlist"]["equivalent"], r.get("error")
    assert _worst(sch) == [0, 0]
    assert [w for w in r["warnings"] if "placed anew" in w] == r["warnings"] != []
    other = "C1" if ref == "J1" else "J1"
    assert _captions(sch.read_text(), other) == _captions(before, other)


@needs_cli
def test_captions_that_land_free_are_not_placed_anew(tmp_path):
    """A caption somebody put by hand stays with the part: with room beside C1 the texts land
    where the mirror takes them."""
    sch = _two_pin_sheet(tmp_path / "a.kicad_sch", gap=38.1)
    rigid = E.apply_symbol_edit(sch.read_text(), "C1", "mirror", "y")["text"]
    r = E.mirror_symbol(str(sch), "C1", "y")
    assert r["ok"] and r["warnings"] == []
    assert _captions(sch.read_text(), "C1") == _captions(rigid, "C1")


@needs_cli
def test_what_stays_worse_is_named_in_the_warnings(tmp_path, monkeypatch):
    """J1 is put on the value of C1, which the edit may not move. And a caption pass that
    fails leaves the edit standing, with the reason. The default lens is asked for: the
    warning does not depend on it."""
    from kicad_mcp.authoring.sch import caption_place
    sch = _two_pin_sheet(tmp_path / "a.kicad_sch")
    r = E.move_symbol(str(sch), "J1", 20.32, 0, apply=False)
    assert "HARD annotation_over_foreign_body" in r["warnings"][-1]
    assert "100uF 35V" in r["warnings"][-1]

    def broken(*_a, **_k):
        msg = "no plot"
        raise OSError(msg)
    monkeypatch.setattr(caption_place, "retext", broken)
    r = E.mirror_symbol(str(sch), "C1", "y")
    assert r["ok"] and r["written"]
    assert "no plot" in r["warnings"][0] and "HARD" in r["warnings"][1]


# --- #1258: what an edit puts down in place of a wire, and the names of supply symbols ---


def _supply(text: str, at: tuple):
    return next(s for s in Sheet.from_tree(sexpr.loads(text)).instances()
                if prop(s, "Reference").startswith("#") and _close(xy_of(s), at))


@pytest.mark.parametrize("rot,mirror,turned", [
    (0, "x", 180), (0, "y", 0), (90, "x", 90), (90, "y", 270), (180, "x", 0), (270, "y", 90)])
def test_a_mirrored_supply_symbol_points_where_the_mirror_points_it(rot, mirror, turned):
    """Only the mirror along its own axis turns it round. A lying symbol carried by a part
    mirrored left to right used to keep its way and end up pointing into the part."""
    from kicad_mcp.schematic_edit_model import place_offset
    assert E._unmirrored(rot, mirror) == turned
    for tip in ((0.0, 2.54), (0.0, -2.54)):           # a supply, a ground
        assert _close(place_offset(*tip, turned, None), place_offset(*tip, rot, mirror))


@pytest.mark.parametrize("lib,way", [("power:-5V", (0, -1)), ("power:VSS", (0, -1)),
                                     ("power:+3V3", (0, -1)), ("power:GND", (0, 1))])
def test_a_negative_supply_points_up_like_any_other(lib, way):
    from silkrein.schematic.schematic_edit_names import points_to
    node = sexpr.loads(f'(symbol (lib_id "{lib}") (at 10 10 0) (property "Reference" "#PWR1" '
                       f'(at 10 10 0)) (property "Value" "X" (at 10 6.444 0)))')
    assert points_to(node) == way
    E._face_glyph(node, (1.0, 0.0))
    assert points_to(node) == (1, 0)


@pytest.mark.parametrize("deg", [90, 270])
def test_the_name_of_a_turned_supply_symbol_is_off_the_arrow_and_the_wires(tmp_path, deg):
    """+3V3 has a wire on its left and a capacitor below. Its name used to stay level 3.8 mm
    from the pin: across the arrow, and on the wire when the arrow points back along it."""
    from silkrein.schematic.authoring.sch.obstacle_pool_parser_register import (
        _power_value_text_bbox,
    )
    sch = _two_pin_sheet(tmp_path / "a.kicad_sch")
    at = (52.07, 95.25)
    text = E.apply_symbol_edit(sch.read_text(), "#PWR02", "rotate", deg)["text"]
    node = _supply(text, at)
    box = _power_value_text_bbox(node, int(rot_of(node)))
    arrow = (at[0] - 2.54, at[1] - 0.762, at[0], at[1] + 0.762) if deg == 90 else \
        (at[0], at[1] - 0.762, at[0] + 2.54, at[1] + 0.762)
    assert not (box[0] < arrow[2] and arrow[0] < box[2] and box[1] < arrow[3]
                and arrow[1] < box[3])
    assert not _wires_on(text, box)
    assert box[2] - box[0] > box[3] - box[1], "the name reads level"


def test_a_supply_name_that_lands_free_stays_where_the_turn_takes_it(tmp_path):
    """Half a turn takes the name from above the tip to below it: nothing to place anew."""
    sch = _two_pin_sheet(tmp_path / "a.kicad_sch")
    text = E.apply_symbol_edit(sch.read_text(), "#PWR02", "rotate", 180)["text"]
    value = next(p for p in _supply(text, (52.07, 95.25))
                 if isinstance(p, list) and str(p[0]) == "property" and p[1] == "Value")
    assert _close(xy_of(value), (52.07, 99.06))


def _unwired(sch: Path) -> Path:
    """The two-pin sheet without its wires."""
    from kicad_mcp.schematic_edit_verify import dumps_kicad
    _two_pin_sheet(sch)
    tree = [n for n in sexpr.loads(sch.read_text())
            if not (isinstance(n, list) and str(n[0]) == "wire")]
    sch.write_text(dumps_kicad(tree))
    return sch


def _fall_back(text: str, *more: list):
    """Pin 1 of J1 named onto the net of pin 1 of C1, as an edit without a clean wire does it."""
    from silkrein.schematic.schematic_edit_places import place_fallback
    tree = sexpr.loads(text)
    E._insert_items(tree, list(more))
    sheet = Sheet.from_tree(tree)
    pin = sheet.pins_of(sheet.instances_of("J1")[0])[0]
    return sheet, pin, place_fallback(sheet, "J1", pin, (52.07, 95.25))


def test_a_fallback_symbol_goes_on_the_pin_when_that_is_free(tmp_path):
    from silkrein.schematic.schematic_edit_names import points_to
    text = _unwired(tmp_path / "a.kicad_sch").read_text()
    sheet, pin, info = _fall_back(text.replace("(at 52.07 99.06 0)", "(at 72.39 99.06 0)"))
    assert info["kind"] == "power_glyph" and "stub" not in info
    put = [s for s in sheet.instances() if _close(xy_of(s), pin.world)]
    assert len(put) == 1 and points_to(put[0]) == (1, 0)


def test_a_fallback_symbol_takes_a_free_place_when_the_pin_has_none(tmp_path):
    """A label of another net stands 2.54 mm from the pin, where the arrow and its name went."""
    sch = _unwired(tmp_path / "a.kicad_sch")
    text = sch.read_text().replace("(at 52.07 99.06 0)", "(at 72.39 99.06 0)")
    block = E._local_label("SENSE_A", (46.99, 95.25), (1.0, 0.0))
    sheet, _pin, info = _fall_back(text, block)
    sch.write_text(text)
    clear = _worst(sch)
    from kicad_mcp.schematic_edit_verify import dumps_kicad
    sch.write_text(dumps_kicad(sheet.tree))
    assert info["kind"] == "power_glyph" and _worst(sch) == clear
    assert _close(xy_of(block), (46.99, 95.25)), "nothing else moves"


def test_pins_on_one_point_get_one_name(tmp_path):
    """A second pin stacked on the first has the name already."""
    from silkrein.schematic.schematic_edit_places import place_fallback
    sheet, pin, _info = _fall_back(_unwired(tmp_path / "a.kicad_sch").read_text())
    drawn = len(sheet.tree)
    assert place_fallback(sheet, "J1", pin, (52.07, 95.25)) == {
        "label": "+3V3", "kind": "power_glyph", "shared": True}
    assert len(sheet.tree) == drawn


def test_the_short_wire_of_a_fallback_touches_nothing():
    from silkrein.schematic import schematic_edit_places as P
    wire, label = E._wire((10.16, 2.54), (10.16, 7.62)), E._local_label("A", (5.08, 0.0), (1, 0))
    model = E.NetModel(Sheet.from_tree(["kicad_sch", wire, label]))
    assert P._touches(model, [(0.0, 5.08), (12.7, 5.08)])        # across the wire
    assert P._touches(model, [(0.0, 2.54), (10.16, 2.54)])       # onto its end
    assert P._touches(model, [(0.0, 0.0), (7.62, 0.0)])          # through a label
    assert P._touches(model, [(10.16, 7.62), (10.16, 5.08)])     # back along the wire
    assert not P._touches(model, [(10.16, 7.62), (12.7, 7.62)])  # only its own start
    assert not P._touches(model, [(0.0, 5.08), (7.62, 5.08)])


def test_an_unconnected_pin_takes_its_stub_and_flag_along(tmp_path):
    """"pin, short wire, no-connect" has no net. It used to get a fresh label at the pin and one
    on the flag left behind."""
    from kicad_mcp.schematic_edit_model import new_uuid, sym
    sch = _unwired(tmp_path / "a.kicad_sch")
    tree = sexpr.loads(sch.read_text())
    E._insert_items(tree, [E._wire((44.45, 95.25), (46.99, 95.25)),
                           [sym("no_connect"), [sym("at"), 46.99, 95.25],
                            [sym("uuid"), new_uuid()]]])
    from kicad_mcp.schematic_edit_verify import dumps_kicad
    out = E.apply_symbol_edit(dumps_kicad(tree), "J1", "mirror", "y")
    assert out["label_fallbacks"] == []
    flag = next(n for n in sexpr.loads(out["text"]) if isinstance(n, list)
                and str(n[0]) == "no_connect")
    assert _close(xy_of(flag), (39.37 - 7.62, 95.25))
    assert [c for c in out["carried"] if c["kind"] == "no_connect"]


def test_the_whole_lead_of_another_part_is_an_obstacle(tmp_path):
    """The maze boxes 2.54 mm of a lead. J1's are 3.81 mm, and a wire ran over the rest."""
    sheet = Sheet.from_tree(sexpr.loads(_two_pin_sheet(tmp_path / "a.kicad_sch").read_text()))
    pin = sheet.pins_of(sheet.instances_of("J1")[0])[0]
    assert pin.length == 3.81
    assert E._wire_obstacles(([], []), (), [pin]) == [pytest.approx((40.14, 94.75, 44.95, 95.75))]


@needs_cli
def test_a_mirrored_regulator_adds_no_lethal_finding(tmp_path):
    """The whole tool on a sheet where two pins fall back to a name: one used to be LETHAL."""
    sch = _copy(tmp_path, "lmr33630/good_placement.kicad_sch")
    before = _worst(sch)
    r = E.mirror_symbol(str(sch), "U1", "y")
    assert r["ok"] and r["label_fallbacks"], r.get("error")
    assert _worst(sch)[0] <= before[0], r["warnings"]
