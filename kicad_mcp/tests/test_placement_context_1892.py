"""SR-1892 item 1 — ``describe_placement_context``: geometry, rules and pours from the spec.

The claims: it needs no board; what it says about a footprint IS the catalog
geometry the build emits (rows expand back to the exact pad list); net classes
are post-clamp (SR-1908); the pour statement matches what a built board carries.
"""
from __future__ import annotations

import asyncio
import copy
import json

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.placement_context import _pad_rows, describe_placement_context
from kicad_mcp.authoring.pcb_writer import catalog_entry, parse_spec

from . import placement_1892_boards as boards

HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x20_P2.54mm_Vertical"
QFN = "Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm"


@pytest.fixture(scope="module")
def ctx() -> dict:
    return describe_placement_context(boards.spec())


def _expand(entry: dict) -> list[tuple]:
    """Every land of a footprint entry as ``(number, x, y, w, h)``."""
    out = []
    for row in entry.get("pad_rows", []):
        first, last = (int(v) for v in row["pads"].split("-"))
        for i, num in enumerate(range(first, last + 1)):
            out.append((str(num), row["at"][0] + i * row["step"][0],
                        row["at"][1] + i * row["step"][1], *row["size"]))
    for num, (x, y, w, h) in entry.get("pads", {}).items():
        out.append((num.split("#")[0], x, y, w, h))
    return out


def test_result_shape_and_stable_keys(ctx):
    assert ctx["ok"] is True
    assert list(ctx) == ["ok", "frame", "courtyard_clearance_mm", "courtyard_box", "footprints",
                         "parts", "net_classes", "net_classes_source", "board", "consequences",
                         "netclass_fab_clamps"]
    assert ctx["courtyard_clearance_mm"] == geom.COURTYARD_CLEARANCE_MM
    assert "R(-rot)" in ctx["frame"]


def test_every_part_is_under_exactly_one_footprint(ctx):
    refs = [r for fp in ctx["footprints"].values() for r in fp["refs"]]
    spec_refs = [p["ref"] for p in boards.spec()["parts"]]
    assert sorted(refs) == sorted(spec_refs) and len(refs) == len(set(refs)) == 40
    assert len(ctx["footprints"]) == 14           # 40 parts, 14 distinct footprints
    assert set(ctx["parts"]) == set(spec_refs)


def test_pads_expand_back_to_the_catalog_exactly(ctx):
    circuit = parse_spec(boards.spec())
    seen = set()
    for part in circuit.parts:
        if part.footprint in seen:
            continue
        seen.add(part.footprint)
        want = sorted((str(n), round(x, 3), round(y, 3), round(w, 3), round(h, 3))
                      for n, (x, y), (w, h) in catalog_entry(part)["pads"])
        got = sorted((n, round(x, 3), round(y, 3), round(w, 3), round(h, 3))
                     for n, x, y, w, h in _expand(ctx["footprints"][part.footprint]))
        assert got == want, part.footprint


def test_courtyard_is_the_offset_box_not_a_symmetric_one(ctx):
    circuit = parse_spec(boards.spec())
    for part in circuit.parts:
        want = [round(v, 3) for v in geom.courtyard_offset_rect(part, rot_deg=0.0)]
        assert ctx["footprints"][part.footprint]["courtyard"] == want
    hdr = ctx["footprints"][HEADER]
    # SR-1804: a 1x20 header's origin is pin 1; the body runs 48 mm one way.
    assert hdr["origin"] == "pad1" and hdr["mount"] == "tht" and hdr["drill"] == 1.0
    assert hdr["courtyard"][1] > -4 and hdr["courtyard"][3] > 50
    assert hdr["body_center"][1] == pytest.approx(23.363, abs=1e-3)
    assert hdr["pad_rows"] == [{"pads": "1-20", "at": [0.0, 0.0], "step": [0.0, 2.54],
                                "size": [1.7, 1.7]}]
    qfn = ctx["footprints"][QFN]
    assert qfn["origin"] == "center" and qfn["mount"] == "smd"
    assert [r["pads"] for r in qfn["pad_rows"]] == ["1-14", "15-28", "29-42", "43-56"]
    assert list(qfn["pads"]) == ["57"]            # the exposed pad


def test_usb_connector_origin_is_offset_and_named(ctx):
    usb = next(fp for name, fp in ctx["footprints"].items() if "USB_C" in name)
    assert usb["origin"] == "offset" and usb["body_center"][1] < -1.0
    assert isinstance(usb["drill"], dict) and set(usb["drill"]) == {"SH"}


def test_pad_rows_needs_four_consecutive_equal_pads():
    pads = [(str(i), (0.0, 1.0 * i), (1.0, 1.0)) for i in range(1, 4)]
    rows, rest = _pad_rows(pads)
    assert rows == [] and list(rest) == ["1", "2", "3"]
    pads.append(("4", (0.0, 4.0), (1.0, 1.0)))
    rows, rest = _pad_rows(pads)
    assert rows[0]["pads"] == "1-4" and rest == {}
    pads[3] = ("4", (0.0, 4.5), (1.0, 1.0))        # off-pitch: no longer a row
    assert _pad_rows(pads)[0] == []
    rows, rest = _pad_rows([("1", (0, 0), (1, 1)), ("1", (2, 0), (1, 1))])
    assert list(rest) == ["1", "1#2"]


def test_pad_to_net_map(ctx):
    assert ctx["parts"]["U1"]["56"] == "QSPI_SS"
    assert ctx["parts"]["U1"]["57"] == "GND"
    assert ctx["parts"]["C1"] == {"1": "XIN", "2": "GND"}
    nodes = sum(len(n["nodes"]) for n in boards.spec()["nets"])
    assert sum(len(v) for v in ctx["parts"].values()) == nodes


def test_net_classes_are_the_build_s_post_clamp(ctx):
    from kicad_mcp.authoring.net_settings import _board_net_settings
    ns = _board_net_settings(parse_spec(boards.spec()))
    assert ctx["net_classes_source"] == "build"
    assert set(ctx["net_classes"]) == {c["name"] for c in ns["classes"]}
    for cls in ns["classes"]:
        got = ctx["net_classes"][cls["name"]]
        assert (got["track"], got["clearance"], got["via"]) == (
            cls["track_width"], cls["clearance"], [cls["via_diameter"], cls["via_drill"]])
    # SR-1908: the USB pair via template (0.45/0.20) is below the 0.30 mm hole floor.
    usb = ctx["net_classes"]["DiffPair_USB"]
    assert usb["via"] == [0.56, 0.3] and "USB_DP" in usb["nets"]
    assert {(c["netclass"], c["field"]) for c in ctx["netclass_fab_clamps"]} == {
        ("DiffPair_USB", "via_drill"), ("DiffPair_USB", "via_diameter")}
    assert ctx["net_classes"]["Default"]["nets"] == "*"
    assert ctx["net_classes"]["Ground"]["nets"] == ["GND"]


def test_board_rules_and_pours(ctx):
    b = ctx["board"]
    assert b["layers"] == ["F.Cu", "B.Cu"] and b["fab_profile"] == "jlcpcb_2layer"
    # SR-2093: the via floor is the derived consistent one, 0.30 + 2 x 0.13 = 0.56.
    assert b["min"] == {"track": 0.127, "clearance": 0.127, "via": [0.56, 0.3],
                        "annular": 0.13, "hole_to_hole": 0.5, "hole_clearance": 0.25,
                        "edge_clearance": 0.5}
    assert b["pours"] == [{"net": "GND", "layers": ["B.Cu"]}]
    assert b["power_nets"] == ["+3V3", "VBUS", "+1V1"]


def test_the_gnd_consequence_is_stated_and_matches_a_built_board(ctx):
    """Three SR-1883 agents read "GND is poured" as "GND pads are done". The
    statement must say B.Cu ONLY and count the pads — and that count must be
    what a built board actually carries."""
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board
    line = ctx["consequences"][0]
    assert line.startswith("GND is poured on B.Cu only: each of the 36 SMD GND pads needs a via")
    assert "(0.6/0.3 mm)" in line
    board = read_placed_board(boards.arm_board("oracle_1"))
    assert board.pours == [{"net": "GND", "layers": ["B.Cu"]}]
    on_board = [p for p in board.pads if p.net == "GND" and not p.through and p.layers]
    assert len(on_board) == 36
    assert any("+3V3" in c and "tracks" in c for c in ctx["consequences"])
    assert any("0.5 mm inside the outline" in c for c in ctx["consequences"])


def test_four_layer_pours_follow_the_build_flags():
    spec = boards.spec()
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    plain = describe_placement_context(spec)
    assert plain["board"]["pours"] == [{"net": "GND", "layers": ["In1.Cu"]}]
    assert plain["consequences"][0].startswith("GND is poured on In1.Cu only")
    power = describe_placement_context(spec, pour_power_planes=True)
    assert power["board"]["pours"][1] == {"net": "+3V3", "layers": ["In2.Cu"]}
    stitched = describe_placement_context(spec, generate_stitching=True)
    assert stitched["board"]["pours"][0]["layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert stitched["consequences"][0].endswith("every GND pad reaches it")


def test_spec_without_a_board_reports_kicad_defaults():
    spec = boards.spec()
    spec.pop("board")
    out = describe_placement_context(spec)
    assert out["ok"] and out["net_classes_source"] == "kicad_default"
    assert out["net_classes"] == {"Default": {"track": 0.2, "clearance": 0.2,
                                              "via": [0.6, 0.3], "nets": "*"}}
    assert "netclass_fab_clamps" not in out


@pytest.mark.parametrize("bad", [{"parts": "x"}, {}, {"parts": [], "nets": 3}])
def test_unparsable_spec_is_not_ok(bad):
    out = describe_placement_context(bad)
    assert out["ok"] is False and out["reason"]


def test_unknown_footprint_is_not_ok_and_names_it():
    spec = copy.deepcopy(boards.spec())
    spec["parts"][5]["footprint"] = "Nope:Nope_1x1"
    out = describe_placement_context(spec)
    assert out["ok"] is False and "Nope_1x1" in out["reason"]


def test_output_stays_compact(ctx):
    """Agents pay per token: 40 parts / 212 pads must fit well under 10 kB."""
    assert len(json.dumps(ctx, separators=(",", ":"))) < 10_000


def test_mcp_seam():
    import kicad_mcp.server as server
    res = asyncio.run(server.mcp._tool_manager.call_tool(
        "describe_placement_context", {"spec": boards.spec()}))
    assert res["ok"] is True and res["board"]["pours"] == [{"net": "GND", "layers": ["B.Cu"]}]
    assert res["footprints"][HEADER]["origin"] == "pad1"
    bad = asyncio.run(server.mcp._tool_manager.call_tool(
        "describe_placement_context", {"spec": {"parts": "x"}}))
    assert bad["ok"] is False and bad["reason"]
