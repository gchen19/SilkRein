"""Which laminate an antenna verdict is graded on (#717).

The gate solves a board file, so it used to grade the laminate that file declares.
That is what the designer drew for, and not always what the fab builds: a board
declared as 0.8 mm of εr 4.4 is ordered as "0.8 mm" and comes back as 0.73 mm of
εr 4.5, because a fab's thickness counts the copper. On one inverted-F board that
moved the verdict from pass to fail (PR 654: -11.02 dB against -9.15 dB).

``stackup=<fab profile>`` grades the fab's published laminate instead. The gate then
solves a copy of the board whose ``(stackup)`` holds the fab's copper and dielectric
rows (:func:`write_board`): copper, outline, mask and everything else is the board's.
Every result says which laminate it was graded on, under ``stackup``.

**Where the figures come from.** The profile's published stackups
(``fab_stackups.json``) for the board's copper count. JLCPCB prints no table for two
layers, only a dielectric constant, the finished thicknesses it builds and their
tolerance (``fab_data/jlcpcb.toml``); its two-layer entry is derived from those, and
:func:`offered` derives the other thicknesses in the same way. A published figure
that does not exist is not made up: a layer count without a stackup is refused, and
the loss tangent, which most fabs do not state, stays the board's own.

**Corners.** :meth:`FabLaminate.corners` are the ends of the published thickness
tolerance, and of a permittivity tolerance where there is one. No fab in the catalog
publishes that, so it is the caller's to state (``epsilon_r_tolerance``).
"""
from __future__ import annotations

import re
import shutil
from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import product
from pathlib import Path
from typing import Any

from silkrein.core import sexpr
from silkrein.core.analysis.board_stackup import safe_resolve_board_stackup
from silkrein.core.analysis.tline import dielectric_layer_sexpr
from silkrein.core.authoring.board_spec_fabs import get_fab_profile
from silkrein.core.authoring.fab_capabilities import published
from silkrein.core.authoring.fab_stackup_catalog import (
    CatalogStackup,
    compare_with_catalog,
    get_stackup,
)
from silkrein.core.pad_copper import _balanced_end

BOARD = "board"
FAB = "fab_profile"
DIR_SUFFIX = ".antenna_stackups"
_KEYS = {"fab_profile", "entry", "finished_thickness_mm", "epsilon_r_tolerance"}
#: JLCPCB's split between a tolerance in percent and one in mm.
_THIN_MM = 1.0
_EQ_MM = 1e-6


@dataclass(frozen=True)
class FabLaminate:
    """One published build of a fab, for the board's copper count."""

    profile: str
    entry: CatalogStackup
    #: Published ± on the finished board, mm.
    tolerance_mm: float
    #: ± on the relative permittivity, and who stated it; ``None`` when nobody did.
    epsilon_r_tolerance: float | None = None
    epsilon_r_basis: str = "the fab publishes no tolerance for it, and none was given"
    #: Set where the fab does not publish a loss tangent and the board declares one.
    board_loss_tangent: float | None = None

    def layers(self, thickness: int = 0, permittivity: int = 0) -> list:
        """The stackup, top to bottom, at one end (-1 / +1) of each tolerance."""
        rows = [r for r in self.entry.rows if r["kind"] == "dielectric"]
        heights = [sum(float(p["thickness_mm"]) for p in r["plies"]) for r in rows]
        # a tolerance per ply where the fab has them, else the board's, shared out
        own = [[p.get("tolerance_mm") for p in r["plies"]] for r in rows]
        if all(t is not None for ts in own for t in ts):
            swing = [sum(ts) for ts in own]
        else:
            swing = [self.tolerance_mm * h / sum(heights) for h in heights]
        assumed = [d["assumed"] for d in self.entry.layer_rows() if d["kind"] == "dielectric"]
        out, k = [], 0
        for ly in self.entry.to_layers():
            if ly.kind != "dielectric":
                out.append(ly)
                continue
            loss = ly.loss_tangent
            if self.board_loss_tangent and (loss is None or "loss_tangent" in assumed[k]):
                loss = self.board_loss_tangent
            out.append(replace(
                ly, thickness_mm=round(ly.thickness_mm + thickness * swing[k], 4),
                epsilon_r=round(ly.epsilon_r
                                + permittivity * (self.epsilon_r_tolerance or 0.0), 4),
                loss_tangent=loss))
            k += 1
        return out

    def corners(self) -> Iterator[tuple[str, list]]:
        """``(name, layers)`` at every combination of the tolerances' ends."""
        ends = (-1, 1) if self.epsilon_r_tolerance else (0,)
        names = {-1: "_low_er", 0: "", 1: "_high_er"}
        for h, e in product((-1, 1), ends):
            yield ("thin" if h < 0 else "thick") + names[e], self.layers(h, e)

    def to_dict(self, board: Any) -> dict:
        """The result's ``stackup`` block. ``board`` is the file's own stackup."""
        e = self.entry
        match = compare_with_catalog(board.layers, [e])
        return {
            "source": FAB, "fab_profile": self.profile, "entry": e.name,
            "layers": layer_dicts(self.layers()),
            "finished_thickness_mm": e.finished_thickness_mm,
            "thickness_tolerance_mm": round(self.tolerance_mm, 4),
            "epsilon_r_tolerance": self.epsilon_r_tolerance,
            "epsilon_r_tolerance_basis": self.epsilon_r_basis,
            "source_url": e.source_url, "retrieved": e.retrieved,
            "not_published": [
                {**a, "value": self.board_loss_tangent, "basis": "the board file declares it"}
                if a["field"] == "loss_tangent" and self.board_loss_tangent else a
                for a in e.assumed_summary()],
            "board_file": {"source": board.source, "layers": layer_dicts(board.layers),
                           "thickness_mm": board.board_thickness_mm},
            "differs_from_board_file": match["deltas"],
        }


def layer_dicts(layers: Any) -> list[dict]:
    """The copper and dielectric rows of a stackup, for a result."""
    return [{"name": ly.name, "thickness_mm": ly.thickness_mm, **(
        {"epsilon_r": getattr(ly, "epsilon_r", None) or getattr(ly, "eps_r", None),
         "loss_tangent": ly.loss_tangent} if ly.kind == "dielectric" else {})}
        for ly in layers]


def board_record(pcb_path: Path | str) -> dict:
    """The ``stackup`` block of a verdict on the board file's own laminate;
    ``source`` is ``assumed_default`` when the file declares none."""
    st = safe_resolve_board_stackup(pcb_path)
    return {"source": st.source, "layers": layer_dicts(st.layers),
            "finished_thickness_mm": st.board_thickness_mm,
            **({"note": st.note} if st.note else {})}


# --- choosing the fab's build -------------------------------------------------


def _at_thickness(profile: Any, base: CatalogStackup, total: float) -> CatalogStackup:
    """``base``, a two-layer entry whose core is derived, at another finished
    thickness the fab builds: the core is what the copper leaves of it."""
    copper = sum(float(r["thickness_mm"]) for r in base.rows if r["kind"] == "copper")
    core = round(total - copper, 4)
    pct = published(profile, "board_thickness_tolerance_pct")
    thin = published(profile, "board_thickness_tolerance_under_1mm_mm")
    tol = thin if total < _THIN_MM - _EQ_MM else pct and total * pct / 100.0
    if not tol:
        msg = f"{profile.key} publishes no thickness tolerance for {total:g} mm"
        raise ValueError(msg)
    rows = tuple(r if r["kind"] == "copper" else {
        **r, "plies": [{**r["plies"][0], "thickness_mm": core}],
        "thickness_basis": f"derived: {total:g} mm finished - {copper:g} mm copper"}
        for r in base.rows)
    return replace(base, name=f"{base.name} at {total:g} mm", finished_thickness_mm=total,
                   thickness_tolerance_mm=round(tol, 4), rows=rows, notes=())


def offered(profile: Any, copper_layers: int) -> list[CatalogStackup]:
    """The fab's published builds with ``copper_layers``, its default first."""
    entries = [get_stackup(n) for n in profile.offered_stackups.get(copper_layers, ())]
    # A fab with no table for two layers: its entry is derived from the finished
    # thickness, and so are the others it says it builds.
    if copper_layers == 2 and entries and any(r.get("thickness_basis") for r in entries[0].rows):
        have = {e.finished_thickness_mm for e in entries}
        entries += [_at_thickness(profile, entries[0], t)
                    for t in published(profile, "standard_thicknesses_mm") or ()
                    if all(abs(t - h) > _EQ_MM for h in have)]
    return entries


def _pick(entries: list, *, entry: str | None, finished: float | None,
          board_mm: float | None, key: str) -> CatalogStackup:
    """The build an order for this board gets, or a refusal that lists them."""
    choices = "; ".join(f"{e.name} ({e.finished_thickness_mm:g} mm)" for e in entries)
    if entry is not None:
        entries = [e for e in entries if e.name == entry]
        if not entries:
            msg = f"{key} publishes no stackup {entry!r} for this layer count: {choices}"
            raise ValueError(msg)
    if finished is not None:
        hits = [e for e in entries if abs(e.finished_thickness_mm - finished) <= _EQ_MM]
        if not hits:
            msg = f"{key} publishes no build {finished:g} mm thick here: {choices}"
            raise ValueError(msg)
        return hits[0]
    if entry is not None:
        return entries[0]
    if board_mm is None:
        msg = (f"the board file gives no thickness, so which of {key}'s builds it is ordered "
               f"as is not known: pass finished_thickness_mm. Published: {choices}")
        raise ValueError(msg)
    off = {e.name: abs(e.finished_thickness_mm - board_mm) for e in entries
           if abs(e.finished_thickness_mm - board_mm) <= e.thickness_tolerance_mm + _EQ_MM}
    best = [e for e in entries if e.name in off and off[e.name] <= min(off.values()) + _EQ_MM]
    if not best or len({e.finished_thickness_mm for e in best}) > 1:
        why = "is between two of" if best else "is not one of"
        msg = (f"the board file is {board_mm:g} mm thick, which {why} {key}'s builds: "
               f"pass finished_thickness_mm. Published: {choices}")
        raise ValueError(msg)
    return best[0]


def _permittivity_tolerance(entry: CatalogStackup, given: float | None) -> dict:
    if given is not None:
        lowest = min(ly.epsilon_r for ly in entry.to_layers() if ly.kind == "dielectric")
        if isinstance(given, bool) or not 0 < given < lowest - 1.0:
            msg = f"epsilon_r_tolerance must be a plus/minus in εr, over 0 and under {lowest - 1:g}"
            raise ValueError(msg)
        return {"epsilon_r_tolerance": float(given), "epsilon_r_basis": "stated by the caller"}
    own = [p.get("epsilon_r_tolerance") for r in entry.rows if r["kind"] == "dielectric"
           for p in r["plies"]]
    if any(v is None for v in own):
        return {}
    return {"epsilon_r_tolerance": float(max(own)), "epsilon_r_basis": "published by the fab"}


def fab_laminate(pcb_path: Path | str, stackup: Any) -> FabLaminate | None:
    """The laminate ``stackup`` names, or ``None`` for the board file's own.

    ``stackup`` is ``"board"``, a fab profile's name, or ``{"fab_profile"[, "entry",
    "finished_thickness_mm", "epsilon_r_tolerance"]}``. Without ``entry`` and
    ``finished_thickness_mm`` it is the published build nearest the thickness in the
    file, if the file's is within that build's tolerance. Raises ``ValueError`` when
    the profile publishes nothing that fits."""
    if stackup is None or stackup == BOARD:
        return None
    ask = {"fab_profile": stackup} if isinstance(stackup, str) else stackup
    if not isinstance(ask, dict) or not ask.get("fab_profile") or set(ask) - _KEYS:
        msg = (f"stackup must be 'board', a fab profile key, or a dict of {sorted(_KEYS)} "
               f"with fab_profile in it; got {stackup!r}")
        raise ValueError(msg)
    board = safe_resolve_board_stackup(pcb_path)
    n = len(board.copper_layers)
    profile = get_fab_profile(ask["fab_profile"], layers=n)
    entries = offered(profile, n)
    if not entries:
        msg = (f"{profile.key} has no published {n}-layer stackup, so there is no fab laminate "
               f"to grade this board on: use stackup='board' with the fab's figures in the file")
        raise ValueError(msg)
    entry = _pick(entries, entry=ask.get("entry"), finished=ask.get("finished_thickness_mm"),
                  board_mm=board.board_thickness_mm, key=profile.key)
    declared = [ly.loss_tangent for ly in board.layers
                if ly.kind == "dielectric" and ly.loss_tangent] if not board.assumed else []
    return FabLaminate(profile.key, entry, entry.thickness_tolerance_mm,
                       board_loss_tangent=max(declared, default=None),
                       **_permittivity_tolerance(entry, ask.get("epsilon_r_tolerance")))


# --- writing it into a copy of the board ---------------------------------------


def _row(ly: Any) -> str:
    if ly.kind == "copper":
        return (f'\t\t\t(layer {sexpr.quote(ly.name)} (type "copper") '
                f'(thickness {ly.thickness_mm:g}))')
    return dielectric_layer_sexpr(
        ly.name, thickness_mm=ly.thickness_mm, epsilon_r=ly.epsilon_r,
        loss_tangent=ly.loss_tangent, material=ly.material,
        dielectric_type=ly.dielectric_type or "core")


def _child(text: str, tag: str, start: int, end: int) -> tuple[int, int] | None:
    """The span of the first ``(tag …)`` directly inside ``text[start:end]``."""
    at = text.index("(", start) + 1
    while (at := text.find("(", at, end)) != -1:
        stop = _balanced_end(text, at)
        if re.match(rf"\({tag}[\s)]", text[at:at + len(tag) + 2]):
            return at, stop
        at = stop
    return None


def with_stackup(text: str, layers: list) -> str:
    """The board ``text`` with ``layers`` as its copper and dielectric rows. Its mask,
    paste and silkscreen rows stay, and so does all else but the board thickness."""
    rows = "\n".join(_row(ly) for ly in layers).lstrip("\t")
    total = sum(ly.thickness_mm for ly in layers)
    whole = (text.index("(kicad_pcb"), len(text))
    setup = _child(text, "setup", *whole)
    stack = _child(text, "stackup", *setup) if setup else None
    if stack:
        spans, at = [], text.index("(", stack[0]) + 1
        while (at := text.find("(", at, stack[1])) != -1:
            stop = _balanced_end(text, at)
            if re.match(r'\(layer\s+"?(?:[\w&]+\.Cu\b|dielectric)', text[at:stop]):
                spans.append((at, stop))
            at = stop
        a, b = (spans[0][0], spans[-1][1]) if spans else (stack[1] - 1, stack[1] - 1)
        text = text[:a] + rows + text[b:]
    elif setup:
        text = f"{text[:setup[1] - 1]}\n\t\t(stackup\n\t\t\t{rows}\n\t\t)\n\t{text[setup[1] - 1:]}"
    else:
        end = _balanced_end(text, whole[0]) - 1
        table = _child(text, "layers", *whole)
        at = table[1] if table else end
        text = f"{text[:at]}\n\t(setup\n\t\t(stackup\n\t\t\t{rows}\n\t\t)\n\t)\n{text[at:]}"
    general = _child(text, "general", text.index("(kicad_pcb"), len(text))
    if general:
        body = text[general[0]:general[1]]
        text = (text[:general[0]] + re.sub(r"\(thickness [^)]*\)", f"(thickness {total:g})", body)
                + text[general[1]:])
    return text


def write_board(pcb_path: Path | str, layers: list, name: str) -> Path:
    """The board with ``layers`` as its laminate, in a directory of its own beside it,
    with the project files its net classes are read from. A copy to solve, not a design
    to keep: it is written again by every call."""
    src = Path(pcb_path)
    out = src.with_name(src.stem + DIR_SUFFIX) / re.sub(r"[^\w.+-]+", "_", name) / src.name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(with_stackup(src.read_text(encoding="utf-8"), layers), encoding="utf-8")
    for ext in (".kicad_pro", ".kicad_dru"):
        if src.with_suffix(ext).exists():
            shutil.copyfile(src.with_suffix(ext), out.with_suffix(ext))
        else:
            out.with_suffix(ext).unlink(missing_ok=True)
    return out


def solved_board(pcb_path: Path, laminate: FabLaminate | None) -> tuple[Path, dict]:
    """The file to solve and the result's ``stackup`` block: the board itself, or a
    copy of it with the fab's laminate."""
    if laminate is None:
        return pcb_path, board_record(pcb_path)
    layers = laminate.layers()
    out = write_board(pcb_path, layers, laminate.entry.name)
    loss = max((ly.loss_tangent for ly in layers if ly.loss_tangent), default=None)
    return out, {**laminate.to_dict(safe_resolve_board_stackup(pcb_path)),
                 "solved_board": str(out), "loss_tangent": loss}


def graded_tan_delta(recorded: dict, declared: float | None) -> float | None:
    """The tan δ a recorded verdict had to use: the fab laminate's when it was graded
    on one, else ``declared``, what the board declares now."""
    stack = recorded.get("stackup") or {}
    return stack.get("loss_tangent") if stack.get("source") == FAB else declared
