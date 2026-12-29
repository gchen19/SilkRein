"""The division a spec declares, as ``block_sheets`` wants it, and back into a spec."""

from __future__ import annotations

import collections
import json
import warnings
from collections.abc import Mapping
from pathlib import Path

from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.block_sheets import Circuit, blocks_by_rule, repaired

ONE_SHEET = "main"  # the sheet of a spec that names none


class DivisionError(ValueError):
    """The spec cannot be drawn as it is. ``errors``: ``[{"code", "message"}]``, all of them."""

    def __init__(self, errors: list[dict]):
        self.errors = errors
        super().__init__("; ".join(e["message"] for e in errors))


def load(spec_path) -> tuple[dict, object, list[str]]:
    """``(the spec, the parsed circuit, warnings of the parser)`` of a JSON file."""
    path = Path(spec_path).expanduser()
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise DivisionError([_error("spec_file", f"cannot read {path}: {e.strerror}")]) from e
    except ValueError as e:
        raise DivisionError([_error("spec_file", f"{path} is not JSON: {e}")]) from e
    try:
        with warnings.catch_warnings(record=True) as said:
            warnings.simplefilter("always")
            circuit = parse_spec(spec, strict=False)
    except (ValueError, TypeError, KeyError, AttributeError) as e:
        raise DivisionError([_error("spec", f"{type(e).__name__}: {e}")]) from e
    return spec, circuit, sorted({str(w.message) for w in said})


def _error(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def _some(refs) -> str:
    refs = sorted(refs)
    return ", ".join(refs[:12]) + (f" and {len(refs) - 12} more" if len(refs) > 12 else "")


def _homes(circuit) -> dict[str, str | None]:
    """``{part: its sheet}``; a unit without a sheet stands with the others of its package."""
    found = collections.defaultdict(set)
    for p in circuit.parts:
        found[p.ref] |= {p.sheet} - {None}
    if parted := {r: s for r, s in found.items() if len(s) > 1}:
        raise DivisionError([
            _error("package_on_two_sheets", f"the units of {r} are on the sheets {_some(s)}; a "
                   "package stays on one sheet") for r, s in sorted(parted.items())
        ])  # fmt: skip
    return {p.ref: next(iter(found[p.ref]), None) for p in circuit.parts}


def _declared(circuit, homes) -> tuple[dict, list[dict]]:
    """``({sheet: [block, ...]} as declared, errors)``."""
    blocks, errors = collections.defaultdict(list), []
    for c in circuit.clusters or ():
        sheets = {homes[r] for r in c.parts}
        if len(sheets) > 1:  # one that has a sheet and a unit of it that has none
            errors.append(_error("block_on_two_sheets", f"the parts of {c.name!r} are on the "
                                 f"sheets {_some(map(str, sheets))}"))  # fmt: skip
        blocks[homes[c.parts[0]]].append({"name": c.title or c.name, "parts": list(c.parts)})
    for sheet, found in blocks.items():
        here = {r for r, s in homes.items() if s == sheet}
        if left := here - {r for b in found for r in b["parts"]}:
            errors.append(_error("part_in_no_block", f"sheet {sheet!r} has blocks, but these of "
                                 f"its parts are in none: {_some(left)}"))  # fmt: skip
        again = [n for n, k in collections.Counter(b["name"] for b in found).items() if k > 1]
        if again:
            errors.append(_error("title_used_twice", f"sheet {sheet!r} has two blocks with the "
                                 f"title {_some(again)}"))  # fmt: skip
    return blocks, errors


def division_of(spec: Mapping, circuit) -> dict:
    """``{"sheets": [{"name", "title", "blocks": [{"name", "parts"}]}], "titles", "by_rule"}``. A
    sheet without ``clusters`` is divided by the rule (``by_rule`` names it)."""
    homes = _homes(circuit)
    lost = [r for r, s in homes.items() if s is None]
    if lost and len(lost) < len(homes):
        raise DivisionError([_error("part_without_a_sheet", "other parts have a 'sheet', but "
                                    f"these have none: {_some(lost)}")])  # fmt: skip
    if lost:
        homes = dict.fromkeys(homes, ONE_SHEET)
    blocks, errors = _declared(circuit, homes)
    if errors:
        raise DivisionError(errors)
    told = {s.name: s for s in circuit.sheets or ()}
    order = list(dict.fromkeys([*told, *homes.values()]))
    free = [s for s in order if s not in blocks]
    if free:
        with_sheets = [{**p, "sheet": homes[str(p["ref"])]} for p in spec["parts"]]
        ruled = blocks_by_rule({**spec, "parts": with_sheets})["sheets"]
        blocks |= {s["name"]: s["blocks"] for s in ruled if s["name"] in free}
    sheets = [{"name": s, "title": told[s].title if s in told else None, "blocks": blocks[s]}
              for s in order]  # fmt: skip
    titles = {u: t for c in circuit.clusters or () for u, t in c.sections.items()}
    return {"sheets": sheets, "titles": titles, "by_rule": free}


def repaired_division(spec: Mapping, circuit) -> tuple[dict, Circuit]:
    """The division with its blocks repaired, and the circuit it was read from."""
    bare = {k: v for k, v in spec.items() if k not in ("clusters", "sheets", "board")}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # load has them already
        try:
            read = Circuit(bare)
        except ValueError as e:  # a symbol that joins two nets, a supply pin nobody wired
            raise DivisionError([_error("circuit", str(e))]) from e
        division = division_of(spec, circuit)
        out = repaired(read, division)
    title = {s["name"]: s["title"] for s in division["sheets"]}
    for s in out["sheets"]:
        s["title"] = title[s["name"]]
    return {**out, "by_rule": division["by_rule"]}, read


def divided_spec(spec: Mapping, division: Mapping) -> dict:
    """The spec with what was decided written into it: every part has its sheet and its block, and
    the nets their names."""
    at = {r: s["name"] for s in division["sheets"] for b in s["blocks"] for r in b["parts"]}
    names, taken = division["net_names"], {n["name"] for n in spec["nets"]}
    paper = {s["name"]: s for s in spec.get("sheets") or ()}
    clusters, used = [], set()
    for s in division["sheets"]:
        for b in s["blocks"]:
            name = next(n for n in (f"{s['name']}/{b['name']}{k or ''}" for k in range(99))
                        if n not in used)  # fmt: skip
            used.add(name)
            units = {u: t for u, t in division["titles"].items() if _package(u) in b["parts"]}
            clusters.append(
                {
                    "name": name,
                    "title": b["name"],
                    "sheet": s["name"],
                    "parts": list(b["parts"]),
                    **({"sections": units} if units else {}),
                }
            )
    return {
        **spec,
        "parts": [{**p, "sheet": at[str(p["ref"])]} for p in spec["parts"]],
        "nets": [{**n, "name": names[n["name"]]} if names.get(n["name"], n["name"]) not in taken
                 else n for n in spec["nets"]],
        "sheets": [{**paper.get(s["name"], {"name": s["name"]}),
                    **({"title": s["title"]} if s.get("title") else {})}
                   for s in division["sheets"]],
        "clusters": clusters,
    }  # fmt: skip


def _package(unit: str) -> str:
    return unit.rstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
