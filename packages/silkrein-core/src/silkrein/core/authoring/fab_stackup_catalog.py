"""The fabs' PUBLISHED stackups: the catalog loader, its schema check, and the
comparison ``validate_against_fab`` runs against it (SR-2553).

The data lives in ``analysis/data/fab_stackups.json``. Every entry names the
page it was transcribed from and the retrieval date. A value the fab does not
publish is ``null`` there; where the board emitter cannot do without one
(a dielectric needs an ``epsilon_r``), the entry carries it under ``assumed``
with its basis, and :meth:`CatalogStackup.assumed_fields` reports it — an
assumed value is never passed off as a published one.

One catalog row describes one copper layer or one copper-to-copper gap. A gap
can hold several prepreg plies (JLC06161H-2116 has two per gap); the board
model has one dielectric per gap, so :meth:`CatalogStackup.to_layers` merges
them — heights add, and the dielectric constant is the series combination
``h / sum(h_i / er_i)``.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from .board_spec_model import StackupLayer

CATALOG_PATH = (Path(__file__).resolve().parent.parent
                / "analysis" / "data" / "fab_stackups.json")

SCHEMA_VERSION = 1

# Two stackups are "the same" within these (comparison, not manufacturing,
# tolerances): the published tables carry 4 decimals of a millimetre, and a
# board written with ``%g`` keeps them.
_THICKNESS_EQ_MM = 5e-4
_EPS_EQ = 5e-3
# Beyond this mean relative dielectric-height error the nearest entry is not a
# description of the board at all, and the verdict is ``no_match``.
_NEAREST_MAX_REL = 0.35


class CatalogError(ValueError):
    """The catalog file does not satisfy its schema."""

    def __init__(self, where: str, msg: str) -> None:
        super().__init__(f"fab stackup catalog: {where}: {msg}")


def _need(cond: bool, where: str, msg: str) -> None:
    if not cond:
        raise CatalogError(where, msg)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _check_assumed(assumed: Any, where: str) -> None:
    _need(isinstance(assumed, dict), where, "'assumed' must be an object")
    for key, a in assumed.items():
        _need(key in ("epsilon_r", "loss_tangent"), where,
              f"cannot assume {key!r}")
        _need(isinstance(a, dict) and _is_num(a.get("value"))
              and isinstance(a.get("basis"), str) and a["basis"].strip(),
              where, f"assumed {key} needs a numeric 'value' and a 'basis'")


def _check_row(row: Any, where: str, fab_assumed: dict) -> None:
    _need(isinstance(row, dict), where, "row must be an object")
    kind = row.get("kind")
    _need(kind in ("copper", "dielectric"), where, f"bad kind {kind!r}")
    if kind == "copper":
        _need(isinstance(row.get("name"), str) and row["name"].endswith(".Cu"),
              where, "copper row needs a '<layer>.Cu' name")
        _need(_is_num(row.get("thickness_mm")) and row["thickness_mm"] > 0,
              where, "copper row needs thickness_mm > 0")
        _need(_is_num(row.get("weight_oz")) and row["weight_oz"] > 0,
              where, "copper row needs weight_oz > 0")
        return
    _need(row.get("type") in ("core", "prepreg"), where,
          "dielectric row needs type core|prepreg")
    plies = row.get("plies")
    _need(isinstance(plies, list) and plies, where,
          "dielectric row needs a non-empty 'plies' list")
    for j, ply in enumerate(plies):
        pw = f"{where}.plies[{j}]"
        _need(isinstance(ply, dict), pw, "ply must be an object")
        _need(isinstance(ply.get("material"), str) and ply["material"],
              pw, "ply needs a material")
        _need(_is_num(ply.get("thickness_mm")) and ply["thickness_mm"] > 0,
              pw, "ply needs thickness_mm > 0")
        for key in ("epsilon_r", "epsilon_r_at_hz", "loss_tangent"):
            _need(key in ply, pw, f"ply must state {key} (null = unpublished)")
            _need(ply[key] is None or (_is_num(ply[key]) and ply[key] > 0),
                  pw, f"{key} must be null or > 0")
        for key in ("tolerance_mm", "epsilon_r_tolerance"):      # optional, +/-
            _need(key not in ply or (_is_num(ply[key]) and ply[key] > 0),
                  pw, f"{key} must be > 0")
        assumed = ply.get("assumed", {})
        _check_assumed(assumed, pw)
        _need(ply["epsilon_r"] is None or "epsilon_r" not in assumed, pw,
              "epsilon_r is both published and assumed")
        _need(ply["loss_tangent"] is None or "loss_tangent" not in assumed, pw,
              "loss_tangent is both published and assumed")
        _need(ply["epsilon_r"] is not None or "epsilon_r" in assumed
              or "epsilon_r" in fab_assumed, pw,
              "a dielectric with no published epsilon_r needs an assumed one "
              "(the board emitter cannot write the layer without it)")


def _check_mask(mask: Any, where: str, sources: dict) -> None:
    """SR-3120: a fab's PUBLISHED solder mask. ``over_copper_mm`` and
    ``epsilon_r`` are both required — a mask the fab gives no dielectric
    constant for is left out of the catalog, never filled with a typical one."""
    _need(isinstance(mask, dict), where, "must be an object")
    _need(mask.get("source") in sources, where,
          f"unknown source {mask.get('source')!r}")
    for key in ("over_copper_mm", "epsilon_r"):
        _need(_is_num(mask.get(key)) and mask[key] > 0, where, f"needs {key} > 0")
    for key in ("over_laminate_mm", "between_traces_mm", "epsilon_r_at_hz"):
        _need(key in mask, where, f"must state {key} (null = unpublished)")
        _need(mask[key] is None or (_is_num(mask[key]) and mask[key] > 0),
              where, f"{key} must be null or > 0")
    _need(isinstance(mask.get("published_as"), str) and mask["published_as"],
          where, "needs 'published_as' (the fab's own words for each figure)")


def check_catalog(doc: Any) -> None:
    """Schema check. Raises :class:`CatalogError` naming the offending path."""
    _need(isinstance(doc, dict), "$", "top level must be an object")
    _need(doc.get("schema_version") == SCHEMA_VERSION, "$.schema_version",
          f"expected {SCHEMA_VERSION}, got {doc.get('schema_version')!r}")
    sources = doc.get("sources")
    _need(isinstance(sources, dict) and sources, "$.sources", "missing")
    for key, src in sources.items():
        w = f"$.sources.{key}"
        _need(isinstance(src, dict), w, "must be an object")
        _need(isinstance(src.get("url"), str)
              and src["url"].startswith("https://"), w, "needs an https url")
        r = src.get("retrieved")
        _need(isinstance(r, str) and len(r) == 10 and r[4] == r[7] == "-"
              and r.replace("-", "").isdigit(), w,
              "needs a 'retrieved' date, YYYY-MM-DD")
    fabs = doc.get("fabs")
    _need(isinstance(fabs, dict) and fabs, "$.fabs", "missing")
    for key, fab in fabs.items():
        w = f"$.fabs.{key}"
        _need(isinstance(fab, dict) and isinstance(fab.get("display_name"), str),
              w, "needs a display_name")
        _check_assumed(fab.get("assumed", {}), w)
        if "solder_mask" in fab:
            _check_mask(fab["solder_mask"], f"{w}.solder_mask", sources)
    stackups = doc.get("stackups")
    _need(isinstance(stackups, list) and stackups, "$.stackups", "missing")
    seen: set[str] = set()
    for i, e in enumerate(stackups):
        w = f"$.stackups[{i}]"
        _need(isinstance(e, dict), w, "must be an object")
        name = e.get("name")
        _need(isinstance(name, str) and name, w, "needs a name")
        w = f"$.stackups[{name}]"
        _need(name not in seen, w, "duplicate name")
        seen.add(name)
        _need(e.get("fab") in fabs, w, f"unknown fab {e.get('fab')!r}")
        _need(e.get("source") in sources, w,
              f"unknown source {e.get('source')!r}")
        _need(isinstance(e.get("published_as"), str) and e["published_as"],
              w, "needs 'published_as' (where on the page it is)")
        layers = e.get("layers")
        _need(isinstance(layers, int) and layers >= 2 and layers % 2 == 0,
              w, "layers must be an even integer >= 2")
        for key in ("finished_thickness_mm", "thickness_tolerance_mm",
                    "outer_copper_oz"):
            _need(_is_num(e.get(key)) and e[key] > 0, w, f"needs {key} > 0")
        _need(isinstance(e.get("fab_default"), bool), w,
              "needs 'fab_default' (is this what the fab builds when the "
              "order names no stackup?)")
        rows = e.get("rows")
        _need(isinstance(rows, list), w, "needs rows")
        fab_assumed = fabs[e["fab"]].get("assumed", {})
        for j, row in enumerate(rows):
            _check_row(row, f"{w}.rows[{j}]", fab_assumed)
        kinds = [r["kind"] for r in rows]
        _need(len(rows) == 2 * layers - 1
              and all(k == ("copper" if j % 2 == 0 else "dielectric")
                      for j, k in enumerate(kinds)),
              w, f"rows must alternate copper/dielectric with {layers} copper "
                 f"layers (got {kinds.count('copper')} copper in {len(rows)} "
                 f"rows)")
        total = sum(_row_thickness(r) for r in rows) + float(
            e.get("other_layers_mm", 0.0))
        _need(abs(total - e["finished_thickness_mm"])
              <= e["thickness_tolerance_mm"] + 1e-9, w,
              f"rows sum to {total:.4f} mm, outside "
              f"{e['finished_thickness_mm']} +/- {e['thickness_tolerance_mm']}")


def _row_thickness(row: dict) -> float:
    if row["kind"] == "copper":
        return float(row["thickness_mm"])
    return sum(float(p["thickness_mm"]) for p in row["plies"])


@dataclass(frozen=True)
class CatalogStackup:
    """One published stackup. ``rows`` are the catalog rows as transcribed."""
    name: str
    fab: str
    fab_code: str | None
    layers: int
    finished_thickness_mm: float
    thickness_tolerance_mm: float
    outer_copper_oz: float
    inner_copper_oz: float | None
    source_url: str
    retrieved: str
    published_as: str
    rows: tuple[dict, ...]
    #: What the fab builds when the order names no stackup. An entry that is
    #: NOT the fab's default has to be selected at order time.
    fab_default: bool = False
    #: Why ``fab_default`` is true, in the source page's own terms (SR-2555).
    fab_default_basis: str | None = None
    #: The fab's name as a person writes it ("JLCPCB"), for order notes.
    fab_name: str = ""
    notes: tuple[str, ...] = ()
    fab_assumed: dict = field(default_factory=dict, compare=False)
    #: SR-3120: the solder mask the fab publishes (``over_copper_mm``,
    #: ``over_laminate_mm``, ``between_traces_mm``, ``epsilon_r``,
    #: ``epsilon_r_at_hz``, ``published_as``, ``source_url``, ``retrieved``),
    #: or ``None`` when it publishes no thickness or no dielectric constant.
    solder_mask: dict | None = field(default=None, compare=False)

    def mask(self):
        """The published mask as the analysis' ``SolderMask``, else ``None``.
        The coat between the traces of a pair is read as the coat over the
        laminate (JLCPCB publishes the two as the same figure)."""
        if self.solder_mask is None:
            return None
        from ..analysis.tline import declared_mask
        m = self.solder_mask
        return declared_mask(m["over_copper_mm"], m["epsilon_r"],
                             over_laminate_mm=m.get("over_laminate_mm"))

    def _resolved(self, ply: dict, key: str) -> tuple[float | None, bool]:
        """``(value, assumed?)`` for ``key`` on one ply: the published value,
        else the ply's own assumption, else the fab-wide one, else ``None``."""
        if ply.get(key) is not None:
            return float(ply[key]), False
        a = ply.get("assumed", {}).get(key) or self.fab_assumed.get(key)
        return (float(a["value"]), True) if a else (None, False)

    def _dielectric(self, row: dict) -> dict:
        """One gap's merged height / dielectric constant / loss tangent."""
        plies = row["plies"]
        h = sum(float(p["thickness_mm"]) for p in plies)
        eps = [self._resolved(p, "epsilon_r") for p in plies]
        tand = [self._resolved(p, "loss_tangent") for p in plies]
        er = h / sum(float(p["thickness_mm"]) / e[0]
                     for p, e in zip(plies, eps, strict=True))
        df: float | None = None
        if all(t[0] is not None for t in tand):
            df = sum(float(p["thickness_mm"]) * t[0]
                     for p, t in zip(plies, tand, strict=True)) / h
        assumed = ([k for k, vals in (("epsilon_r", eps), ("loss_tangent", tand))
                    if any(v[1] for v in vals)])
        return {
            "thickness_mm": round(h, 4),
            "epsilon_r": round(er, 4),
            "loss_tangent": None if df is None else round(df, 5),
            "material": "+".join(dict.fromkeys(p["material"] for p in plies)),
            "assumed": assumed,
        }

    def to_layers(self) -> list[StackupLayer]:
        """The entry as the board model's layers, top to bottom. Copper keeps
        the PUBLISHED thickness (JLC's 0.5 oz inner foil is 0.0152 mm, not the
        nominal 0.0175), so no ``copper_weight_oz`` is set on the layer — that
        field would re-derive the thickness at 0.035 mm/oz."""
        out: list[StackupLayer] = []
        n = 0
        for row in self.rows:
            if row["kind"] == "copper":
                out.append(StackupLayer(
                    name=row["name"], kind="copper",
                    thickness_mm=float(row["thickness_mm"])))
                continue
            n += 1
            d = self._dielectric(row)
            out.append(StackupLayer(
                name=f"dielectric {n}", kind="dielectric",
                thickness_mm=d["thickness_mm"], material=d["material"],
                epsilon_r=d["epsilon_r"], loss_tangent=d["loss_tangent"],
                dielectric_type=row["type"]))
        return out

    def assumed_fields(self) -> list[dict]:
        """Every emitted value the fab did not publish, with its basis."""
        out: list[dict] = []
        n = 0
        for row in self.rows:
            if row["kind"] != "dielectric":
                continue
            n += 1
            for ply in row["plies"]:
                for key in ("epsilon_r", "loss_tangent"):
                    if ply.get(key) is not None:
                        continue
                    a = (ply.get("assumed", {}).get(key)
                         or self.fab_assumed.get(key))
                    if a:
                        out.append({"layer": f"dielectric {n}",
                                    "material": ply["material"], "field": key,
                                    "value": a["value"], "basis": a["basis"]})
            if row.get("thickness_basis"):
                out.append({"layer": f"dielectric {n}",
                            "material": row["plies"][0]["material"],
                            "field": "thickness_mm",
                            "value": _row_thickness(row),
                            "basis": row["thickness_basis"]})
        return out

    def assumed_summary(self) -> list[dict]:
        """:meth:`assumed_fields` with one item per (field, value, basis) and
        the layers it applies to — a fab-wide assumption is stated once."""
        out: dict[tuple, dict] = {}
        for a in self.assumed_fields():
            key = (a["field"], a["value"], a["basis"])
            item = out.setdefault(key, {
                "field": a["field"], "value": a["value"], "layers": [],
                "basis": a["basis"]})
            if a["layer"] not in item["layers"]:
                item["layers"].append(a["layer"])
        return list(out.values())

    def layer_rows(self) -> list[dict]:
        """Per-layer rows for a listing: what is emitted, beside what the fab
        published (``null`` where it published nothing)."""
        out: list[dict] = []
        n = 0
        for row in self.rows:
            if row["kind"] == "copper":
                out.append({"name": row["name"], "kind": "copper",
                            "thickness_mm": row["thickness_mm"],
                            "weight_oz": row["weight_oz"]})
                continue
            n += 1
            d = self._dielectric(row)
            plies = row["plies"]
            one = plies[0] if len(plies) == 1 else None
            item = {
                "name": f"dielectric {n}", "kind": "dielectric",
                "type": row["type"], "material": d["material"],
                "thickness_mm": d["thickness_mm"],
                "epsilon_r": d["epsilon_r"],
                "epsilon_r_at_hz": one["epsilon_r_at_hz"] if one else None,
                "loss_tangent": d["loss_tangent"],
                "assumed": d["assumed"],
            }
            if one is None:
                item["plies"] = [
                    {k: p.get(k) for k in ("material", "thickness_mm",
                                            "epsilon_r", "loss_tangent")}
                    for p in plies]
            out.append(item)
        return out

    def summary(self) -> dict:
        """Name + provenance, without the rows."""
        return {
            "name": self.name, "fab": self.fab, "fab_code": self.fab_code,
            "layers": self.layers,
            "finished_thickness_mm": self.finished_thickness_mm,
            "thickness_tolerance_mm": self.thickness_tolerance_mm,
            "laminated_thickness_mm": round(
                sum(_row_thickness(r) for r in self.rows), 4),
            "outer_copper_oz": self.outer_copper_oz,
            "inner_copper_oz": self.inner_copper_oz,
            "fab_default": self.fab_default,
            "source_url": self.source_url, "retrieved": self.retrieved,
        }

    def to_dict(self) -> dict:
        out = self.summary()
        out["published_as"] = self.published_as
        out["layer_rows"] = self.layer_rows()
        out["assumed"] = self.assumed_summary()
        if self.solder_mask is not None:
            out["solder_mask"] = dict(self.solder_mask)
        if self.notes:
            out["notes"] = list(self.notes)
        return out


def _build(doc: dict) -> dict[str, CatalogStackup]:
    out: dict[str, CatalogStackup] = {}
    for e in doc["stackups"]:
        src = doc["sources"][e["source"]]
        out[e["name"]] = CatalogStackup(
            name=e["name"], fab=e["fab"], fab_code=e.get("fab_code"),
            layers=int(e["layers"]),
            finished_thickness_mm=float(e["finished_thickness_mm"]),
            thickness_tolerance_mm=float(e["thickness_tolerance_mm"]),
            outer_copper_oz=float(e["outer_copper_oz"]),
            inner_copper_oz=(float(e["inner_copper_oz"])
                             if e.get("inner_copper_oz") is not None else None),
            source_url=src["url"], retrieved=src["retrieved"],
            published_as=e["published_as"], rows=tuple(e["rows"]),
            fab_default=bool(e["fab_default"]),
            fab_default_basis=e.get("fab_default_basis"),
            fab_name=doc["fabs"][e["fab"]]["display_name"],
            notes=tuple(e.get("notes", ())),
            fab_assumed=dict(doc["fabs"][e["fab"]].get("assumed", {})),
            solder_mask=_mask_record(doc, doc["fabs"][e["fab"]].get("solder_mask")),
        )
    return out


def _mask_record(doc: dict, mask: dict | None) -> dict | None:
    if mask is None:
        return None
    src = doc["sources"][mask["source"]]
    return {**{k: v for k, v in mask.items() if k != "source"},
            "source_url": src["url"], "retrieved": src["retrieved"]}


def parse_catalog(doc: Any) -> dict[str, CatalogStackup]:
    """Schema-check ``doc`` and build its entries (the loader, minus the file)."""
    check_catalog(doc)
    return _build(doc)


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, CatalogStackup]:
    """The shipped catalog, by entry name. Read and checked once."""
    return parse_catalog(json.loads(CATALOG_PATH.read_text(encoding="utf-8")))


def replace_user_stackups(old: Iterable[str], new: dict[str, CatalogStackup]) -> None:
    """Swap the stackups that user fab files brought along: ``old`` names go,
    ``new`` entries come. A shipped entry is never replaced."""
    cat = load_catalog()
    for name in old:
        cat.pop(name, None)
    cat.update({n: e for n, e in new.items() if n not in cat})
    _published_copper.cache_clear()


def get_stackup(name: str) -> CatalogStackup:
    cat = load_catalog()
    if name not in cat:
        msg = f"fab stackup {name!r} is not in the catalog (known: {sorted(cat)})"
        raise KeyError(msg)
    return cat[name]


@lru_cache(maxsize=1)
def _published_copper() -> dict[float, float]:
    out: dict[float, float] = {}
    for entry in load_catalog().values():
        for row in entry.rows:
            if row["kind"] == "copper":
                out[round(float(row["thickness_mm"]), 4)] = float(
                    row["weight_oz"])
    return out


def published_copper_weight(thickness_mm: float) -> float | None:
    """The nominal weight (oz) of a copper layer whose thickness is one a fab
    publishes, else ``None``. A fab's foil is not ``oz x 0.035 mm``: JLCPCB
    lists its 0.5 oz inner copper as 0.0152 mm, OSH Park its plated 1 oz
    outer as 0.0432 mm."""
    return _published_copper().get(round(float(thickness_mm), 4))


# --- comparison --------------------------------------------------------------


def _split(stack: Sequence[Any]) -> tuple[list[Any], list[dict]]:
    """``(copper layers, gaps)`` of a board stackup. Accepts authoring
    ``StackupLayer`` and ``analysis.impedance.StackLayer`` alike (the latter
    names the constant ``eps_r``). Consecutive dielectrics between two copper
    layers are merged the way the catalog merges plies."""
    copper: list[Any] = []
    gaps: list[dict] = []
    pending: list[Any] = []
    for layer in stack:
        if layer.kind == "copper":
            if copper and pending:
                h = sum(float(d.thickness_mm) for d in pending)
                eps = [getattr(d, "epsilon_r", None) or getattr(d, "eps_r", None)
                       for d in pending]
                er = None
                if h > 0 and all(eps):
                    er = h / sum(float(d.thickness_mm) / e
                                 for d, e in zip(pending, eps, strict=True))
                gaps.append({"name": pending[0].name, "thickness_mm": h,
                             "epsilon_r": er})
            pending = []
            copper.append(layer)
        elif layer.kind == "dielectric":
            pending.append(layer)
    return copper, gaps


def _deltas(stack: Sequence[Any], entry: CatalogStackup
            ) -> tuple[list[dict], float]:
    """Per-layer differences ``board - catalog`` and a distance (the mean
    relative dielectric-height error; outer gaps count double because they set
    the outer-layer impedance)."""
    copper, gaps = _split(stack)
    ref = entry.to_layers()
    ref_cu = [lay for lay in ref if lay.kind == "copper"]
    ref_di = [lay for lay in ref if lay.kind == "dielectric"]
    deltas: list[dict] = []
    for c, r in zip(copper, ref_cu, strict=False):
        d = float(c.thickness_mm) - r.thickness_mm
        if abs(d) > _THICKNESS_EQ_MM:
            deltas.append({
                "layer": r.name, "field": "thickness_mm",
                "board": round(float(c.thickness_mm), 4),
                "catalog": r.thickness_mm, "delta": round(d, 4)})
    dist = weight = 0.0
    for i, (g, r) in enumerate(zip(gaps, ref_di, strict=False)):
        w = 2.0 if i in (0, len(ref_di) - 1) else 1.0
        d = g["thickness_mm"] - r.thickness_mm
        dist += w * abs(d) / r.thickness_mm
        weight += w
        if abs(d) > _THICKNESS_EQ_MM:
            deltas.append({
                "layer": r.name, "field": "thickness_mm",
                "board": round(g["thickness_mm"], 4),
                "catalog": r.thickness_mm, "delta": round(d, 4)})
        if g["epsilon_r"] is None:
            deltas.append({"layer": r.name, "field": "epsilon_r",
                           "board": None, "catalog": r.epsilon_r,
                           "delta": None})
        elif abs(g["epsilon_r"] - r.epsilon_r) > _EPS_EQ:
            deltas.append({
                "layer": r.name, "field": "epsilon_r",
                "board": round(g["epsilon_r"], 4), "catalog": r.epsilon_r,
                "delta": round(g["epsilon_r"] - r.epsilon_r, 4)})
    return deltas, (dist / weight if weight else 0.0)


def compare_with_catalog(stack: Sequence[Any],
                         entries: Sequence[CatalogStackup]) -> dict:
    """Compare a board stackup with a profile's offered ``entries``.

    ``status`` is ``"exact"`` (an entry matches layer for layer: copper and
    dielectric heights within 0.5 um, dielectric constant within 0.005),
    ``"nearest"`` (the closest entry, with every differing layer under
    ``deltas`` as board minus catalog) or ``"no_match"`` (no entry has the
    board's copper count, or the closest one is more than 35 % off in mean
    dielectric height — its deltas are still returned, because "nothing like
    this is offered" is more useful with the nearest thing named).
    Loss tangent is not compared: the fabs mostly do not publish one.
    """
    copper, _ = _split(stack)
    n = len(copper)
    same = [e for e in entries if e.layers == n]
    offered = [e.name for e in entries]
    if not same:
        return {"status": "no_match", "entry": None, "copper_layers": n,
                "deltas": [], "offered": offered,
                "reason": (f"no offered stackup has {n} copper layers"
                           if entries else "the profile offers no catalog "
                                           "stackups")}
    scored = []
    for e in same:
        deltas, dist = _deltas(stack, e)
        if not deltas:
            return {"status": "exact", "entry": e.name, "copper_layers": n,
                    "deltas": [], "offered": offered,
                    "source_url": e.source_url, "retrieved": e.retrieved}
        scored.append((dist, len(deltas), e.name, e, deltas))
    dist, _, _, e, deltas = min(scored, key=lambda s: s[:3])
    return {
        "status": "nearest" if dist <= _NEAREST_MAX_REL else "no_match",
        "entry": e.name, "copper_layers": n, "deltas": deltas,
        "distance": round(dist, 4), "offered": offered,
        "source_url": e.source_url, "retrieved": e.retrieved,
    }
