"""Manufacturer files: the schema, its check, and the loader into ``FabProfile``.

One TOML file describes one manufacturer. TOML rather than JSON because a file a
person fills in from a web page needs comments, Python reads it with its standard
library, and it has a date type. ``fab_data/template.toml`` is a commented example
and ``docs/fab_profiles.md`` describes the format.

A file has ``format_version``, a ``[manufacturer]`` table, the ``[sources.*]`` its
figures were read from, named groups of figures ``[capabilities.<group>.<figure>]``
and the ``[profiles.<key>]`` that combine groups (``uses``, later ones win) with
figures of their own. The whole file is checked before any profile is built, and
every error is a :class:`FabDataError` naming the file and the field.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import tomllib

from .board_spec_model import StackupLayer
from .board_spec_profiles import TEST_PROFILES, FabProfile
from .board_spec_stackup import _stackup_2layer, _stackup_4layer, _stackup_6layer
from .fab_capabilities import Capability, FabCapabilities
from .fab_data_fields import DERIVED, FIELDS, PACKAGES, REQUIRED
from .fab_stackup_catalog import CatalogStackup, get_stackup, parse_catalog

DATA_DIR = Path(__file__).resolve().parent / "fab_data"
FORMAT_VERSION = 1

_KEY = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*\Z")
_URL = re.compile(r"https://[^/@\s]+(/\S*)?\Z")
_MAKER = re.compile(r"[a-z0-9]+\Z")
_REPO_TABLES = {2: _stackup_2layer, 4: _stackup_4layer, 6: _stackup_6layer}

_TOP = {"format_version", "manufacturer", "sources", "capabilities", "profiles"}
_MANUFACTURER = {"key", "name", "url", "stackups_file"}
_SOURCE = {"url", "title", "read", "note"}
_ENTRY = {"published", "design_default", "unit", "source", "quote", "applies_to",
          "options", "note", "basis"}
_PROFILE = {"display_name", "supported_layers", "controlled_impedance", "names_a_fab",
            "listing_order", "uses", "capabilities", "offered_stackups",
            "repo_stackups", "default_stackups"}
_LAYER = {"name", "kind", "thickness_mm", "material", "epsilon_r", "loss_tangent",
          "dielectric_type"}


class FabDataError(ValueError):
    """A manufacturer file does not satisfy the format."""

    def __init__(self, file: str, where: str, msg: str) -> None:
        super().__init__(f"fab data file {file}: {where}: {msg}")


@dataclass(frozen=True)
class FabFile:
    """One checked manufacturer file."""
    key: str
    name: str
    file: str
    groups: dict[str, dict[str, Capability]]
    profiles: dict[str, FabProfile]
    order: dict[str, int]
    stackups: dict[str, CatalogStackup]


class _Check:
    """Raises :class:`FabDataError` for one file."""

    def __init__(self, file: str) -> None:
        self.file = file

    def need(self, cond: object, where: str, msg: str) -> None:
        if not cond:
            raise FabDataError(self.file, where, msg)

    def table(self, value: Any, where: str, known: set[str] | None = None) -> dict:
        self.need(isinstance(value, dict), where, "must be a table")
        extra = sorted(set(value) - known) if known is not None else []
        self.need(not extra, where, f"unknown key(s) {extra} (known: {sorted(known or ())})")
        return value

    def text(self, value: Any, where: str) -> str:
        self.need(isinstance(value, str) and value.strip(), where, "must be a non-empty string")
        return value


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _value(chk: _Check, name: str, value: Any, where: str) -> Any:
    """``value`` as the model holds it, or a :class:`FabDataError`."""
    kind = FIELDS[name].kind
    if kind == "bool":
        chk.need(isinstance(value, bool), where, "must be true or false")
        return value
    if kind == "names":
        chk.need(isinstance(value, list) and value and all(isinstance(v, str) for v in value),
                 where, "must be a non-empty list of strings")
        if name == "test_methods":
            chk.need(set(value) <= set(TEST_PROFILES), where,
                     f"known test methods are {sorted(TEST_PROFILES)}")
        return tuple(value)
    if kind in ("size", "numbers"):
        chk.need(isinstance(value, list) and value and (kind == "numbers" or len(value) == 2)
                 and all(_is_num(v) and v > 0 for v in value),
                 where, "must be two numbers > 0, [width, height]" if kind == "size"
                 else "must be a non-empty list of numbers > 0")
        return tuple(float(v) for v in value)
    if kind == "word":
        allowed = PACKAGES if name.endswith(("_metric", "_package")) else tuple(TEST_PROFILES)
        chk.need(value in allowed, where, f"must be one of {list(allowed)}")
        return value
    if kind == "count":
        chk.need(isinstance(value, int) and not isinstance(value, bool) and value > 0,
                 where, "must be a whole number > 0")
        return value
    chk.need(_is_num(value), where, "must be a number")
    low = FIELDS[name].signed or value > 0
    chk.need(low, where, "must be > 0")
    return float(value)


def _options(chk: _Check, name: str, raw: Any, where: str) -> tuple[dict, ...]:
    chk.need(isinstance(raw, list), where, "must be a list of tables")
    out = []
    for i, opt in enumerate(raw):
        at = f"{where}[{i}]"
        chk.table(opt, at, {"value", "applies_to"})
        chk.need("value" in opt, at, "needs 'value'")
        value = _value(chk, name, opt["value"], f"{at}.value")
        out.append({"value": list(value) if isinstance(value, tuple) else value,
                    "applies_to": chk.text(opt.get("applies_to"), f"{at}.applies_to")})
    return tuple(out)


def _capability(chk: _Check, name: str, raw: Any, where: str, sources: dict) -> Capability:
    chk.need(name in FIELDS, where, f"unknown figure (known: {sorted(FIELDS)})")
    chk.table(raw, where, _ENTRY)
    spec = FIELDS[name]
    chk.need(raw.get("unit") == spec.unit, f"{where}.unit",
             f"must be {spec.unit!r}, got {raw.get('unit')!r}" if spec.unit
             else "this figure has no unit; leave 'unit' out")
    chk.need("published" in raw or "design_default" in raw, where,
             "needs 'published' or 'design_default'")
    values = {k: _value(chk, name, raw[k], f"{where}.{k}")
              for k in ("published", "design_default") if k in raw}
    chk.need(spec.design_side or "design_default" not in values, f"{where}.design_default",
             "nothing in a build uses this figure; give 'published' only")
    src = raw.get("source")
    if "published" in raw:
        chk.need((src is None) != (raw.get("basis") is None), where,
                 "a published figure needs 'source' (a [sources] key), or 'basis' saying "
                 "why it has none")
    chk.need(src is None or src in sources, f"{where}.source",
             f"no [sources.{src}] in this file (known: {sorted(sources)})")
    for key in ("quote", "applies_to", "note", "basis"):
        if key in raw:
            chk.text(raw[key], f"{where}.{key}")
    source = sources.get(src, {})
    return Capability(
        name=name, unit=spec.unit, **values,
        source_url=source.get("url"), source_title=source.get("title"),
        read=source.get("read"), quote=raw.get("quote"), applies_to=raw.get("applies_to"),
        options=_options(chk, name, raw.get("options", []), f"{where}.options"),
        note=raw.get("note"), basis=raw.get("basis"))


def _capabilities(chk: _Check, raw: Any, where: str, sources: dict) -> dict[str, Capability]:
    return {n: _capability(chk, n, v, f"{where}.{n}", sources)
            for n, v in chk.table(raw, where).items()}


def _sources(chk: _Check, raw: Any) -> dict:
    for key, src in chk.table(raw, "sources").items():
        at = f"sources.{key}"
        chk.table(src, at, _SOURCE)
        chk.need(isinstance(src.get("url"), str) and _URL.match(src["url"]),
                 f"{at}.url", "must be the page's public https:// address")
        chk.text(src.get("title"), f"{at}.title")
        read = src.get("read")
        chk.need(read is None or (isinstance(read, date) and not isinstance(read, datetime)),
                 f"{at}.read", "must be a date without quotes, YYYY-MM-DD")
        chk.need(read is not None or "note" in src, at,
                 "needs 'read' (the day the page was read), or a 'note' saying why it is unknown")
    return raw


def model_values(caps: dict[str, Capability]) -> dict[str, Any]:
    """The ``FabProfile`` attributes ``caps`` give (which side each takes: DERIVED)."""
    out: dict[str, Any] = {}
    for name, cap in caps.items():
        if FIELDS[name].attribute:
            out[name] = cap.published if cap.design_default is None else cap.design_default
    for attr, (name, sides) in DERIVED.items():
        cap = caps.get(name)
        got = next((v for s in sides if cap and (v := getattr(cap, s)) is not None), None)
        if got is not None:
            out[attr] = got
        else:
            out.pop(attr, None)
    return out


def _layer_rows(chk: _Check, count: int, rows: Any, where: str) -> list[StackupLayer]:
    chk.need(isinstance(rows, list) and rows, where, "must be a list of layers")
    out = []
    for i, row in enumerate(rows):
        at = f"{where}[{i}]"
        chk.table(row, at, _LAYER)
        chk.text(row.get("name"), f"{at}.name")
        chk.need(row.get("kind") in ("copper", "dielectric"), f"{at}.kind",
                 "must be 'copper' or 'dielectric'")
        chk.need(_is_num(row.get("thickness_mm")) and row["thickness_mm"] > 0,
                 f"{at}.thickness_mm", "must be a number > 0")
        for num in ("epsilon_r", "loss_tangent"):
            chk.need(num not in row or (_is_num(row[num]) and row[num] > 0), f"{at}.{num}",
                     "must be a number > 0")
        layer = StackupLayer(**row)
        chk.need(layer.kind == "copper" or layer.epsilon_r, f"{at}.epsilon_r",
                 "a dielectric needs its dielectric constant, or a 'material' that has one")
        out.append(layer)
    copper = sum(ly.kind == "copper" for ly in out)
    chk.need(copper == count, where, f"has {copper} copper layers, not {count}")
    return out


def _by_count(chk: _Check, raw: dict, key: str, where: str, layers: tuple[int, ...]) -> dict:
    """A table keyed by copper-layer count, with the keys as numbers."""
    out = {}
    for count, value in chk.table(raw.get(key, {}), f"{where}.{key}").items():
        chk.need(count.isdigit() and int(count) in layers, f"{where}.{key}.{count}",
                 f"must be one of the profile's supported_layers {list(layers)}")
        out[int(count)] = value
    return out


def _stackups(chk: _Check, raw: dict, where: str, layers: tuple[int, ...],
              own: dict[str, CatalogStackup]) -> dict:
    """The three ways a profile gets a default stackup, as ``FabProfile`` fields."""
    offered: dict[int, tuple[str, ...]] = {}
    default: dict[int, list[StackupLayer]] = {}
    for n, names in _by_count(chk, raw, "offered_stackups", where, layers).items():
        at = f"{where}.offered_stackups.{n}"
        chk.need(isinstance(names, list) and names, at, "must be a list of stackup names")
        for name in names:
            try:
                entry = own.get(name) or get_stackup(name)
            except KeyError as exc:
                raise FabDataError(chk.file, at, str(exc.args[0])) from None
            chk.need(entry.layers == n, at, f"{name} has {entry.layers} copper layers")
        offered[n] = tuple(names)
        default[n] = (own.get(names[0]) or get_stackup(names[0])).to_layers()
    repo = raw.get("repo_stackups", [])
    chk.need(isinstance(repo, list) and set(repo) <= set(_REPO_TABLES) & set(layers),
             f"{where}.repo_stackups", f"must list layer counts out of {sorted(_REPO_TABLES)}")
    given = {n: _layer_rows(chk, n, rows, f"{where}.default_stackups.{n}") for n, rows in
             _by_count(chk, raw, "default_stackups", where, layers).items()}
    twice = sorted((set(default) & set(repo)) | (set(given) & (set(default) | set(repo))))
    chk.need(not twice, where, f"layer count(s) {twice} get a default stackup twice")
    default.update({n: _REPO_TABLES[n]() for n in repo})
    default.update(given)
    return {"offered_stackups": offered, "default_stackups": default,
            "default_stackup_names": {n: names[0] for n, names in offered.items()}}


def _consistent(chk: _Check, p: FabProfile, where: str) -> None:
    """The geometry a build emits must pass the rules the same build writes."""
    for name in ("min_track_width_mm", "min_clearance_mm", "min_via_diameter_mm",
                 "min_via_drill_mm", "min_annular_ring_mm"):
        cap = p.capabilities.entries[name]
        chk.need(None in (cap.published, cap.design_default)
                 or cap.design_default >= cap.published - 1e-9, f"{where}.{name}",
                 f"design_default {cap.design_default} asks for finer work than published "
                 f"{cap.published}, so every board on this profile would be refused")
    ring = (p.default_via_diameter_mm - p.default_via_drill_mm) / 2.0
    for what, got, least in (
            ("default_track_width_mm", p.default_track_width_mm, p.min_track_width_mm),
            ("default_clearance_mm", p.default_clearance_mm, p.min_clearance_mm),
            ("default_via_diameter_mm", p.default_via_diameter_mm, p.min_via_diameter_mm),
            ("default_via_drill_mm", p.default_via_drill_mm, p.min_hole_mm),
            ("the ring of the default via", ring, p.min_annular_ring_mm)):
        chk.need(got >= least - 1e-9, where,
                 f"{what} is {got:g} mm, under this profile's own minimum {least:g} mm")


def _profile(chk: _Check, key: str, raw: Any, maker: dict, groups: dict, sources: dict,
             own: dict[str, CatalogStackup], built_in: bool) -> FabProfile:
    at = f"profiles.{key}"
    chk.table(raw, at, _PROFILE)
    chk.need(_KEY.match(key), at, "a profile key is lower-case words joined by '_'")
    names_a_fab = raw.get("names_a_fab", True)
    chk.need(isinstance(names_a_fab, bool), f"{at}.names_a_fab", "must be true or false")
    chk.need(not names_a_fab or key.startswith(maker["key"] + "_"), at,
             f"the key must start with {maker['key'] + '_'!r}, the manufacturer's key")
    layers = raw.get("supported_layers")
    chk.need(isinstance(layers, list) and layers and all(
        isinstance(n, int) and not isinstance(n, bool) and n >= 2 and n % 2 == 0 for n in layers),
        f"{at}.supported_layers", "must be a list of even copper-layer counts, 2 or more")
    chk.need(isinstance(raw.get("controlled_impedance"), bool), f"{at}.controlled_impedance",
             "must be true or false")
    chk.need(isinstance(raw.get("listing_order", 0), int), f"{at}.listing_order",
             "must be a whole number")
    caps: dict[str, Capability] = {}
    uses = raw.get("uses", [])
    chk.need(isinstance(uses, list), f"{at}.uses", "must be a list of group names")
    for name in uses:
        chk.need(name in groups, f"{at}.uses", f"no [capabilities.{name}] in this file")
        caps.update(groups[name])
    caps.update(_capabilities(chk, raw.get("capabilities", {}), f"{at}.capabilities", sources))
    missing = sorted(REQUIRED - set(caps))
    chk.need(not missing, at, f"missing figure(s) {missing}")
    counts = tuple(layers)
    profile = FabProfile(
        key=key, display_name=chk.text(raw.get("display_name"), f"{at}.display_name"),
        supported_layers=counts, controlled_impedance=raw["controlled_impedance"],
        names_a_fab=names_a_fab, **model_values(caps),
        **_stackups(chk, raw, at, counts, own),
        capabilities=FabCapabilities(maker["name"], chk.file, built_in, caps))
    _consistent(chk, profile, at)
    return profile


def _own_stackups(chk: _Check, maker: dict, folder: Path | None) -> dict[str, CatalogStackup]:
    """The manufacturer's own stackup catalog, in the format of ``fab_stackups.json``."""
    name = maker.get("stackups_file")
    if name is None:
        return {}
    at = "manufacturer.stackups_file"
    chk.need(isinstance(name, str) and Path(name).name == name and folder is not None, at,
             "must be the name of a file in the same directory")
    try:
        return parse_catalog(json.loads((folder / name).read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise FabDataError(chk.file, at, f"{name}: {exc}") from exc


def parse_fab_data(doc: dict, *, file: str, folder: Path | None = None,
                   built_in: bool = False) -> FabFile:
    """Check a parsed manufacturer file and build its profiles."""
    chk = _Check(file)
    chk.table(doc, "top level", _TOP)
    chk.need(doc.get("format_version") == FORMAT_VERSION, "format_version",
             f"expected {FORMAT_VERSION}, got {doc.get('format_version')!r}")
    maker = chk.table(doc.get("manufacturer"), "manufacturer", _MANUFACTURER)
    chk.need(isinstance(maker.get("key"), str) and _MAKER.match(maker["key"]),
             "manufacturer.key", "must be lower-case letters and digits")
    chk.text(maker.get("name"), "manufacturer.name")
    sources = _sources(chk, doc.get("sources", {}))
    groups = {n: _capabilities(chk, g, f"capabilities.{n}", sources)
              for n, g in chk.table(doc.get("capabilities", {}), "capabilities").items()}
    own = _own_stackups(chk, maker, folder)
    raw = chk.table(doc.get("profiles"), "profiles")
    chk.need(raw, "profiles", "has no profile")
    profiles = {k: _profile(chk, k, p, maker, groups, sources, own, built_in)
                for k, p in raw.items()}
    return FabFile(maker["key"], maker["name"], file, groups, profiles,
                   {k: p.get("listing_order", 0) for k, p in raw.items()}, own)


def load_fab_file(path: Path, *, built_in: bool = False) -> FabFile:
    """Read and check one file. Raises :class:`FabDataError`."""
    try:
        doc = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise FabDataError(path.name, "file", f"cannot be read ({exc.strerror})") from exc
    except ValueError as exc:       # TOMLDecodeError, UnicodeDecodeError
        raise FabDataError(path.name, "file", f"is not valid TOML: {exc}") from exc
    return parse_fab_data(doc, file=path.name, folder=path.parent, built_in=built_in)


