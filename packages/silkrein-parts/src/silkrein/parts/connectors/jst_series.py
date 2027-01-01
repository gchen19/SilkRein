"""JST top-entry surface-mount lands, per series (SR-3065).

Every number of PH / SH / GH / ZH is from JST's own catalogue drawing ("PC
board layout", component side) and equals KiCad 10's stock ``Connector_JST``
``*_Vertical`` footprint at every pin count stock has, except where a comment
says the drawing leaves it open and stock is the source. jst-mfg.com refuses
automated downloads, so the drawings were read from public copies:

* PH  ePH.pdf (2012): LCSC C160354, pages 1 and 3
* SH  eSH.pdf, "SR/SZ" (2010): LCSC C160390, pages 1 and 3
* GH  eGH.pdf (2017): LCSC C161692, pages 1 and 2
* ZH  eZH.pdf (2018): LCSC C265083, pages 1 and 3
* XH  eXH.pdf (2021): pcb.mit.edu/labs/lab_01_KiCAD/eXH.pdf. No top-entry SMT
  part is in it, so there is no XH land here (:func:`xh_refusal`).

JST publishes these dimensions as a guideline ("Contact JST for details").

Origin: the middle of the pads in y, pins at +y, pin 1 at -x — stock's, so a
stock 3D model fits with no offset. Pin 1's side is drawn for PH and GH/ZH
(header views); for SH's SMT header only stock states it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: KLC F5.3: a connector's courtyard clearance (0.25 elsewhere). Stock's too.
JST_CRTYD_CLEARANCE = 0.5
#: The solder tabs' pad number, as stock's ``1MP`` footprints have it.
MOUNT_PAD = "MP"

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class JSTLand:
    """One series' land, in mm. ``tab_dx`` runs from an END PIN's centre to the
    tab centre, so the tabs follow the pin count."""
    mpn: str                      # format string over the pin count ``n``
    circuits: tuple[int, int]     # the pin counts JST makes
    pitch: float
    pad_size: tuple[float, float]
    pad_y: float
    tab_size: tuple[float, float]
    tab_dx: float
    tab_y: float
    body_dx: float                # end pin centre to the housing's end face
    body_y: tuple[float, float]   # the housing's faces

    tab_number = MOUNT_PAD
    courtyard = JST_CRTYD_CLEARANCE

    def tab_x(self, half_row: float, pad_width: float) -> float:
        return half_row + self.tab_dx

    def body(self, half_row: float, pad_width: float, pad_length: float) -> Box:
        hx = half_row + self.body_dx
        return (-hx, self.body_y[0], hx, self.body_y[1])

    def title(self, series: str, n: int) -> str:
        """The part this land is for, or the series when JST has no such part."""
        lo, hi = self.circuits
        return f"JST {series} {self.mpn.format(n=n)}" if lo <= n <= hi else f"JST {series}"


JST_SERIES: dict[str, JSTLand] = {
    # Drawing: lands 1.0 min wide, from <= 2.0 to >= 7.5 behind the wafer's end
    # face; tabs 1.6 x 3.0, 1.6 outside the end pin, 1.0 behind that face.
    # Header 5.0 deep, 2.975 beyond the end pin. Circuits 2-16.
    "PH": JSTLand(
        mpn="B{n}B-PH-SM4-TB", circuits=(2, 16), pitch=2.0,
        pad_size=(1.0, 5.5), pad_y=0.5,
        tab_size=(1.6, 3.0), tab_dx=2.4, tab_y=-1.75,
        body_dx=2.975, body_y=(-4.25, 0.75)),
    # Drawing: lands 0.6 wide, 2.65 to 4.2 from the tabs' outer edge; tabs
    # 1.2 x 1.8, 0.7 outside the end pin, 0.2 past the 2.9-deep outline
    # (B = A + 3.0). Circuits 2-14; stock adds BM15B.
    "SH": JSTLand(
        mpn="BM{n:02d}B-SRSS-TB", circuits=(2, 15), pitch=1.0,
        pad_size=(0.6, 1.55), pad_y=1.325,
        tab_size=(1.2, 1.8), tab_dx=1.3, tab_y=-1.2,
        body_dx=1.5, body_y=(-1.9, 1.0)),
    # Drawing: lands 0.6 wide, 3.9 to 5.6 from the tabs' outer edge; tabs
    # 1.0 x 2.8, 1.35 outside the end pin, 0.3 past the 4.25-deep outline
    # (B = A + 4.5). Circuits 2-15.
    "GH": JSTLand(
        mpn="BM{n:02d}B-GHS-TBT", circuits=(2, 15), pitch=1.25,
        pad_size=(0.6, 1.7), pad_y=1.95,
        tab_size=(1.0, 2.8), tab_dx=1.85, tab_y=-1.4,
        body_dx=2.25, body_y=(-2.5, 1.75)),
    # Drawing: lands 0.7 min wide, from 2.0 behind the wafer face; tabs
    # 1.5 x 2.3, 1.3 outside the end pin, 0.6 behind that face. Header 3.7
    # deep, 2.25 beyond the end pin. Circuits 2-13. The lands' 3.7 LENGTH is
    # stock's: the drawing breaks them off with no dimension (the header's
    # leads end 5.2 behind the wafer face, the lands at 5.7).
    "ZH": JSTLand(
        mpn="B{n}B-ZR-SM4-TF", circuits=(2, 13), pitch=1.5,
        pad_size=(0.7, 3.7), pad_y=0.7,
        tab_size=(1.5, 2.3), tab_dx=2.05, tab_y=-1.4,
        body_dx=2.25, body_y=(-3.15, 0.55)),
}

#: The pin counts of XH's through-hole headers.
_XH_CIRCUITS = (*range(2, 17), 20)


def xh_refusal(pincount: int) -> str:
    """Why there is no land for an XH header (#57), with KiCad's own footprints of the XH
    parts that JST does make, for ``pincount`` pins. JST's catalogue (eXH.pdf) has top entry in
    through-hole only, and SMT in side entry only, with 3, 4 and 6 circuits."""
    no_such = "JST makes no top-entry SMT XH header, so there is no land to generate"
    if pincount not in _XH_CIRCUITS:
        return (f"{no_such}. Its through-hole XH headers have 2 to 16 and 20 pins, not {pincount}; "
                f"KiCad's footprints are named like {_xh_name('B{n}B-XH-A', 4, 'Vertical')}")
    parts = [("top entry, through-hole", _xh_name("B{n}B-XH-A", pincount, "Vertical"))]
    if pincount <= 16:
        parts.append(("side entry, through-hole",
                      _xh_name("S{n}B-XH-A", pincount, "Horizontal")))
    if pincount in (3, 4, 6):
        parts.append(("side entry, SMT",
                      _xh_name("S{n}B-XH-SM4-TB", pincount, "Horizontal", tabs="-1MP")))
    return f"{no_such}. Use KiCad's own footprint of the part you buy: " + "; ".join(
        f"{name} ({what})" for what, name in parts)


def _xh_name(mpn: str, n: int, entry: str, tabs: str = "") -> str:
    return f"Connector_JST:JST_XH_{mpn.format(n=n)}_1x{n:02d}{tabs}_P2.50mm_{entry}"


def jst_land_warnings(series: str, pincount: int, kwargs: dict[str, Any]) -> list[str]:
    """Why the land asked for is not a catalogued part's. ``kwargs`` are the
    generator's: an override keeps every other dimension (``pitch_mm`` moves
    the pins, and the tabs with the end pins), so the result fits no JST part
    of this series."""
    land = JST_SERIES[series]
    out = []
    lo, hi = land.circuits
    if not lo <= pincount <= hi:
        out.append(
            f"JST_{series}: JST makes {land.mpn.format(n=lo)} to "
            f"{land.mpn.format(n=hi)}; {pincount} pins is extrapolated and "
            f"fits no part")
    drawn = {"pitch_mm": land.pitch, "pad_width_mm": land.pad_size[0],
             "pad_length_mm": land.pad_size[1], "include_mount_tabs": True}
    for key, value in drawn.items():
        got = kwargs.get(key)
        if got is not None and got != value:
            out.append(
                f"JST_{series}: {key}={got} is not the {value} of "
                f"{land.mpn.format(n=lo)} and its series; the land is not "
                f"a catalogued part's")
    return out


__all__ = ["JST_CRTYD_CLEARANCE", "JST_SERIES", "MOUNT_PAD", "jst_land_warnings", "xh_refusal"]
