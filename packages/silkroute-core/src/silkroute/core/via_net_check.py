"""Does KiCad keep every via a tool wrote on the net it was written with (#264)?

KiCad's DRC cannot be the last check of a via generator. Measured on kicad-cli
10.0.9 with a pad-less GND via and copper of net OTHER:

============================  ==================  =========================
the via's copper touches      re-saved by KiCad   ``kicad-cli pcb drc``
============================  ==================  =========================
a stored OTHER pour fill      **on OTHER**        0 errors, refilled or not
an OTHER pour with no fill    on GND              0 errors (the refill carves)
an OTHER track                on GND              **0 errors**
============================  ==================  =========================

So one test is not enough, and :func:`check_via_nets` runs two:

* **re-save** — a copy of the board goes through ``kicad-cli pcb upgrade --force``
  (load and save, no refill, the input is not touched), and every via's net is
  compared with the net it was written with: the ``renetted`` list;
* **declared-net contact** — the geometry checks :func:`silkroute.core.drc.run_drc`
  merges into its report (:mod:`.drc_track_shorts` and its siblings), here for
  callers that use a bare DRC: a via meeting another net's track, via, pad or
  copper graphic: the ``contacts`` list.

A via that touches a foreign fill AND its own net's copper is kept on its own
net and reported by KiCad as ``clearance``; that is DRC's to say, not this check's.

A generator calls :func:`check_via_nets` with the board it read as ``baseline``,
so only the vias it added count against it, then :func:`attach`.
"""
from __future__ import annotations

import math
import tempfile
from pathlib import Path
from typing import Any

from . import sexpr
from .unrun_check import unrun

#: Two vias this close (mm) are the same via before and after a re-save.
_SAME_PLACE_MM = 0.0011

#: The ``error`` key :func:`attach` writes on a tool's result.
ERROR_KEY = "via_net_changed"


def _read_vias(text: str) -> list[dict[str, Any]]:
    """``[{at, net, uuid, r}]`` of every board-level via, in either net dialect."""
    from .analysis.pdn_parse import _net_name_of, _net_tables
    from .drc_track_shorts import without_zones

    doc = sexpr.loads(without_zones(text))
    names = _net_tables(doc)[0]
    out = []
    for node in doc:
        at = sexpr.first(node, "at") if sexpr.tag_of(node) == "via" else None
        if at is None or len(at) < 3:
            continue
        uuid = sexpr.value_of(node, "uuid", None) or sexpr.value_of(node, "tstamp", "")
        out.append({"at": (float(at[1]), float(at[2])), "net": _net_name_of(node, names),
                    "uuid": str(uuid), "r": float(sexpr.value_of(node, "size", 0.6)) / 2.0})
    return out


def _cell(at) -> tuple[int, int]:
    return round(at[0] / _SAME_PLACE_MM), round(at[1] / _SAME_PLACE_MM)


class _ByPlace:
    """Vias looked up by uuid, else by place (KiCad gives a via with no uuid a new one)."""

    def __init__(self, vias: list[dict[str, Any]]) -> None:
        self.uuid = {v["uuid"]: v for v in vias if v["uuid"]}
        self.cells: dict[tuple[int, int], list[dict]] = {}
        for v in vias:
            self.cells.setdefault(_cell(v["at"]), []).append(v)

    def near(self, at) -> list[dict]:
        cx, cy = _cell(at)
        return [v for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                for v in self.cells.get((cx + dx, cy + dy), ())
                if math.dist(v["at"], at) <= _SAME_PLACE_MM]

    def find(self, via: dict) -> dict | None:
        got = self.uuid.get(via["uuid"]) if via["uuid"] else None
        if got is not None and math.dist(got["at"], via["at"]) <= _SAME_PLACE_MM:
            return got
        near = self.near(via["at"])
        return next((v for v in near if v["net"] == via["net"]), near[0] if near else None)


def _expect(vias: list[dict], expected: list[dict]) -> list[dict]:
    """Put the nets the caller ASKED for on the vias at those places, and return the
    expected vias the board does not hold."""
    place = _ByPlace(vias)
    missing = []
    for want in expected:
        at = (float(want["at_mm"][0]), float(want["at_mm"][1]))
        hits = place.near(at)
        if not hits:
            missing.append({"at_mm": list(at), "net": want["net"]})
        for v in hits:
            v.update(net=want["net"], emitted=True)
    return missing


def _resaved(text: str, cli) -> tuple[list[dict] | None, str]:
    """The vias of ``text`` after KiCad loaded and saved it: ``(vias, "")`` or
    ``(None, why not)``."""
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_vianets_") as td:
        copy = Path(td) / "board.kicad_pcb"
        copy.write_text(text)
        res = cli.resave_board(copy)
        after = copy.read_text()
        if not res.ok or after == text:
            return None, ("kicad-cli pcb upgrade did not re-save the board: "
                          + (res.stderr or res.stdout or f"exit {res.returncode}").strip()[-200:])
        return _read_vias(after), ""


def _contacts(text: str, vias: list[dict]) -> list[tuple[dict, dict]]:
    """``(via, violation)`` for every declared-net contact a via is part of."""
    from .drc_track_shorts import merge_into_report

    report: dict[str, Any] = {"violations": []}
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_vianets_") as td:
        board = Path(td) / "board.kicad_pcb"
        board.write_text(text)
        merge_into_report(board, report)
    by_uuid = {v["uuid"]: v for v in vias if v["uuid"]}
    bare = [v for v in vias if not v["uuid"]]
    out = []
    for viol in report["violations"]:
        for item in viol.get("items", ()):
            via = by_uuid.get(item.get("uuid"))
            if via is None and not item.get("uuid") and item["description"].startswith("Via"):
                pos = (item["pos"]["x"], item["pos"]["y"])
                via = next((v for v in bare if math.dist(v["at"], pos) <= v["r"] + 0.01), None)
            if via is not None:
                out.append((via, viol))
    return out


def _row(via: dict, **extra) -> dict[str, Any]:
    return {"at_mm": [round(via["at"][0], 4), round(via["at"][1], 4)], "net": via["net"],
            "uuid": via["uuid"] or None, **extra}


def _contact_row(via: dict, viol: dict) -> dict[str, Any]:
    others = [i["description"] for i in viol["items"] if i.get("uuid") != via["uuid"]]
    return _row(via, touches=others, description=viol.get("description"))


def check_via_nets(pcb: Path | str, *, baseline: Path | str | None = None,
                   expected: list[dict] | None = None, cli=None) -> dict[str, Any]:
    """Re-read ``pcb`` through kicad-cli and compare every via's net.

    ``baseline`` is the board the tool started from: a via that was already there,
    at the same place on the same net, is ``preexisting`` — counted, never an error.
    Without it every via counts as emitted.

    ``expected`` is ``[{"at_mm": [x, y], "net": name}, …]``, for a board text that
    KiCad itself wrote (a live board read over IPC): its vias may have been moved
    to another net already, so the net asked for is compared, not the one in the
    text. Only these vias then count as emitted.

    Returns ``{"checked": True, "ok", "vias", "emitted", "renetted": [{at_mm, net,
    uuid, kicad_net}], "contacts": [{at_mm, net, uuid, touches, description}],
    "missing": [...], "preexisting": {"renetted": n, "contacts": n}}``.
    ``{"checked": False, "reason": …}`` when kicad-cli could not re-save the board:
    that is not a pass. No emitted via is ``ok`` with no kicad-cli run."""
    try:
        return _check(Path(pcb).read_text(), baseline, expected, cli)
    except Exception as exc:
        from .drc import DRC_COULD_NOT_RUN
        return unrun(exc, expected=(OSError, *DRC_COULD_NOT_RUN), what="via net check")


def _check(text: str, baseline, expected, cli) -> dict[str, Any]:
    vias = _read_vias(text)
    missing: list[dict] = []
    if expected is not None:
        missing = _expect(vias, expected)
    else:
        old = _ByPlace(_read_vias(Path(baseline).read_text()) if baseline is not None else [])
        for v in vias:
            v["emitted"] = not any(o["net"] == v["net"] for o in old.near(v["at"]))
    emitted = sum(bool(v.get("emitted")) for v in vias)
    out: dict[str, Any] = {"checked": True, "ok": not missing, "vias": len(vias),
                           "emitted": emitted, "renetted": [], "contacts": [],
                           "missing": missing, "preexisting": {"renetted": 0, "contacts": 0}}
    if not emitted:
        return out
    if cli is None:
        from .cli import KiCadCli
        cli = KiCadCli()
    after, why = _resaved(text, cli)
    if after is None:
        return {"checked": False, "reason": why}
    places = _ByPlace(after)
    for v in vias:
        now = places.find(v)
        if now is not None and now["net"] != v["net"]:
            if v.get("emitted"):
                out["renetted"].append(_row(v, kicad_net=now["net"]))
            else:
                out["preexisting"]["renetted"] += 1
        elif now is None and v.get("emitted"):
            out["missing"].append(_row(v))
    for v, viol in _contacts(text, vias):
        if v.get("emitted"):
            out["contacts"].append(_contact_row(v, viol))
        else:
            out["preexisting"]["contacts"] += 1
    out["ok"] = not (out["renetted"] or out["contacts"] or out["missing"])
    return out


def explain(check: dict[str, Any]) -> str:
    """One sentence naming what a failed check found."""
    parts = []
    if check["renetted"]:
        r = check["renetted"][0]
        parts.append(f"KiCad moves {len(check['renetted'])} emitted via(s) to another net "
                     f"(the one at {r['at_mm']} was written on {r['net']}, loads on "
                     f"{r['kicad_net'] or 'no net'})")
    if check["contacts"]:
        c = check["contacts"][0]
        parts.append(f"{len(check['contacts'])} contact(s) between an emitted via and another "
                     f"net's copper (the {c['net']} via at {c['at_mm']} meets "
                     f"{', '.join(c['touches'])})")
    if check["missing"]:
        m = check["missing"][0]
        parts.append(f"{len(check['missing'])} emitted via(s) are not on the board KiCad "
                     f"reads (the {m['net']} via at {m['at_mm']})")
    return "; ".join(parts) + " — KiCad's DRC does not report this"


def attach(result: dict[str, Any], check: dict[str, Any]) -> dict[str, Any]:
    """Put ``check`` on a tool's ``result`` as ``via_net_check``. A failed check makes
    the result ``ok: False`` with ``error: "via_net_changed"`` and a ``reason``; one
    that did not run adds a warning. Returns ``result``."""
    result["via_net_check"] = check
    if not check.get("checked"):
        if "skipped" not in check:
            result.setdefault("warnings", []).append(
                f"the nets of the emitted vias were not checked: {check.get('reason')}")
    elif not check["ok"]:
        result.update(ok=False, error=ERROR_KEY, reason=explain(check))
    return result


__all__ = ["ERROR_KEY", "attach", "check_via_nets", "explain"]
