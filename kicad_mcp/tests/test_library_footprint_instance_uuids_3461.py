"""SR-3461 — every part on a library pass-through footprint has its own child uuids.

``emit_library_footprint`` kept the ``.kicad_mod``'s uuids on pads, properties
and graphics, so ten parts on one library footprint shared every one of them.
KiCad resolves a DRC item by uuid: a via 0.085 mm from X15's pad was reported
against ``Pad 1 [N_X20_1] of X20 on B.Cu`` at X20's position.
"""
from __future__ import annotations

import collections
import json
import re
import shutil
import subprocess

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.authoring.pcb.placement_board import read_placed_board
from kicad_mcp.authoring.pcb.sexpr_emit import _deterministic_uuid
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, build_pcb

FP = "Lib3461:P"
SW = "Button_Switch_SMD:SW_SPST_TL3342"
DFN = "Package_DFN_QFN:UDFN-4-1EP_1x1mm_P0.65mm_EP0.48x0.48mm"
_UUID = re.compile(r'\((?:uuid|tstamp) "?([0-9a-f-]{36})"?\)')

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _installed(fp_id: str) -> bool:
    return lf.resolve_library_footprint_path(fp_id)[0] is not None


needs_stock = pytest.mark.skipif(not (_installed(SW) and _installed(DFN)),
                                 reason="KiCad Button_Switch_SMD / Package_DFN_QFN not installed")


def _u(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


# Every uuid-bearing construct a .kicad_mod can hold: properties, a courtyard
# that is the footprint's only one, a group naming two children, a KiCad 6
# ``tstamp``, and one uuid the file uses twice (pads "2" and "2").
_MOD = f'''(footprint "P" (version 20241229) (generator "t") (layer "F.Cu") (attr smd)
  (uuid "{_u(99)}")
  (property "Reference" "REF**" (at 0 -3 0) (layer "F.SilkS") (uuid "{_u(1)}")
    (effects (font (size 1 1) (thickness 0.15))))
  (property "Value" "P" (at 0 3 0) (layer "F.Fab") (uuid "{_u(2)}")
    (effects (font (size 1 1) (thickness 0.15))))
  (fp_rect (start -3 -3) (end 3 3) (stroke (width 0.05) (type solid))
    (fill no) (layer "F.CrtYd") (uuid "{_u(3)}"))
  (fp_line (start -1 -1) (end 1 -1) (stroke (width 0.12) (type solid))
    (layer "F.SilkS") (uuid "{_u(4)}"))
  (fp_line (start -1 1) (end 1 1) (stroke (width 0.12) (type solid))
    (layer "F.SilkS") (tstamp {_u(5)}))
  (group "" (uuid "{_u(6)}") (members "{_u(4)}" "{_u(5)}"))
  (pad "1" smd rect (at -1.5 0) (size 1 1) (layers "F.Cu" "F.Mask") (uuid "{_u(7)}"))
  (pad "2" smd rect (at 1.5 -0.6) (size 1 0.5) (layers "F.Cu" "F.Mask") (uuid "{_u(8)}"))
  (pad "2" smd rect (at 1.5 0.6) (size 1 0.5) (layers "F.Cu" "F.Mask") (uuid "{_u(8)}")))
'''


@pytest.fixture(autouse=True)
def _restore_catalog():
    before = dict(FOOTPRINT_CATALOG)
    yield
    FOOTPRINT_CATALOG.clear()
    FOOTPRINT_CATALOG.update(before)


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path / "libs"))
    p = tmp_path / "libs" / "Lib3461.pretty" / "P.kicad_mod"
    p.parent.mkdir(parents=True)
    p.write_text(_MOD)
    return p


def _footprints(text: str) -> dict[str, list]:
    out = {}
    for fp in sexpr.find_all(sexpr.loads(text), "footprint"):
        ref = next(p[2] for p in sexpr.find_all(fp, "property") if p[1] == "Reference")
        out[ref] = fp
    return out


def _ids(node: list) -> list[str]:
    return [str(n[1]) for tag in ("uuid", "tstamp") for n in sexpr.find_all(node, tag)]


def _synthetic_spec() -> dict:
    return {"parts": [{"ref": r, "value": "v", "footprint": FP, "pcb_at_mm": [40 + 12 * i, 50]}
                      for i, r in enumerate(("J1", "J2", "J3"))],
            "nets": [{"name": f"N_{r}_{p}", "nodes": [[r, p]]}
                     for r in ("J1", "J2", "J3") for p in ("1", "2")]}


def test_no_uuid_is_shared_between_or_within_parts(lib, tmp_path):
    out = tmp_path / "o.kicad_pcb"
    build_pcb(_synthetic_spec(), out, place_board=False)
    text = out.read_text()
    counts = collections.Counter(_UUID.findall(text))
    assert not {u: n for u, n in counts.items() if n > 1}
    fps = _footprints(text)
    for ref in ("J1", "J2", "J3"):
        # 2 properties + courtyard + 2 lines + group + 3 pads + the footprint
        assert len(set(_ids(fps[ref]))) == 10, ref
    # None of the library's own values survives.
    assert not any(u.startswith("00000000-0000-4000-8000-") for u in counts)


def test_uuids_are_a_function_of_the_ref_and_the_library_uuid(lib, tmp_path):
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb(_synthetic_spec(), a, place_board=False)
    build_pcb(_synthetic_spec(), b, place_board=False)
    assert a.read_bytes() == b.read_bytes()
    fp = _footprints(a.read_text())["J2"]
    pads = [str(sexpr.value_of(p, "uuid")) for p in sexpr.find_all(fp, "pad")]
    # Same construction as the catalog emitter's, under a ``:lib:`` seed; the
    # second use of a library uuid is told apart by its ordinal.
    assert pads == [_deterministic_uuid(f"J2:lib:{_u(7)}"),
                    _deterministic_uuid(f"J2:lib:{_u(8)}"),
                    _deterministic_uuid(f"J2:lib:{_u(8)}:1")]
    # A part moved or re-netted keeps its uuids: they do not depend on the pose.
    moved = _synthetic_spec()
    moved["parts"][1]["pcb_at_mm"] = [70, 80]
    moved["parts"][1]["rotation_deg"] = 90
    c = tmp_path / "c.kicad_pcb"
    build_pcb(moved, c, place_board=False)
    assert _ids(_footprints(c.read_text())["J2"]) == _ids(fp)


def test_group_members_follow_their_children(lib, tmp_path):
    out = tmp_path / "o.kicad_pcb"
    build_pcb(_synthetic_spec(), out, place_board=False)
    for ref, fp in _footprints(out.read_text()).items():
        group = sexpr.first(fp, "group")
        members = [str(m) for m in sexpr.first(group, "members")[1:]]
        lines = [n for n in fp if isinstance(n, list) and sexpr.tag_of(n) == "fp_line"]
        assert members == [_ids(n)[0] for n in lines], ref
        assert _ids(group)[0] not in members


def test_a_drawn_courtyard_is_not_read_as_the_emitted_envelope(lib, tmp_path):
    """``placement_board`` knows the catalog emitter's own courtyard by its
    ``<ref>:courtyard`` uuid; a library footprint's single drawn courtyard must
    not land on that value."""
    out = tmp_path / "o.kicad_pcb"
    build_pcb(_synthetic_spec(), out, place_board=False)
    fp = _footprints(out.read_text())["J1"]
    crt = next(n for n in fp if isinstance(n, list) and sexpr.tag_of(n) == "fp_rect")
    assert _ids(crt) != [_deterministic_uuid("J1:courtyard")]
    part = read_placed_board(out).parts["J1"]
    assert part.courtyard_source != "envelope"


def _repro_spec() -> dict:
    parts, nets = [], []

    def add(ref, fp, x, y, pads, layer="F.Cu"):
        parts.append({"ref": ref, "value": ref, "footprint": fp, "pcb_at_mm": [x, y],
                      "layer": layer})
        nets.extend({"name": f"N_{ref}_{p}", "nodes": [[ref, p]]} for p in pads)

    for i in range(10):
        add(f"X{i + 1}", SW, 20 + 12 * i, 20, ["1", "2"])
    for i in range(10):
        add(f"X{i + 11}", DFN, 20 + 12 * i, 48, ["1", "2", "3", "4", "5"],
            layer="B.Cu" if i >= 5 else "F.Cu")
    for i in range(4):
        add(f"X{i + 21}", "0805", 20 + 12 * i, 70, ["1", "2"])
    for i in range(2):
        add(f"X{i + 25}", "SOIC-8", 80 + 15 * i, 70, [str(k) for k in range(1, 9)])
    return {"parts": parts, "nets": nets}


@needs_stock
def test_issue_board_has_no_repeated_uuid(tmp_path):
    """The issue's board: 10 x TL3342 + 10 x UDFN-4 next to catalog parts. It
    had 76 uuids used ten times each."""
    out = tmp_path / "repro.kicad_pcb"
    build_pcb(_repro_spec(), out, place_board=False, center_on_page=False)
    counts = collections.Counter(_UUID.findall(out.read_text()))
    assert len(counts) > 800
    assert not {u: n for u, n in counts.items() if n > 1}


@needs_stock
@needs_cli
def test_drc_names_the_part_the_violation_is_on(tmp_path):
    out = tmp_path / "repro.kicad_pcb"
    build_pcb(_repro_spec(), out, place_board=False, center_on_page=False)
    text = out.read_text()
    root = sexpr.loads(text)
    fp = _footprints(text)["X15"]
    at = sexpr.first(fp, "at")
    pad = next(p for p in sexpr.find_all(fp, "pad") if str(p[1]) == "1")
    pat, size = sexpr.first(pad, "at"), sexpr.first(pad, "size")
    px, py = at[1] + pat[1], at[2] + pat[2]
    net = next(n for n in sexpr.find_all(root, "net") if len(n) == 3 and n[2] == "N_X1_1")
    vx = round(px - size[1] / 2 - 0.085 - 0.3, 4)      # 0.6 mm via, 0.085 mm off the pad
    via = (f'\t(via (at {vx} {py}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") '
           f'(net {net[1]}) (uuid "11111111-2222-3333-4444-555555555555"))\n')
    board = tmp_path / "repro_via.kicad_pcb"
    board.write_text(text.rstrip()[:-1] + via + ")\n")
    report = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(report), str(board)], check=False, capture_output=True)
    hits = [v for v in json.loads(report.read_text())["violations"] if v["type"] == "clearance"]
    assert len(hits) == 1, hits
    other = next(i for i in hits[0]["items"] if "Via" not in i["description"])
    assert other["description"].startswith("Pad 1 [N_X15_1] of X15 on F.Cu"), other
    assert other["pos"] == pytest.approx({"x": px, "y": py})
    assert other["uuid"] == str(sexpr.value_of(pad, "uuid"))
