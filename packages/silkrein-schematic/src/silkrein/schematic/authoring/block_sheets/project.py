"""A whole project drawn as titled blocks: every sheet, and the top page.

    got = compose_pages(spec, division, out, project="amp")

``spec`` is the circuit, ``division`` which parts stand in which block of which sheet
(:func:`.division.repaired` gives one). Every block is drawn alone (:mod:`.block`), equal ones once,
unchanged ones not at all (:mod:`.store`); the pages are packed from them (:mod:`.page`), a function
that does not fit goes on further sheets (:mod:`.further`), and the top page joins them
(:mod:`.root`). Nothing is checked here with KiCad: the caller compares netlists and runs ERC.
"""

from __future__ import annotations

import collections
import re
import time
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core.authoring.project_writer import build_pro
from silkrein.core.sexpr import escape

from ..rule_layout.grid import drawn_width
from ..rule_layout.legend import signals
from ..rule_layout.outside import Outside
from ..rule_layout.serves import KEY as PAIRS
from ..sch.hierarchy import _subset_spec_dict_for_sheet
from ..sch.power_symbols import power_symbol_for
from ..sch.uuids import sheet_file_uuid, sheet_instance_uuid, sheet_uuid_for
from .between import ports_of_sheets, rail_flags
from .block import EFFORT, Block
from .circuit import UNNAMED, Circuit, with_names, without_paths
from .further import further_sheets, title_of
from .page import page_text
from .passes import Facts
from .root import named_root, wired_root
from .same_circuit import renamed, reworded, signature
from .store import Store, symbols_of
from .supply_notes import feeds, power_map
from .workers import draw_all

_ROUNDS = 4  # in which a function may get further sheets
_NOT_FOR_A_BLOCK = ("board", "clusters", "sheets", "draw", "annotations", "metadata")
_SEP = "\x1f"  # between a sheet and its block, in the key of the block


@dataclass(frozen=True)
class Options:
    """``largest``: the biggest paper of a sheet; ``wired``: crossings up to which the top page is
    wired; ``only``: the sheets to draw, all when empty; ``kept``: sheets that the project has
    already and that stay in it: what is stored of them serves at any effort, the rest is drawn."""

    effort: str = "full"
    max_seconds: float = 120.0
    jobs: int | None = None
    largest: str = "A3"
    wired: int = 3
    only: Collection[str] = ()
    kept: Collection[str] = ()


@dataclass
class _Job:
    """One block of one sheet, on its way to a drawing."""

    sheet: str
    title: str
    key: str
    spec: dict
    ports: dict
    signals: list
    block: Block | None = None
    sign: str = ""
    refs: dict = field(default_factory=dict)
    nets: dict = field(default_factory=dict)


def compose_pages(
    spec: dict,
    division: dict,
    out: Path,
    *,
    project: str,
    options: Options | None = None,
    store: Store | None = None,
) -> dict:
    """Draw the project into the folder ``out``. The report has ``blocks`` (a row for each),
    ``sheets``, ``root``, ``nets`` (what KiCad's netlist has to say) and what is missing."""
    start, store, options = time.monotonic(), store or Store(), options or Options()
    out.mkdir(parents=True, exist_ok=True)
    spec = _divided(spec, division)
    function = {p["sheet"]: p["sheet"] for p in spec["parts"]}
    cpu, fresh = 0.0, set()
    for round_ in range(_ROUNDS + 1):
        work = _Work(spec, division, options)
        rows, spent = _drawn(work.jobs, function, options, store, fresh)
        cpu += spent
        # a net between two sheets of a function needs a port: those blocks are drawn again
        blocks = [{"sheet": j.sheet, "block": j.title, "signals": j.signals} for j in work.jobs]
        more = further_sheets(blocks, rows, function, options.largest) if round_ < _ROUNDS else {}
        if not more:
            break
        spec = {
            **spec,
            "parts": [
                {**p, "sheet": more["to"].get((p["sheet"], p["subsystem"]), p["sheet"])}
                for p in spec["parts"]
            ],
        }
        kept = {p["sheet"]: function.get(p["sheet"], p["sheet"]) for p in spec["parts"]}
        function = kept | more["function"]
    said = _written(work, rows, function, out, project, options, division)
    return {
        **said, "cpu_seconds": round(cpu, 1), "seconds": round(time.monotonic() - start, 1),
        "blocks": [{k: v for k, v in rows[k].items() if k not in ("text", "ink")}
                   for k in range(len(work.jobs))],
        "nets": [(n["name"], [tuple(x) for x in n["nodes"]]) for n in spec["nets"]],
    }  # fmt: skip


def _divided(spec: dict, division: dict) -> dict:
    """The spec with the ``sheet`` of every part, its block as ``subsystem``, and the names of the
    division."""
    at = {
        r: (s["name"], b["name"])
        for s in division["sheets"]
        for b in s["blocks"]
        for r in b["parts"]
    }
    names, taken = division.get("net_names") or {}, {n["name"] for n in spec["nets"]}

    def name(old):
        new = names.get(old)
        return new if new and new not in taken else old

    parts = [
        {**p, "sheet": at[str(p["ref"])][0], "subsystem": at[str(p["ref"])][1]}
        for p in spec["parts"]
    ]
    nets = [{"nodes": [], **n} for n in with_names(spec["nets"], {n: name(n) for n in taken})]
    kept = {k: v for k, v in spec.items() if k not in _NOT_FOR_A_BLOCK}
    return without_paths({**kept, "parts": parts, "nets": nets})


class _Work:
    """The blocks of a divided project and everything one drawing has to know of the others."""

    def __init__(self, spec: dict, division: dict, options: Options):
        self.spec, self.circuit = spec, Circuit(spec)
        cls = self.net_class = self.circuit.net_class
        self.where, ports, _flags = ports_of_sheets(_with_sheets(spec, lambda p: p["sheet"]))
        self.ports = {
            s: {n: x for n, x in ps.items() if cls[n][0] == "S"} for s, ps in ports.items()
        }
        fine = _with_sheets(spec, lambda p: p["sheet"] + _SEP + p["subsystem"])
        at, between, flags = ports_of_sheets(fine)
        crossing = {
            n for n, nodes in self.circuit.on.items() if len({at[r] for r, _p in nodes}) > 1
        }
        self.order = [s["name"] for s in division["sheets"]]
        self.jobs = self._jobs(fine, at, between, crossing)
        self._describe(division, options, crossing)
        self._sign(fine, at, flags)

    def _jobs(self, fine, at, between, crossing) -> list[_Job]:
        out, claimed = [], set()
        for key in _in_sheet_order(self.spec, self.order):
            sheet, title = key.split(_SEP)
            sub = _block_spec(_subset_spec_dict_for_sheet(fine, key, at), self.net_class, crossing)
            signals = [n for n in between.get(key, {}) if self.net_class[n][0] == "S"]
            ports = {}
            for n in signals:  # the first block of a sheet with the net has its port
                first = n in self.ports.get(sheet, {}) and (sheet, n) not in claimed
                ports[n] = self.ports[sheet][n] if first else None
                claimed |= {(sheet, n)} if first else set()
            out.append(_Job(sheet, title, key, sub, ports, signals))
        return out

    def _describe(self, division, options, crossing) -> None:
        """What each block is told: its surroundings, and the words for its comments."""
        circuit, cls = self.circuit, self.net_class
        read, whom = circuit.readers(), feeds(circuit)
        once = {p["ref"]: p for p in self.spec["parts"]}
        chips = collections.Counter(p.get("symbol") for p in once.values())
        alike = frozenset(k for k, n in chips.items() if k and n > 1)
        away = frozenset(cls[n][1] for n in crossing)
        rails = frozenset(cls[n][1] for n in crossing if cls[n][0] != "S")
        meant = {r: str(p["decouples"]) for r, p in once.items() if p.get("decouples")}
        titles = division.get("titles") or {}
        for job in self.jobs:
            own = {p["ref"] for p in job.spec["parts"]}
            nets = {n["name"]: n["nodes"] for n in job.spec["nets"]}
            far = {
                n: sorted(
                    text for r, text in read.get(tuple(map(str, nodes[0])), ()) if r not in own
                )
                for n, nodes in nets.items()
                if nodes
            }
            facts = Facts(
                readers={n: "\nand ".join(v) for n, v in far.items() if v},
                feeds={n: t for n, t in whom.items() if n in nets},
                decouples={r: t for r, t in meant.items() if r in own},
                titles={
                    u: t for u, t in titles.items() if u.rstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ") in own
                },
            )
            around = Outside(ports=job.ports, away=away, rails=rails, alike=alike)
            job.block = Block(job.sheet, job.title, job.spec, around, facts, EFFORT[options.effort],
                              options.max_seconds)  # fmt: skip

    def _sign(self, fine, at, flags) -> None:
        """What makes two blocks the same drawing; and the PWR_FLAGs, which go on blocks that are
        drawn once where there are such."""
        found = [signature(j.spec, j.ports, self.net_class) for j in self.jobs]
        often = collections.Counter(sign for sign, _r, _n in found)
        rank = {
            j.key: (often[s[0]], k) for k, (j, s) in enumerate(zip(self.jobs, found, strict=True))
        }
        flags = rail_flags(fine, at, self.net_class, flags, rank.get)
        for job, (sign, job.refs, job.nets) in zip(self.jobs, found, strict=True):
            own, facts = flags.get(job.key, {}), job.block.facts
            said = [
                sorted(x.items())
                for x in (facts.readers, facts.feeds, facts.decouples, facts.titles)
            ]
            around = [
                sorted(x)
                for x in (job.block.around.alike & {p.get("symbol") for p in job.spec["parts"]},)
            ]
            for n in job.spec["nets"]:
                if (was := n.pop("_was")) in own:
                    n["pwr_flag"] = own[was]
            pairs = _pairs_in(job)
            nets = sorted(_said_of(n, job.nets[n["name"]], job.block.around)
                          for n in job.spec["nets"])  # fmt: skip
            job.sign = repr((sign, nets, said, around, symbols_of(job.spec), *pairs))


def _pairs_in(job: _Job) -> list:
    """Which part of the block each of its capacitors stands at (#1305), without the names: a copy
    of a block is the same drawing only where its capacitors are paired alike."""
    told = job.spec.get(PAIRS) or {}
    ends = ((c, *str(told[c]).partition(".")[::2]) for c in told)
    found = sorted((job.refs[c], job.refs[r], pad) for c, r, pad in ends
                   if c in job.refs and r in job.refs)  # fmt: skip
    return [found] if found else []


def _said_of(net: dict, slot: int, around: Outside) -> tuple:
    """All that steers the drawing of a net but its name and its pins, for the key of the block: a
    correction of any of it has to give a new drawing. A name in the table of the signals counts
    too: a copy of the block gets other labels, but no other text."""
    name = net["name"]
    hidden = {"name", "nodes"} - ({"name"} if signals({"nets": [net]}) else set())
    said = {k: v for k, v in net.items() if k not in hidden and v is not None}
    return slot, name in around.away, name in around.rails, repr(sorted(said.items()))


def _with_sheets(spec, sheet_of) -> dict:
    return {**spec, "parts": [{**p, "sheet": sheet_of(p)} for p in spec["parts"]]}


def _in_sheet_order(spec, order) -> list[str]:
    """The keys of the blocks: sheet by sheet as the division has them, a further sheet behind the
    one it belongs to, and the blocks in the order of their first part."""
    rank = {name: k for k, name in enumerate(order)}
    sheets = dict.fromkeys(p["sheet"] for p in spec["parts"])
    sheets = sorted(sheets, key=lambda s: rank.get(s, rank.get(_first_page(s), len(rank))))
    keys = dict.fromkeys((p["sheet"], p["subsystem"]) for p in spec["parts"])
    return [_SEP.join(k) for k in sorted(keys, key=lambda k: sheets.index(k[0]))]


def _block_spec(sub: dict, net_class: dict, crossing: set) -> dict:
    """The parts and nets of a block. A supply, and a net that goes on elsewhere, carries its class
    and its one name; a net keeps its name in the spec as ``_was``."""
    parts = [{k: v for k, v in p.items() if k not in ("subsystem", "sheet")} for p in sub["parts"]]
    nets, own = [], [n["name"] for n in sub["nets"]]
    # every supply, for a block without GND calls its own unnamed ground GND
    shown = {n: net_class[n][1] for n in own if n in crossing or net_class[n][0] != "S"}
    for was, n in zip(own, with_names(sub["nets"], shown), strict=True):
        new = {k: v for k, v in n.items() if k not in ("net_style", "direction")} | {"_was": was}
        nets.append(new | {"_class": net_class[was][0]} if was in shown else new)
    if not any(n["nodes"] for n in nets):  # mounting holes: nothing to wire
        nets = [{"name": f"unconnected-({p['ref']}-Pad1)", "_was": "", "nodes": [[p["ref"], "1"]]}
                for p in parts]  # fmt: skip
    return {**sub, "parts": parts, "nets": nets}


# --- the drawings
def _drawn(jobs: list[_Job], function, options: Options, store: Store, fresh: set) -> tuple:
    """``({place of the job: its row}, seconds of all workers)``. ``function``: ``{sheet: the one of
    the division}``. ``fresh`` remembers what this call drew itself: its next round finds that in
    the store, and it is not reused for that."""
    effort, todo = options.effort, []

    def within(job, sheets):
        return function[job.sheet] in sheets

    named = [not options.only or within(j, options.only) for j in jobs]
    least = min(EFFORT, key=EFFORT.get)
    known = {k: _stored(store, j, effort if named[k] else least) for k, j in enumerate(jobs)}
    # equal blocks get the drawing of the one with the longest names; the others have room in it
    for k, job in sorted(enumerate(jobs), key=lambda x: (-sum(_widths(x[1].nets).values()), x[0])):
        asked = named[k] or within(job, options.kept)
        if known[k] is None and asked and _like(job, todo, jobs) is None:
            todo.append(k)
    todo.sort(key=lambda k: -sum(len(n["nodes"]) for n in jobs[k].spec["nets"]))
    got = dict(zip(todo, draw_all([jobs[k].block for k in todo], options.jobs), strict=True))
    for k, job in enumerate(jobs):  # a copy is kept under its own names too
        if k not in got and known[k] is None and (i := _like(job, got, jobs)) is not None:
            known[k] = {"row": got[i], "refs": jobs[i].refs, "nets": jobs[i].nets}
            store.put(_signs(job)[0], effort, got[i], jobs[i].refs, jobs[i].nets)
    for k, row in got.items():
        fresh.add((jobs[k].sign, *jobs[k].refs))
        for sign in _signs(jobs[k]):
            store.put(sign, effort, row, jobs[k].refs, jobs[k].nets)
    rows = {}
    for k, job in enumerate(jobs):
        if k in got:
            rows[k] = got[k]
        elif entry := known[k]:
            rows[k] = _copy_of(entry, job)
            rows[k]["reused"] = (job.sign, *job.refs) not in fresh
        else:
            rows[k] = {
                "sheet": job.sheet,
                "block": job.title,
                "result": "not asked for",
                "seconds": 0.0,
                "parts": len(job.refs),
                "why": "its sheet was left out of this call",
            }
    return rows, sum(r["seconds"] for r in got.values())


def _like(job: _Job, drawn, jobs: list[_Job]) -> int | None:
    """The one of these jobs whose drawing serves this job too."""
    same = (i for i in drawn if jobs[i].sign == job.sign and _room(jobs[i].nets, job.nets))
    return next(same, None)


def _widths(nets: dict) -> dict:
    """``{slot: width of its name}``; a net without a name is drawn without one."""
    return {slot: 0.0 if UNNAMED.match(n) else drawn_width(n) for n, slot in nets.items()}


def _room(drawn: dict, nets: dict) -> bool:
    """Do these names fit where those of the drawing stand?"""
    room = _widths(drawn)
    return all(w <= room[slot] + 0.01 for slot, w in _widths(nets).items())


def _signs(job: _Job) -> tuple[str, str]:
    """The circuit with names of this length, and the circuit with any."""
    return f"{job.sign}\n{sorted(_widths(job.nets).items())}", job.sign


def _stored(store: Store, job: _Job, effort: str) -> dict | None:
    found = (store.get(sign, effort) for sign in _signs(job))
    return next((e for e in found if e is not None and _room(e["nets"], job.nets)), None)


def _first_page(sheet: str) -> str:
    return re.sub(r"_p\d+$", "", sheet)


_ABOUT_PARTS = "texts", "symbols_replaced", "rules_missed"  # these name parts and nets


def _copy_of(entry: dict, job: _Job) -> dict:
    """The row of another drawing of the same circuit, with the names of this one."""
    row = {**entry["row"], "sheet": job.sheet, "block": job.title, "seconds": 0.0}
    if "text" in row:
        refs, nets = ({slot: name for name, slot in x.items()} for x in (job.refs, job.nets))
        row["text"] = reworded(row["text"], {r: refs[i] for r, i in entry["refs"].items()},
                               {n: nets[i] for n, i in entry["nets"].items()})  # fmt: skip
        names = {n: nets[i] for n, i in entry["nets"].items()}
        names |= {r: refs[i] for r, i in entry["refs"].items()}
        row.update({k: [renamed(t, names) for t in row.get(k) or ()] for k in _ABOUT_PARTS})
    return row


def _placeholder(row: dict, refs) -> dict:
    """A frame that says which block is missing here, so that nobody takes the sheet for whole."""
    listed = sorted(refs)
    lines = [
        f"NOT DRAWN: {row['block']}",
        *(", ".join(listed[i : i + 8]) for i in range(0, len(listed), 8)),
    ]
    note = escape("\n".join(lines))
    text = (
        f'(kicad_sch (paper "A4") (lib_symbols) (text "{note}" (exclude_from_sim no)'
        " (at 30.48 30.48 0) (effects (font (size 1.8 1.8)) (justify left top))"
        ' (uuid "not-drawn")))'
    )
    return {**row, "text": text, "ink": [30.48, 30.48, 30.48 + 1.6 * max(map(len, lines)),
                                         30.48 + 3 * len(lines)]}  # fmt: skip


# --- the files
def _written(work, rows, function, out, project, options, division) -> dict:
    root_uuid, spec = sheet_uuid_for(project), work.spec
    titles = {s["name"]: s["title"] for s in division["sheets"] if s.get("title")}
    refs_of = collections.defaultdict(set)
    for p in spec["parts"]:
        refs_of[p["sheet"], p["subsystem"]].add(str(p["ref"]))
    sheets, infos, files = [], [], {f"{project}.kicad_sch".lower()}
    for i, name in enumerate(dict.fromkeys(j.sheet for j in work.jobs)):
        mine = [rows[k] for k, j in enumerate(work.jobs) if j.sheet == name]
        if all(r["result"] == "not asked for" for r in mine):
            continue
        file = _file_name(name, files)
        page = {"function": function[name], "root_uuid": root_uuid, "project": project,
                "file_uuid": sheet_file_uuid(project, name),
                "instance_uuid": sheet_instance_uuid(project, name)}  # fmt: skip
        shown = [
            r if r["result"] == "drawn" else _placeholder(r, refs_of[name, r["block"]])
            for r in mine
        ]
        title = title_of(name, function, titles)
        text, paper = page_text(page, shown, title)
        (out / file).write_text(text, encoding="utf-8")
        sheets.append({"name": name, "title": title, "file": file, "paper": paper})
        infos.append(_info(work, name, file, page["instance_uuid"], [r["block"] for r in mine], i))
    build_pro(out / f"{project}.kicad_pro", sheet_uuid=root_uuid, project_name=project,
              sub_sheets=[(i["instance_uuid"], i["name"]) for i in infos])  # fmt: skip
    where = {str(p["ref"]): p["sheet"] for p in spec["parts"]}
    root = _root(out / f"{project}.kicad_sch", infos, root_uuid, project,
                 power_map(work.circuit, where), options.wired)  # fmt: skip
    missing = sorted(r for k, j in enumerate(work.jobs) if rows[k]["result"] != "drawn"
                     for r in refs_of[j.sheet, j.title])  # fmt: skip
    return {"sheets": sheets, "root": root, "parts": len(where), "parts_not_drawn": missing,
            "further_sheets": {s: f for s, f in function.items() if s != f}}  # fmt: skip


def _file_name(sheet: str, taken: set[str]) -> str:
    """A name of its own for the file of a sheet, also where capitals do not count."""
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", sheet)
    name = next(
        n
        for n in (f"{stem}{end}.kicad_sch" for end in ("", *(f"_sheet{k}" for k in range(1, 999))))
        if n.lower() not in taken
    )
    taken.add(name.lower())
    return name


def _info(work, name, file, instance_uuid, blocks, order) -> dict:
    """The sheet as the root writer wants to know it."""
    parts = [p for p in work.spec["parts"] if p["sheet"] == name]
    nets = set().union(*(work.circuit.nets[str(p["ref"])] for p in parts))
    ports = work.ports.get(name, {})
    return {
        "name": name,
        "filename": file,
        "instance_uuid": instance_uuid,
        "blocks": blocks,
        "pins": sorted(ports.items()),
        "part_count": len({p["ref"] for p in parts}),
        "parts": [{"ref": p["ref"], "value": p.get("value"), "role": p.get("role")} for p in parts],
        "part_roles": [],
        "category": "",
        "spec_order": order,
        "global_nets": [],
        "cross_sheet_nets": sorted(ports),
        "power_nets": sorted(n for n in nets if power_symbol_for(n)),
    }


def _root(path, infos, root_uuid, project, power, wired) -> dict:
    got = wired_root(path, infos, root_uuid=root_uuid, project=project, power=power)
    tangle = got["wire_crossings"]
    if len(tangle) <= wired:
        return {
            "file": path.name,
            "paper": got["paper"],
            "joined_by": "wires",
            "crossings": len(tangle),
            "pages": got["pages"],
        }
    named = named_root(path, infos, root_uuid=root_uuid, project=project, power=power)
    return {"file": path.name, **named, "joined_by": "names", "crossings": 0,
            "crossings_if_wired": len(tangle)}  # fmt: skip
