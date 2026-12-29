"""First drawings for :mod:`.antenna_kit_geometry`: a board and a band in, a spec out (#1085).

Each starter puts one known structure in a strip without ground at the far end of the board
(``y`` over ``g``) and returns the JSON a caller may tune as it is or redraw. The lengths are
rules of thumb, good to 10 or 20 %: the solve is what settles them.

* ``ifa``: an inverted-F, its arm hung with limbs when the board is too narrow for it. The
  default: matched by its tap, no parts.
* ``loop``: half a wave folded from the feed to the ground. No open end, so a hand or a
  housing moves it less; it needs about twice the ``ifa``'s length.
* ``inverted_l``: one arm, no short. Low resistance, so it wants matching parts.
* ``element``: a wide plate that does not resonate at all. It drives the ground, which
  radiates, behind matching parts: what is left when the strip is too small for a length.
"""
from __future__ import annotations

import math

__all__ = ["STARTERS", "starter"]

_C_MM = 299_792_458e3
#: An arm's length over a free-space quarter wave: from the tuned 2.44 GHz inverted-F of
#: #924 on 1.6 mm FR4, 24.1 mm against 30.7.
_SHORTENING = 0.785
#: The feed's distance from the short, of the arm's whole length.
_TAP = 0.17
#: What a millimetre of hanging limb is worth, of a millimetre of straight arm
#: (``ifa_geometry._MEANDER_LIMB_ETA``).
_LIMB = 0.448
#: The pad that joins the antenna to the feed or the ground, and the ground's landing.
_JOIN, _LAND = 0.5, 1.2
#: Lowest a limb or a leg comes to the ground's edge.
_LOW = 1.5
_FEED_MM = 10.0


def _base(board_mm: list, depth: float, substrate: str | dict, w: float) -> dict:
    """The ground, the strip and what every starter has."""
    return {"board_mm": [float(v) for v in board_mm], "substrate": substrate,
            "params": {"g": round(board_mm[1] - depth, 4), "w": w, "yp": f"max(edge, g-{_FEED_MM})",
                       "line": "max(w50, 0.1)",       # a thin film's 50 ohm is finer than etched
                       "top": "L-edge-w/2"},
            "copper": [{"role": "ground", "layer": "B.Cu",
                        "rect": ["edge", "edge", "W-edge", "g"]}],
            "vias": [], "keepout": [0, "g", "W", "L"]}


def _feed(s: dict, x: str) -> None:
    """The 50 ohm line up to ``x`` at the ground's edge, its last piece as narrow as the
    antenna so that a short can stand beside it. A line too wide to stand there runs beside."""
    s["params"]["xl"] = f"min(max({x}, edge+line/2), W-edge-line/2)"
    s["copper"] += [
        {"role": "feed", "layer": "F.Cu",
         "rect": ["xl-line/2", "yp", "xl+line/2", f"g-{_LAND + .2:g}"]},
        {"role": "feed", "layer": "F.Cu",
         "rect": [f"{x}-w/2", f"g-{_LAND + .4:g}", f"{x}+w/2", "g"]},
        {"role": "pad", "net": "feed", "layer": "F.Cu",
         "rect": [f"{x}-w/2", "g", f"{x}+w/2", f"g+{_JOIN}"]}]
    s["port"] = {"at": ["xl", "yp"], "width_mm": "line", "axis": "x"}


def _short(s: dict, x: str) -> None:
    s["copper"] += [
        {"role": "ground", "layer": "F.Cu", "rect": [f"{x}-0.4", f"g-{_LAND}", f"{x}+0.4", "g"]},
        {"role": "pad", "net": "ground", "layer": "F.Cu",
         "rect": [f"{x}-w/2", "g", f"{x}+w/2", f"g+{_JOIN}"]}]
    s["vias"].append({"at": [x, f"g-{_LAND / 2 + .1:g}"], "net": "ground"})


def _quarter(f0_hz: float) -> float:
    return _SHORTENING * _C_MM / f0_hz / 4


def _need(fine: bool, msg: str) -> None:
    if not fine:
        raise ValueError(msg)


def _ifa(board_mm: list, depth: float, substrate: str | dict, f0_hz: float, edge: float) -> dict:
    w = 0.8 if f0_hz > 1.2e9 else 1.0
    s, width = _base(board_mm, depth, substrate, w), float(board_mm[0])
    height, span = depth - edge - w / 2, width - 2 * edge - w
    tap = max(1.6, _TAP * _quarter(f0_hz))
    p = s["params"]                  # the length that sets the frequency first: see Tuner.centred
    low = _quarter(f0_hz) - tap - 2.0
    if low < height:                 # the strip is taller than this band's antenna
        _need(low >= 2, f"a quarter wave here is {_quarter(f0_hz):.1f} mm: too short to fold")
        height, p["top"] = low, f"g+{low:.2f}"
    arm = _quarter(f0_hz) - height
    _need(span >= 5, f"an inverted-F needs a board {5 + 2 * edge + w:g} mm wide or more")
    tap = min(tap, span / 2)
    ends = {"tap": {"value": round(tap, 2), "min": 1.2, "max": round(min(span / 2, 3 * tap), 2)},
            "xs": "edge+max(w/2, 0.4)", "xf": "xs+tap"}
    _short(s, "xs")
    _feed(s, "xf")
    if arm <= span - 0.5:
        p["arm"] = {"value": round(max(arm, tap + 1.5), 2), "min": round(tap + 1.2, 2),
                    "max": round(span - 0.4, 2)}
        p |= ends
        path = [["xs", f"g+{_JOIN}"], ["xs", "top"], ["xs+arm", "top"]]
    else:
        first = max(2 * tap, 0.15 * span)               # straight past the tap, then the limbs
        reach = height - _LOW
        _need(reach >= 2, f"the {arm:.0f} mm arm needs folding on a {width:g} mm board and a "
                          f"{depth:g} mm strip leaves its limbs {reach:.1f} mm: at least 2")
        extra, room = (arm - (span - 0.4)) / _LIMB, span - 0.4 - first
        n = 2 * max(1, math.ceil(extra / (0.85 * reach) / 2))
        pitch = room / n
        _need(pitch >= w + 0.3, f"{n} limbs of {reach:.1f} mm fold the {arm:.0f} mm arm into "
                                f"{room:.0f} mm only {pitch:.2f} mm apart, needs {w + 0.3:g}: a "
                                "wider board or a deeper strip")
        p |= {"limb": {"value": round(max(1.5, extra / n), 2), "min": 1.0,
                       "max": round(reach, 2)},
              **ends, "x1": f"xs+{first:.2f}", "pitch": round(pitch, 3)}
        path = [["xs", f"g+{_JOIN}"], ["xs", "top"]]
        for i in range(n):
            x = f"x1+{i}*pitch"
            path += [[x, "top" if i % 2 == 0 else "top-limb"],
                     [x, "top-limb" if i % 2 == 0 else "top"]]
        path.append([f"x1+{n}*pitch", "top"])
    s["copper"] += [
        {"role": "radiator", "layer": "F.Cu", "width": "w", "path": path},
        {"role": "radiator", "layer": "F.Cu", "width": "w", "path": [["xf", f"g+{_JOIN}"],
                                                                     ["xf", "top"]]}]
    return s


def _loop(board_mm: list, depth: float, substrate: str | dict, f0_hz: float, edge: float) -> dict:
    w = 0.8
    s, width = _base(board_mm, depth, substrate, w), float(board_mm[0])
    height, span = depth - edge - w / 2, width - 2 * edge - 1.0
    around = 2 * _quarter(f0_hz)
    long = (around - 2 * height + 3) / 2
    _need(height >= 4, f"a loop needs a strip 5 mm deep or more, got {depth:g}")
    _need(long >= 6, f"a {around:.0f} mm loop does not reach across a {depth:g} mm strip and back: "
                     "a shallower strip")
    _need(long <= span, f"a {around:.0f} mm loop is {long:.0f} mm long, the board has {span:.0f}")
    s["params"] |= {
        "xs": "edge+0.5", "xf": "xs+2.2",
        "span": {"value": round(long, 2), "min": 5.0, "max": round(span, 2)},
        "gap": {"value": round(min(3.0, height - _LOW), 2), "min": 1.2,
                "max": round(height - _LOW, 2)}}
    _short(s, "xs")
    _feed(s, "xf")
    s["copper"].append({"role": "radiator", "layer": "F.Cu", "width": "w", "path": [
        ["xs", f"g+{_JOIN}"], ["xs", "top"], ["xs+span", "top"], ["xs+span", "top-gap"],
        ["xf", "top-gap"], ["xf", f"g+{_JOIN}"]]})
    return s


def _inverted_l(board_mm: list, depth: float, substrate: str | dict, f0_hz: float,
                edge: float) -> dict:
    w = 1.5
    s, width = _base(board_mm, depth, substrate, w), float(board_mm[0])
    span = width - 2 * edge - w
    arm = _quarter(f0_hz) - (depth - edge - w / 2)
    _need(arm > 2, f"a {depth:g} mm strip is taller than a quarter wave here: a plain monopole")
    _need(span >= 5, f"an inverted L needs a board {5 + 2 * edge + w:g} mm wide or more")
    _need(arm <= 2 * span, f"the {arm:.0f} mm arm of an inverted L is over twice the {span:.0f} mm "
                           "this board has: 'ifa' folds it, 'element' does without a length")
    short = (arm - min(arm, span - 2)) / _quarter(f0_hz)
    if short > 0.02:
        s["note"] = (f"the arm is cut to the board: a quarter wave takes {arm:.1f} mm and it has "
                     f"{span - 2:.1f}, so "
                     + ("it does not resonate and needs matching parts" if short > 0.1 else
                        f"it resonates about {100 * short / (1 - short):.0f} % high"))
    s["params"] |= {"xf": "edge+max(w/2, line/2)",
                    "arm": {"value": round(min(arm, span - 2), 2), "min": 2.0,
                            "max": round(span - 1.5, 2)}}
    _feed(s, "xf")
    s["copper"].append({"role": "radiator", "layer": "F.Cu", "width": "w", "path": [
        ["xf", f"g+{_JOIN}"], ["xf", "top"], ["xf+arm", "top"]]})
    return s


def _element(board_mm: list, depth: float, substrate: str | dict, f0_hz: float,
             edge: float) -> dict:
    del f0_hz
    s = _base(board_mm, depth, substrate, 1.0)
    room = float(board_mm[0]) - 2 * edge
    _need(depth - edge >= 3, f"an element needs a strip 3.5 mm deep or more, got {depth:g}")
    s["params"] |= {"xf": "edge+max(w/2, line/2)",
                    "wide": {"value": round(min(room, 4 * depth), 2), "min": 4.0,
                             "max": round(room, 2)},
                    "low": {"value": round(min(2.0, depth / 3), 2), "min": 1.0,
                            "max": round(depth - edge - 1.0, 2)}}
    _feed(s, "xf")
    s["copper"] += [
        {"role": "radiator", "layer": "F.Cu",
         "rect": ["xf-w/2", f"g+{_JOIN}", "xf+w/2", "g+low+0.1"]},
        {"role": "radiator", "layer": "F.Cu", "rect": ["edge", "g+low", "edge+wide", "L-edge"]}]
    return s


STARTERS = {"ifa": _ifa, "loop": _loop, "inverted_l": _inverted_l, "element": _element}


def starter(name: str, board_mm: list, depth_mm: float, f0_hz: float,
            substrate: str | dict = "fr4") -> dict:
    """The spec of ``name`` for a strip ``depth_mm`` deep along the board's far end.
    ``ValueError`` when it does not fit, with what it needs."""
    from .antenna_kit_geometry import draw
    from .planar_antenna import resolve_substrate
    if name not in STARTERS:
        msg = f"unknown starter {name!r}; known: {sorted(STARTERS)}"
        raise ValueError(msg)
    edge = resolve_substrate(substrate)["edge_mm"]
    spec = {"name": name, **STARTERS[name](board_mm, depth_mm, substrate, f0_hz, edge)}
    draw(spec, f0_hz)
    return spec
