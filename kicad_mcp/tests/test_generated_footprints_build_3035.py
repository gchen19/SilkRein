"""SR-3035 — a generated footprint builds through ``build_pcb`` unmodified and,
when it is surface-mount, has its row in ``pcb export pos --smd-only``.

Both halves were wrong. The ``generate_footprint_*`` / ``generate_connector``
tools saved a legacy ``(module …)`` form, which ``build_pcb``
refuses; and the generators stated no ``(attr …)``, which ``kicad-cli fp
upgrade`` turns into ``through_hole`` — so ``generate_part`` output, already
upgraded, built a board whose SMD parts had no CPL row.

The tools are called through the registered MCP server, not the library.
"""
from __future__ import annotations

import asyncio
import csv
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.parts.footprints.writer import Footprint, Pad

from kicad_mcp.cli import KiCadCli
from kicad_mcp.connectors import generators as C
from kicad_mcp.footprints import generators as G
from kicad_mcp.footprints import library
from kicad_mcp.footprints.parse import parse_kicad_mod

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not installed")


def _tool(name: str, args: dict) -> dict:
    from kicad_mcp import server
    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    assert out.get("ok", True), out
    return out


_SOIC8 = {"pincount": 8, "pitch_mm": 1.27, "pad_length_mm": 1.5,
          "pad_width_mm": 0.6, "pad_span_mm": 5.4, "body_length_mm": 4.9,
          "body_width_mm": 3.9}
_QFN16 = {"pincount": 16, "pitch_mm": 0.5, "pad_length_mm": 0.8,
          "pad_width_mm": 0.3, "pad_span_mm": 2.9, "body_size_mm": 3.0,
          "ep_size_mm": 1.7}
_TWOPAD = {"body_length_mm": 1.6, "body_width_mm": 0.8, "pad_length_mm": 0.8,
           "pad_width_mm": 0.9, "pad_pitch_mm": 1.5}

# id -> (tool, args, mount)
TOOLS = {
    "twopad": ("generate_footprint_twopad", _TWOPAD, "smd"),
    "soic": ("generate_footprint_soic", _SOIC8, "smd"),
    "qfn_ep": ("generate_footprint_qfn", _QFN16, "smd"),
    "bga": ("generate_footprint_bga", {"rows": 4, "cols": 4, "pitch_mm": 0.8,
                                       "ball_diameter_mm": 0.4}, "smd"),
    "dip": ("generate_footprint_dip", {"pincount": 8}, "through_hole"),
    "pin_header": ("generate_connector",
                   {"family": "PIN_HEADER", "pincount": 4}, "through_hole"),
    "pin_header_smt": ("generate_connector",
                       {"family": "PIN_HEADER_SMT", "pincount": 4}, "smd"),
    "jst": ("generate_connector", {"family": "JST_PH", "pincount": 4}, "smd"),
    "screw_terminal": ("generate_connector",
                       {"family": "SCREW_TERMINAL", "pincount": 3}, "through_hole"),
    "ffc": ("generate_connector",
            {"family": "FFC", "pincount": 6, "pitch_mm": 0.5}, "smd"),
    # Mixed: soldered SMD signals, plated shell legs, NPTH pegs.
    "usb_c_16": ("generate_connector",
                 {"family": "USB_C_16P", "pincount": 16}, "smd"),
    "usb_c_24": ("generate_connector",
                 {"family": "USB_C_24P", "pincount": 24}, "smd"),
    "generate_part_soic": ("generate_part", {"part_number": "LM358"}, "smd"),
}


def _generate(case: str, lib_root: Path) -> tuple[Path, dict]:
    tool, args, _mount = TOOLS[case]
    args = dict(args)
    if tool.startswith("generate_footprint_"):
        args |= {"name": f"GEN_{case}", "out_dir": str(lib_root / "gl.pretty")}
    elif tool == "generate_connector":
        args["out_dir"] = str(lib_root)
    else:
        args |= {"out_dir": str(lib_root), "allow_fetch": False, "attach_3d": False}
    out = _tool(tool, args)
    return Path(out.get("path") or out["kicad_mod_path"]), out


def _cpl_refs(pcb: Path, *, smd_only: bool) -> set[str]:
    out = pcb.with_suffix(".smd.csv" if smd_only else ".all.csv")
    res = KiCadCli().export_pos(pcb, out, smd_only=smd_only)
    assert res.ok, res.stderr
    with out.open(newline="", encoding="utf-8") as fh:
        return {row["Ref"] for row in csv.DictReader(fh)}


@needs_cli
@pytest.mark.parametrize("case", sorted(TOOLS))
def test_tool_output_builds_and_has_its_cpl_row(case, tmp_path, monkeypatch):
    mount = TOOLS[case][2]
    lib_root = tmp_path / "libs"
    mod, out = _generate(case, lib_root)
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(lib_root))
    assert not [w for w in out["warnings"] if "legacy" in w]

    nums = sorted({p.number for p in parse_kicad_mod(mod).pads if p.number})
    pcb = tmp_path / "b.kicad_pcb"
    # R1 is a control: a stock SMD part is in both exports.
    _tool("build_pcb", {"out_path": str(pcb), "spec": {
        "parts": [
            {"ref": "U1", "value": "v", "symbol": "Connector_Generic:Conn_01x02",
             "footprint": f"{mod.parent.stem}:{mod.stem}"},
            {"ref": "R1", "value": "1k", "footprint": "0603"}],
        "nets": [{"name": "A", "nodes": [["U1", nums[0]], ["R1", "1"]]},
                 {"name": "B", "nodes": [["U1", nums[1]], ["R1", "2"]]}]}})

    assert _cpl_refs(pcb, smd_only=False) == {"U1", "R1"}
    assert _cpl_refs(pcb, smd_only=True) == ({"U1", "R1"} if mount == "smd" else {"R1"})


@needs_cli
@pytest.mark.parametrize("case", sorted(TOOLS))
def test_tool_output_is_current_format_and_states_its_mount(case, tmp_path):
    mod, _out = _generate(case, tmp_path)
    assert mod.read_text(encoding="utf-8").startswith("(footprint ")
    assert parse_kicad_mod(mod).attr == TOOLS[case][2]


# --- the generators themselves (no kicad-cli) --------------------------------

_SOD = {"body_length_mm": 2.7, "body_width_mm": 1.6, "pad_length_mm": 0.9,
        "pad_width_mm": 1.2, "pad_pitch_mm": 3.3}
GENERATORS = {
    "twopad": (lambda: G.twopad(name="x", **_TWOPAD), "smd"),
    "sod": (lambda: G.sod(name="x", **_SOD), "smd"),
    "do214": (lambda: G.do214(name="x", **_SOD), "smd"),
    "soic": (lambda: G.soic(name="x", **_SOIC8), "smd"),
    "qfn": (lambda: G.qfn(name="x", **_QFN16), "smd"),
    "lqfp": (lambda: G.lqfp(name="x", **{k: v for k, v in _QFN16.items()
                                         if k != "ep_size_mm"}), "smd"),
    "sot23": (lambda: G.sot23(
        name="x", pin12_span_mm=1.9, row_span_mm=2.2, pad_length_mm=1.0,
        pad_width_mm=0.6, body_length_mm=2.9, body_width_mm=1.3), "smd"),
    "bga": (lambda: G.bga(
        name="x", rows=4, cols=4, pitch_mm=0.8, ball_diameter_mm=0.4), "smd"),
    "land_pattern": (G.vqfn_rhl0020a, "smd"),
    "dip": (lambda: G.dip(
        name="x", pincount=8, pitch_mm=2.54, row_spacing_mm=7.62,
        pad_diameter_mm=1.6, drill_diameter_mm=0.8, body_length_mm=9.27,
        body_width_mm=6.35), "through_hole"),
    "to92": (lambda: G.to92(
        name="x", pitch_mm=1.27, pad_diameter_mm=1.05, drill_diameter_mm=0.75,
        body_length_mm=4.8, body_width_mm=3.8), "through_hole"),
    "to220": (lambda: G.to220(
        name="x", pitch_mm=2.54, pad_diameter_mm=1.9, drill_diameter_mm=1.1,
        body_length_mm=10.0, body_width_mm=4.6), "through_hole"),
    "to252": (lambda: G.to252(
        name="x", lead_pincount=2, lead_pitch_mm=4.57, lead_pad_length_mm=2.2,
        lead_pad_width_mm=1.2, tab_pad_length_mm=6.4, tab_pad_width_mm=5.8,
        tab_to_lead_span_mm=6.0, body_length_mm=6.5, body_width_mm=6.1), "smd"),
    "pin_header_2x5": (lambda: C.pin_header(name="x", rows=2, cols=5), "through_hole"),
    "pin_header_smt": (lambda: C.pin_header_smt(name="x", cols=4), "smd"),
    "jst_gh": (lambda: C.jst(name="x", series="GH", pincount=3), "smd"),
    "screw_terminal": (lambda: C.screw_terminal(name="x", pincount=2), "through_hole"),
    "ffc": (lambda: C.ffc_fpc(name="x", pincount=6, pitch_mm=0.5), "smd"),
    "usb_c_16": (lambda: C.usb_c_receptacle_usb2_16p(name="x"), "smd"),
    "usb_c_24": (lambda: C.usb_c_receptacle_usb3_24p(name="x"), "smd"),
}


@pytest.mark.parametrize("name", sorted(GENERATORS))
def test_every_generator_sets_its_mount(name):
    build, mount = GENERATORS[name]
    assert build().attribute == mount


def _fp(*pads: tuple[str, str]) -> Footprint:
    fp = Footprint("m")
    for i, (number, kind) in enumerate(pads):
        drill = {} if kind == Pad.TYPE_SMT else {"drill": 0.5}
        layers = Pad.LAYERS_SMT if kind == Pad.TYPE_SMT else Pad.LAYERS_THT
        fp.append(Pad(number=number, type=kind, shape=Pad.SHAPE_CIRCLE,
                      at=[i * 2, 0], size=[1, 1], layers=layers, **drill))
    return fp


_S, _T, _N = Pad.TYPE_SMT, Pad.TYPE_THT, Pad.TYPE_NPTH


@pytest.mark.parametrize(("pads", "mount"), [
    ([("1", _S), ("2", _S)], "smd"),
    ([("1", _T), ("2", _T)], "through_hole"),
    # An exposed pad's thermal vias share its number: still SMD.
    ([("1", _S), ("2", _S), ("3", _S), *[("3", _T)] * 9], "smd"),
    # Plated shell legs, many holes, one number.
    ([("1", _S), ("2", _S), *[("SH", _T)] * 6], "smd"),
    # A THT part with one SMD tab, and a tie: needs the wave / hand line.
    ([("1", _T), ("2", _T), ("3", _S)], "through_hole"),
    ([("1", _T), ("2", _S)], "through_hole"),
    # Mechanical holes and unnumbered pads have no vote beside real pins ...
    ([("1", _S), ("", _N), ("", _N), ("", _T)], "smd"),
    # ... and decide only when they are all there is.
    ([("", _T)], "through_hole"),
    ([("", _N)], None),
    ([], None),
])
def test_mount_type_is_read_off_the_pads(pads, mount):
    assert library.mount_type(_fp(*pads)) == mount


def test_an_attribute_the_generator_set_is_kept():
    fp = _fp(("1", _S))
    fp.attribute = "virtual"
    assert library.with_mount_attr(fp).attribute == "virtual"


# --- the shared upgrade helper ----------------------------------------------


@needs_cli
@pytest.mark.parametrize("name", sorted(GENERATORS))
def test_kicad_saves_every_pad_as_it_was_written(name, tmp_path):
    mod = library.save_to_pretty(GENERATORS[name][0](), tmp_path / "a.pretty", "p")
    before = parse_kicad_mod(mod).pads
    done = subprocess.run(["kicad-cli", "fp", "upgrade", "--force", str(mod.parent)],
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    assert '(generator "pcbnew")' in mod.read_text(encoding="utf-8")
    after = parse_kicad_mod(mod).pads

    def key(p):
        return (p.number, p.pad_type, p.shape, p.position_mm, p.size_mm,
                p.rotation_deg, p.drill_mm or 0.0, sorted(p.layers))
    assert sorted(map(key, after)) == sorted(map(key, before))


@needs_cli
def test_upgrade_leaves_the_rest_of_the_library_alone(tmp_path):
    """The out_dir may be the user's own library; only the new file changes."""
    lib = tmp_path / "mine.pretty"
    other = library.save_to_pretty(G.twopad(name="other", **_TWOPAD), lib)
    broken = lib / "broken.kicad_mod"
    broken.write_text("(module broken (layer F.Cu", encoding="utf-8")
    before = other.read_bytes(), broken.read_bytes()
    out = _tool("generate_footprint_soic", {"name": "new", "out_dir": str(lib), **_SOIC8})
    assert Path(out["path"]).read_text(encoding="utf-8").startswith('(footprint "new"')
    assert (other.read_bytes(), broken.read_bytes()) == before
    assert sorted(p.name for p in lib.iterdir()) == [
        "broken.kicad_mod", "new.kicad_mod", "new.provenance.json", "other.kicad_mod",
        "other.provenance.json"]


@pytest.mark.parametrize("case", ["twopad", "soic", "qfn_ep", "dip", "jst"])
def test_a_generator_needs_no_kicad_cli(case, tmp_path, monkeypatch):
    import kicad_mcp.cli as cli_mod

    class _NoCli:
        def __init__(self):
            msg = "kicad-cli not found"
            raise FileNotFoundError(msg)

    monkeypatch.setattr(cli_mod, "KiCadCli", _NoCli)
    mod, out = _generate(case, tmp_path)
    assert not [w for w in out["warnings"] if "kicad-cli" in w], out
    assert mod.read_text(encoding="utf-8").startswith("(footprint ")
    assert re.search(r"\(attr (smd|through_hole)\)", mod.read_text(encoding="utf-8"))
    json.dumps(out)
