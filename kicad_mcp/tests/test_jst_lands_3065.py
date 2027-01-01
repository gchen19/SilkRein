"""SR-3065 — a generated JST header has its named part's land.

``_JST_SERIES`` said "per JST official drawings" and cited a through-hole PH
part; its lands fit no JST part (pins 1.7-2.5 mm short on ZH / PH, tabs up to
1.85 mm off). Each of PH / SH / GH / ZH is held to

* JST's drawing — a table of the drawing's own numbers, below;
* KiCad's stock footprint, at every pin count stock has.

XH has no such part: the family is refused, and KiCad's own footprints are named (#57).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring import library_footprint
from kicad_mcp.authoring.pcb_writer import build_pcb
from kicad_mcp.connectors import generate_connector, supported_families
from kicad_mcp.connectors import generators as C
from kicad_mcp.footprints import save_to_pretty
from kicad_mcp.footprints.parse import parse_kicad_mod

from .test_connector_courtyard_pin1_2694 import _bbox, _inset, _layer_pts

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not installed")

#: Pad centres and sizes must agree with stock and the drawing to this (mm).
#: JST's own land tolerance is +-0.05 (centres) / +-0.1; this is float noise.
TOL_MM = 1e-3

# JST's "PC board layout", top entry, component side. y is measured from
# ``datum``: the tabs' outer edge (SH, GH) or the wafer's end face (PH, ZH).
#   tab: (gap from the end pin's centre, width, near y, far y)
#   pin: (width, near y, far y, pitch)
DRAWING = {
    "PH": {"tab": (1.6, 1.6, 1.0, 4.0), "pin": (1.0, 2.0, 7.5, 2.0)},
    "SH": {"tab": (0.7, 1.2, 0.0, 1.8), "pin": (0.6, 2.65, 4.2, 1.0)},
    "GH": {"tab": (1.35, 1.0, 0.0, 2.8), "pin": (0.6, 3.9, 5.6, 1.25)},
    # Far y of ZH's pins is stock's: the drawing breaks the lands off.
    "ZH": {"tab": (1.3, 1.5, 0.6, 2.9), "pin": (0.7, 2.0, 5.7, 1.5)},
}
#: The catalogues' circuit counts (SH: 2-14 drawn, 15 in stock only).
CIRCUITS = {"PH": (2, 16), "SH": (2, 15), "GH": (2, 15), "ZH": (2, 13)}
STOCK = {"PH": "JST_PH_B{n}B-PH-SM4-TB_1x{n:02d}-1MP_P2.00mm_Vertical",
         "SH": "JST_SH_BM{n:02d}B-SRSS-TB_1x{n:02d}-1MP_P1.00mm_Vertical",
         "GH": "JST_GH_BM{n:02d}B-GHS-TBT_1x{n:02d}-1MP_P1.25mm_Vertical",
         "ZH": "JST_ZH_B{n}B-ZR-SM4-TF_1x{n:02d}-1MP_P1.50mm_Vertical"}
EVERY_PART = [(s, n) for s, (lo, hi) in CIRCUITS.items() for n in range(lo, hi + 1)]


def _stock_pretty() -> Path:
    for root in library_footprint.footprint_search_roots():
        path = Path(root) / "Connector_JST.pretty"
        if path.is_dir():
            return path
    pytest.skip("stock Connector_JST library not installed")


def _save(series: str, n: int, tmp_path: Path, **kw) -> Path:
    return save_to_pretty(C.jst(name="j", series=series, pincount=n, **kw),
                          tmp_path / "j.pretty", "j")


def _pads(mod: Path) -> list[tuple]:
    return sorted((p.number, *p.position_mm, *p.size_mm, p.pad_type,
                   tuple(sorted(p.layers))) for p in parse_kicad_mod(mod).pads)


def _assert_pads(got: list[tuple], want: list[tuple]) -> None:
    assert [(p[0], *p[5:]) for p in got] == [(p[0], *p[5:]) for p in want]
    for g, w in zip(got, want, strict=True):
        assert g[1:5] == pytest.approx(w[1:5], abs=TOL_MM), g[0]


@pytest.mark.parametrize(("series", "n"), EVERY_PART)
def test_lands_are_the_drawings(series, n, tmp_path):
    gap, tab_w, tab_near, tab_far = DRAWING[series]["tab"]
    pin_w, pin_near, pin_far, pitch = DRAWING[series]["pin"]
    # Stock's origin: midway between the first and last copper in y.
    mid = (min(tab_near, pin_near) + pin_far) / 2
    end = (n - 1) * pitch / 2
    smd = ("smd", ("F.Cu", "F.Mask", "F.Paste"))
    want = [(str(i + 1), i * pitch - end, (pin_near + pin_far) / 2 - mid,
             pin_w, pin_far - pin_near, *smd) for i in range(n)]
    want += [("MP", sx * (end + gap + tab_w / 2), (tab_near + tab_far) / 2 - mid,
              tab_w, tab_far - tab_near, *smd) for sx in (-1, 1)]
    _assert_pads(_pads(_save(series, n, tmp_path)), sorted(want))


@pytest.mark.parametrize(("series", "n"), EVERY_PART)
def test_lands_are_stocks(series, n, tmp_path):
    stock = _stock_pretty() / f"{STOCK[series].format(n=n)}.kicad_mod"
    mod = _save(series, n, tmp_path)
    _assert_pads(_pads(mod), _pads(stock))
    assert parse_kicad_mod(mod).attr == parse_kicad_mod(stock).attr == "smd"


@pytest.mark.parametrize("series", sorted(CIRCUITS))
def test_stock_has_no_part_outside_the_circuit_range(series):
    head, _, rest = STOCK[series].partition("{n")
    tail = rest.partition("}")[2].partition("_1x")[0]
    counts = {int(m.group(1)) for p in _stock_pretty().glob("*.kicad_mod")
              if (m := re.match(rf"{head}(\d+){re.escape(tail)}_1x", p.name))}
    lo, hi = CIRCUITS[series]
    assert counts == set(range(lo, hi + 1))


@pytest.mark.parametrize(("series", "n"), EVERY_PART)
def test_courtyard_and_body_are_stocks(series, n, tmp_path):
    ours = sexpr.load(_save(series, n, tmp_path))
    stock = sexpr.load(_stock_pretty() / f"{STOCK[series].format(n=n)}.kicad_mod")
    assert _bbox(_layer_pts(ours, "F.Fab")) == pytest.approx(
        _bbox(_layer_pts(stock, "F.Fab")), abs=TOL_MM)
    # Stock rounds out to 0.01; ours may also grow over the pin-1 triangle.
    ours_c, stock_c = (_bbox(_layer_pts(t, "F.CrtYd")) for t in (ours, stock))
    assert _inset(ours_c, stock_c) >= -0.01 - 1e-6, (ours_c, stock_c)


@pytest.mark.parametrize(("series", "n"), EVERY_PART)
def test_symbol_pins_and_warnings_of_a_catalogued_part(series, n, tmp_path):
    res = generate_connector(f"JST_{series}", n, out_dir=tmp_path, run_kicad_drc=False)
    assert res.ok and res.warnings == []
    pads = {p.number for p in parse_kicad_mod(res.kicad_mod_path).pads}
    assert pads == {str(i + 1) for i in range(n)} | {"MP"}
    pins = re.findall(r'\(number "([^"]+)"', res.kicad_sym_path.read_text())
    assert pins == [*(str(i + 1) for i in range(n)), "MP"]
    mpn = re.search(r"_(BM?\d+B-[A-Z0-9-]+)_", STOCK[series].format(n=n)).group(1)
    assert f"JST {series} {mpn} {n}-pin" in res.kicad_mod_path.read_text()


@pytest.mark.parametrize("series", sorted(CIRCUITS))
def test_a_pin_count_jst_does_not_make_is_warned(series, tmp_path):
    hi = CIRCUITS[series][1]
    res = generate_connector(f"JST_{series}", hi + 1, out_dir=tmp_path,
                             run_kicad_drc=False)
    assert res.ok
    assert len(res.warnings) == 1 and "fits no part" in res.warnings[0], res.warnings
    assert f"JST {series} {hi + 1}-pin" in res.kicad_mod_path.read_text()  # no MPN


@pytest.mark.parametrize(("kw", "named"), [
    ({"pitch_mm": 2.5}, "pitch_mm"), ({"pad_length_mm": 4.0}, "pad_length_mm"),
    ({"pad_width_mm": 1.2}, "pad_width_mm"),
    ({"include_mount_tabs": False}, "include_mount_tabs")])
def test_an_override_is_warned(kw, named, tmp_path):
    res = generate_connector("JST_PH", 4, out_dir=tmp_path, run_kicad_drc=False, **kw)
    assert res.ok
    assert len(res.warnings) == 1 and named in res.warnings[0], res.warnings
    # The catalogued part's own value is not an override.
    res = generate_connector("JST_PH", 4, out_dir=tmp_path / "same",
                             run_kicad_drc=False, pitch_mm=2.0,
                             include_mount_tabs=True)
    assert res.warnings == []


def test_a_pitch_override_moves_the_pins_and_keeps_the_tab_gap(tmp_path):
    pads = parse_kicad_mod(_save("PH", 4, tmp_path, pitch_mm=2.5)).pads
    xs = [p.position_mm[0] for p in pads if p.number != "MP"]
    assert xs == pytest.approx([-3.75, -1.25, 1.25, 3.75])
    assert max(p.position_mm[0] for p in pads) == pytest.approx(3.75 + 2.4)


# --- XH: no such part (#57) -------------------------------------------------------------

def _stock_xh() -> set[str]:
    return {f"Connector_JST:{p.stem}" for p in _stock_pretty().glob("JST_XH_*.kicad_mod")}


@pytest.mark.parametrize("n", [*range(2, 17), 20])
def test_xh_is_refused_and_kicads_own_footprints_are_named(n, tmp_path):
    res = generate_connector("jst_xh", n, out_dir=tmp_path / "out", run_kicad_drc=False)
    assert not res.ok and res.kicad_mod_path is None and res.kicad_sym_path is None
    assert not (tmp_path / "out").exists()
    assert "JST makes no top-entry SMT XH" in res.error
    named = re.findall(r"Connector_JST:\w[\w.-]+", res.error)
    assert f"Connector_JST:JST_XH_B{n}B-XH-A_1x{n:02d}_P2.50mm_Vertical" in named
    assert any("SM4-TB" in name for name in named) == (n in (3, 4, 6))
    assert set(named) <= _stock_xh()


@pytest.mark.parametrize("n", [1, 17, 24])
def test_xh_with_a_pin_count_jst_does_not_make_says_which_it_makes(n):
    error = generate_connector("JST_XH", n).error
    assert "2 to 16 and 20" in error and "Connector_JST:" in error


def test_the_generator_itself_refuses_xh_too():
    assert "JST_XH" not in supported_families()
    with pytest.raises(ValueError, match=r"no top-entry SMT XH.*B4B-XH-A"):
        C.jst(name="j", series="XH", pincount=4)


@needs_cli
def test_a_board_of_one_part_per_series_is_drc_clean(tmp_path, monkeypatch):
    lib = tmp_path / "jst.pretty"
    parts, nets = [], {}
    for i, series in enumerate(sorted(CIRCUITS)):
        res = generate_connector(f"JST_{series}", 4, out_dir=tmp_path / series)
        assert res.ok and res.warnings == []          # its own footprint DRC too
        lib.mkdir(exist_ok=True)
        shutil.copy(res.kicad_mod_path, lib)
        parts.append({"ref": f"J{i + 1}", "value": series,
                      "footprint": f"jst:JST_{series}_4",
                      "symbol": "Connector_Generic:Conn_01x04",
                      "pcb_at_mm": [60 + 30 * (i % 2), 60 + 25 * (i // 2)]})
        for pin in ("1", "2", "3", "4", "MP"):
            nets.setdefault(f"N{pin}", []).append([f"J{i + 1}", pin])
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path))
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb({"parts": parts, "nets": [
        {"name": k, "nodes": v} for k, v in nets.items()]}, pcb)
    out = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)
    assert [v["type"] for v in json.loads(out.read_text())["violations"]] == []
