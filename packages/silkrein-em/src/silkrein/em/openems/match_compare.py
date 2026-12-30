"""``compare_antenna_match``: the ideal match, what can be bought, and a user's parts.

:func:`~.match_tool.tune_antenna_match` answers which values. This asks the next
question: what does a match cost in performance once it is made of parts somebody can
order, and is a part at hand good enough. Three sets come back on one scale, each
network graded on the same antenna, slots and band:

* ``ideal``: perfect parts, no pads, no via, on a fine grid of values. A reference and
  never a build; no strict bound either, a value between two of the grid can beat it by
  a few hundredths of a dB.
* ``buyable``: networks of parts one supplier has in stock (JLCPCB: :mod:`.match_supply`,
  DigiKey: :mod:`.match_digikey`), each part with its own curve and tolerance; one option
  per supplier and reason to choose it.
* ``own``: the best network around the parts the caller names.

Nothing here decides between them: ``tradeoffs`` says what each gives up.
"""
from __future__ import annotations

import itertools
import time

from silkrein.analysis.authoring.filter_synth_values import e_series_values

from . import match_digikey as mdk
from . import match_supply as ms
from . import match_tool as mto
from . import match_tuner as mt
from .match_supply import price_at

__all__ = ["compare_antenna_match"]

_MAX_OWN = 3
_MAX_BOARDS = 1_000_000
#: The most power an option may give up for being cheaper, smaller or steadier.
_WORTH_DB = 0.5
#: The least it must add to be shown for its power.
_MORE_DB = 0.1
#: How much further from a bar the recommended network misses another one may be.
_SHORT_DB = 1.0
_YIELD_STEP = 0.05
_SCREENED = 40
_ROW_KEYS = {
    "jlcpcb": ("lcsc", "assembly_stock", "assembly_moq", "library_type", "product_url",
               "datasheet_url"),
    "digikey": ("source_pn", "assembly_stock", "assembly_moq", "product_url", "datasheet_url")}
_FOR_COST = 100


def _suppliers(given: list | None) -> list[str]:
    if given is None:
        return list(ms.SUPPLIERS)
    if not isinstance(given, (list, tuple)):
        msg = f"suppliers is a list of {', '.join(ms.SUPPLIERS)}, got {given!r}"
        raise TypeError(msg)
    unknown = [s for s in given if s not in ms.SUPPLIERS]
    if unknown:
        msg = f"unknown supplier {unknown[0]!r}; there are {', '.join(ms.SUPPLIERS)}"
        raise ValueError(msg)
    return list(given)


def _boards(n: object) -> int:
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= _MAX_BOARDS:
        msg = f"boards is how many are built, 1 to {_MAX_BOARDS}, got {n!r}"
        raise ValueError(msg)
    return n


def _own_list(given: list | None) -> list:
    if given is not None and not (isinstance(given, (list, tuple)) and len(given) <= _MAX_OWN):
        msg = f"own_parts is a list of at most {_MAX_OWN} parts"
        raise ValueError(msg)
    return list(given or ())


# ---------------------------------------------------------------------------
# one network, worded
# ---------------------------------------------------------------------------

def _part_row(p: mt.Part, used: dict, boards: int) -> dict:
    if p.data is None:
        return {"value": p.label, "mpn": None, "manufacturer": None, "family": None,
                "tolerance": None, "basis": "typical",
                "basis_note": "a value, not a part: no part number was found for it"}
    row = p.data.row or {}
    shop = {}
    if row:
        price = price_at(row, boards * used[ms.code_of(row)][1])
        shop[row["supplier"]] = {"unit_price_usd": price,
                                 **{k: row[k] for k in _ROW_KEYS[row["supplier"]]}}
    return {"value": p.label, "mpn": p.data.mpn, "manufacturer": row.get("manufacturer"),
            "family": row.get("family"), "tolerance": ms.tolerance_text(p),
            "basis": p.data.basis, "basis_note": p.data.note, **shop}


def _assignments(net: dict) -> dict:
    """What ``apply_antenna_match`` takes for this network."""
    out: dict = {}
    for slot, p in zip(net["slots"], net["parts"], strict=True):
        mpn = p.data.mpn if p.data else None
        lcsc = (p.data.row or {}).get("lcsc") if p.data else None
        out[slot] = ({"value": p.label, "mpn": mpn, **({"lcsc": lcsc} if lcsc else {})}
                     if mpn else p.label)
    return out


def _shown(pb: mto._Problem, net: dict, tol: dict, seed: int, boards: int) -> dict:
    row = mto._present(pb, net, tol, pb.bar_db, seed)
    used = ms.uses(net["parts"])
    parts = {s: _part_row(p, used, boards)
             for s, p in zip(net["slots"], net["parts"], strict=True) if p.counts}
    return {**row, "notes": [*mto._cautions(pb, net["slots"], net["parts"], row),
                             *ms.over_ordered(list(net["parts"]), boards)],
            "parts": parts, "cost": ms.bill(list(net["parts"]), boards),
            "assignments": _assignments(net)}


def _against(row: dict, ideal: dict) -> dict:
    """What ``row`` gives up: positive is worse than ideal."""
    return {"s11_db": mto._r(row["s11_worst_db"] - ideal["s11_worst_db"]),
            "delivered_db": mto._r(ideal["delivered_worst_db"] - row["delivered_worst_db"], 3)}


# ---------------------------------------------------------------------------
# the three sets
# ---------------------------------------------------------------------------

def _tops(pb: mto._Problem) -> list:
    return [pb.f[0]] if pb.point else [hi for _lo, hi in pb.bands]


def _perfect_parts(tops: list, rig: mt.Rig) -> list:
    """The usual range, steps of 0.05 pF and 0.1 nH under it and a decade over it: a
    perfect part has no smallest or largest value, and a set with one would lose to the
    real parts it is there to measure."""
    stock, _notes = mt.catalog_parts(tops, rig)
    fine = [mt.make_part("C", round(0.05 * k, 2) * 1e-12) for k in range(1, 41)]
    fine += [mt.make_part("L", round(0.1 * k, 1) * 1e-9) for k in range(1, 31)]
    top = {"C": 2e-12, "L": 3e-9}
    ends = {k: max(p.value_si for p in stock if p.kind == k) for k in top}
    fine += [p for k, unit in (("C", 1e-12), ("L", 1e-9)) for v in e_series_values("E24")
             if (p := mt.make_part(k, round(100.0 * v, 1) * unit)).value_si > ends[k] * 1.001]
    return sorted([*fine, *(p for p in stock if p.value_si > top[p.kind] * 1.001)],
                  key=lambda p: (p.kind, p.value_si))


def _ideal(case: mto.MatchingCase, penalty: float, tol: dict,
           seed: int) -> tuple[dict, dict, list]:
    """``(the ideal set, the pick made for typical parts, the networks it is from)``.
    The ideal one has the most power, and so the best S11: parts cost it nothing and have
    no tolerance to weigh."""
    real = case.pb
    perfect = mto._Problem(real.f, real.z, real.bands,
                           mt.Rig(model="ideal", z0_ohm=real.rig.z0_ohm), real.bar_db)
    parts = _perfect_parts(_tops(real), perfect.rig)
    nets, _n = mt.search(perfect.grid, perfect.z_grid, case.layouts, parts, perfect.rig)
    pick = max(nets, key=lambda n: n["delivered_worst_db"])
    built = mto._present(real, pick, tol, real.bar_db, seed)
    shown = {"values": mto._values(pick), "n_parts": pick["n_parts"],
             **perfect.grade(pick["slots"], pick["parts"]),
             "same_values_built": {k: built[k] for k in (
                 "s11_worst_db", "delivered_worst_db", "meets_bar", "bands", "tolerance")},
             "note": "perfect parts without pads or via: a reference, not something to build. "
                     "same_values_built is this network with typical 0402 parts"}
    parts, _notes = mt.catalog_parts(_tops(real), real.rig)
    nets, _n = mt.search(real.grid, real.z_grid, case.layouts, parts, real.rig)
    return shown, mto._pick(real, nets, penalty, tol, real.bar_db, seed), nets


def _yield_of(pb: mto._Problem, net: dict, tol: dict, seed: int) -> float:
    return mt.tolerance_run(pb.grid, pb.z_grid, net["slots"], net["parts"], pb.rig, tol,
                            bar_db=pb.bar_db, n=mto._N_FINAL, seed=seed)["yield_at_bar"]


def _choices(case: mto.MatchingCase, pools: ms.Pools, ask: dict) -> list[tuple[str, dict]]:
    """``(why, network)`` per reason to choose one. ``recommended`` is the rule of
    ``tune_antenna_match``; each other is listed only where it does better at its own
    reason. All but the most power stay within ``_WORTH_DB`` of it, meet the bar if it
    does, and else miss the bar by at most ``_SHORT_DB`` more."""
    pb, tol, seed, boards = case.pb, ask["tol"], ask["seed"], ask["boards"]

    def searched(parts: list, keep: int = 12) -> list[dict]:
        return mt.search(pb.grid, pb.z_grid, case.layouts, parts, pb.rig,
                         keep_per_arrangement=keep)[0]

    def cost(n: dict) -> float:
        return ms.order_cost(list(n["parts"]), boards)

    nets = searched(pools.closest)
    nets += [n for n in searched(pools.cheapest) if n["n_parts"]]
    lead = mto._pick(pb, nets, ask["penalty"], tol, pb.bar_db, seed)
    out = [("recommended", lead)]
    power = max(nets, key=lambda n: n["delivered_worst_db"])
    if power["delivered_worst_db"] >= lead["delivered_worst_db"] + _MORE_DB:
        out.append(("most power", power))
    of_lead = pb.grade(lead["slots"], lead["parts"])
    s11: dict = {}

    def close(n: dict) -> bool:
        if n["delivered_worst_db"] < lead["delivered_worst_db"] - _WORTH_DB:
            return False
        g = pb.grade(n["slots"], n["parts"])
        s11[id(n)] = g["s11_worst_db"]
        return (g["meets_bar"] if of_lead["meets_bar"]
                else g["s11_worst_db"] <= of_lead["s11_worst_db"] + _SHORT_DB)

    near = [n for n in nets if close(n)]
    # Money is no part of the search's order, so its list for this one is longer.
    many = [n for n in searched(pools.cheapest, _FOR_COST) if n["n_parts"] and close(n)]
    cheap = min([lead, *near, *many], key=lambda n: (round(cost(n), 4), -n["delivered_worst_db"]))
    if round(cost(cheap), 4) < round(cost(lead), 4):
        out.append(("lowest part cost", cheap))
    few = min([lead, *near], key=lambda n: (n["n_parts"], -n["delivered_worst_db"]))
    if few["n_parts"] < lead["n_parts"]:
        out.append(("fewest parts", few))
    near.sort(key=lambda n: s11[id(n)])
    held = [(_yield_of(pb, n, tol, seed), n) for n in near[:_SCREENED]]
    if held:
        share, steady = max(held, key=lambda t: t[0])
        if share >= _yield_of(pb, lead, tol, seed) + _YIELD_STEP:
            out.append(("most boards pass", steady))
    return out


def _buyable(case: mto.MatchingCase, pools: ms.Pools, ask: dict, supplier: str) -> list[dict]:
    options: dict = {}
    for why, net in _choices(case, pools, ask):
        key = (net["slots"], tuple(p.data.mpn if p.data else p.label for p in net["parts"]))
        if key in options:
            options[key]["chosen_for"].append(why)
        else:
            options[key] = {"supplier": supplier, "chosen_for": [why], **_shown(
                case.pb, net, ask["tol"], ask["seed"], ask["boards"])}
    return list(options.values())


def _own(case: mto.MatchingCase, own: list, fill: list, penalty: float, tol: dict,
         seed: int) -> dict:
    """The best network that holds every one of ``own`` (``(part, slot)``): each way
    to place them, the other slots filled from ``fill``."""
    pb = case.pb
    nets: list[dict] = []
    for slots in case.layouts:
        if any(slot and slot not in slots for _p, slot in own):
            continue
        for places in itertools.permutations(slots, len(own)):
            if any(slot and slot != at for (_p, slot), at in zip(own, places, strict=True)):
                continue
            held = {at: p for (p, _slot), at in zip(own, places, strict=True)}
            nets += mt.search(pb.grid, pb.z_grid, (slots,), fill, pb.rig, held=held)[0]
    if not nets:
        named = ", ".join(str(slot) for _p, slot in own if slot)
        msg = (f"the parts do not fit the footprint's slots ({named or len(own)} against "
               f"{' or '.join('/'.join(s) for s in case.layouts)})")
        raise ValueError(msg)
    nets.sort(key=lambda n: -n["delivered_worst_db"])
    return mto._pick(pb, nets, penalty, tol, pb.bar_db, seed)


# ---------------------------------------------------------------------------
# the answer
# ---------------------------------------------------------------------------

def _line(name: str, row: dict) -> dict:
    cost = row.get("cost") or {}
    return {"set": name, "values": row["values"], "s11_worst_db": row["s11_worst_db"],
            "delivered_worst_db": row["delivered_worst_db"],
            "network_loss_max_db": max(b["network_loss_max_db"] for b in row["bands"]),
            "meets_bar": row["meets_bar"],
            "boards_that_pass": (row.get("tolerance") or {}).get("yield_at_bar"),
            "parts_usd_per_board": cost.get("parts_usd_per_board"),
            "loading_fee_usd_per_order": cost.get("loading_fee_usd_per_order"),
            "order_usd_per_board": cost.get("order_usd_per_board")}


def _tradeoffs(ideal: dict, rows: list[tuple[str, dict]], bar_db: float) -> list[str]:
    built = ideal["same_values_built"]
    first = (f"ideal reads {ideal['s11_worst_db']:g} dB on paper; the same values in typical "
             f"parts read {built['s11_worst_db']:g} dB (bar {bar_db:g} dB)")
    out = [first]
    for name, row in rows:
        less = row["versus_ideal"]["delivered_db"]
        cost = row["cost"]["parts_usd_per_board"]
        held = row["tolerance"]["yield_at_bar"]
        way = "less" if less >= 0 else "more"
        out.append(
            f"{name}: {row['s11_worst_db']:g} dB, {abs(less):.2f} dB {way} power than ideal, "
            f"{held * 100:.0f} % of boards hold the bar, "
            + (f"${cost:g} of parts a board, ${row['cost']['order_usd_per_board']:g} as ordered"
               if cost is not None
               else "no price for every part"))
    return out


def _add_offers(sets: list[dict], suppliers: list[str], warnings: list) -> dict:
    """DigiKey's and Mouser's offers beside JLCPCB's, on the parts that were chosen."""
    rows = [p for s in sets for p in s["parts"].values() if p["mpn"]]
    # DigiKey has answered for these, unless a row of the same part does not show it.
    listed = {p["mpn"] for p in rows} - {p["mpn"] for p in rows if "digikey" not in p}
    found, skipped, failed = ms.offers(sorted({p["mpn"] for p in rows} - listed), suppliers)
    more, skipped_too, failed_too = ms.offers(sorted(listed),
                                              [s for s in suppliers if s != "digikey"])
    found, skipped = {**found, **more}, {**skipped, **skipped_too}
    warnings += [*failed, *failed_too]
    for p in rows:
        p["offers"] = [{k: o.get(k) for k in ("source", "source_pn", "stock", "unit_price",
                                              "currency", "moq", "product_url", "display_only",
                                              "attribution") if o.get(k) is not None}
                       for o in found.get(p["mpn"], [])
                       if not (o["source"] == "digikey" and "digikey" in p)]
    shown = any(o.get("display_only") for p in rows for o in p["offers"])
    return {**({"not_asked": skipped} if skipped else {}),
            **({"display_only": True, "attribution": next(
                o["attribution"] for p in rows for o in p["offers"] if o.get("attribution"))}
               if shown else {})}


def _sized_board(case: mto.MatchingCase, antenna: object, pcb_path: str | None,
                 antenna_ref: str | None, warnings: list) -> dict | None:
    """The board whose footprint sizes count, also where the caller named the topology;
    one that cannot be read for them is said and not refused."""
    if case.board is not None:
        return case.board
    try:
        return mto._board_of(mto._board_path(antenna, pcb_path, antenna_ref), antenna_ref)
    except (ValueError, OSError) as exc:
        warnings.append("the footprint sizes on the board were not checked, and the parts "
                        f"offered are 0402: {exc}")
        return None


def _nobody_to_ask(suppliers: list[str], off_size: list[str]) -> str | None:
    if not {"jlcpcb", "digikey"} & set(suppliers):
        return "JLCPCB and DigiKey, the two that are searched for parts, are not in suppliers"
    if off_size:
        return f"{off_size[0].split(':')[0]}, and the parts known here are 0402"
    return None


def _stock_pools(case: mto.MatchingCase, suppliers: list[str], boards: int) -> tuple:
    """``(pools or None, what went wrong)``."""
    if "jlcpcb" not in suppliers:
        return None, None
    try:
        return ms.buyable(_tops(case.pb), case.pb.rig, boards=boards,
                          slots=max(len(s) for s in case.layouts)), None
    except ConnectionError as exc:
        return None, str(exc)


def _digikey_pools(case: mto.MatchingCase, nets: list, suppliers: list[str],
                   boards: int) -> tuple:
    """``(pools or None, what went wrong, why it was not asked)``. A missing key is no
    failure: the other sets stand without it."""
    if "digikey" not in suppliers:
        return None, None, None
    try:
        pools, not_asked = mdk.buyable(
            mdk.values_in_play(nets, _WORTH_DB), _tops(case.pb), case.pb.rig, boards=boards,
            slots=max(len(s) for s in case.layouts))
    except ConnectionError as exc:
        return None, str(exc), None
    return pools, None, not_asked


def _in_stock(case: mto.MatchingCase, nets: list, suppliers: list[str], ask: dict,
              off_size: list[str], warnings: list) -> tuple[dict, ms.Pools | None, dict]:
    """``(the buyable set, the parts to fill an own network with, {supplier not asked: why})``."""
    nobody = _nobody_to_ask(suppliers, off_size)
    asked = [] if nobody else suppliers
    pools, failed = _stock_pools(case, asked, ask["boards"])
    market, failed_too, no_key = _digikey_pools(case, nets, asked, ask["boards"])
    buy: dict = {"ok": bool(pools or market), "options": []}
    wrong = [f"{who}: {why}" for who, why in (("JLCPCB", failed), ("DigiKey", failed_too)) if why]
    if buy["ok"]:
        warnings += wrong
    else:
        buy["error"] = nobody or "; ".join(wrong + [f"DigiKey: {no_key}"] * bool(no_key))
        warnings.append(f"no part in stock was looked at: {buy['error']}")
    if pools:
        buy.update(pools.about, options=_buyable(case, pools, ask, "JLCPCB"),
                   values_tried=len(pools.closest))
        warnings += [f"catalogue: {p}" for p in pools.about["problems"]]
    if market:
        buy["digikey"] = market.about
        buy["options"] += _buyable(case, market, ask, "DigiKey")
        warnings += [f"DigiKey: {p}" for p in market.about["problems"]]
    return buy, pools or market, {"digikey": no_key} if no_key else {}


def _own_set(case: mto.MatchingCase, own_parts: list, pools: ms.Pools | None, suppliers: list,
             ask: dict) -> dict:
    grid = case.pb.grid
    need = (float(grid.min()), float(grid.max()))
    try:
        got = [ms.own_part(spec, need_hz=need, suppliers=suppliers) for spec in own_parts]
        fill = pools.closest if pools else mt.catalog_parts(_tops(case.pb), case.pb.rig)[0]
        net = _own(case, [(p, slot) for p, slot, _notes in got], fill,
                   ask["penalty"], ask["tol"], ask["seed"])
    except (ValueError, OSError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}
    shown = _shown(case.pb, net, ask["tol"], ask["seed"], ask["boards"])
    notes = [n for _p, _s, ns in got for n in ns]
    named = {ms.code_of(p.data.row): p.data.mpn for p, _s, _n in got if p.data.row}
    for code, (row, n) in ms.uses(net["parts"]).items():
        need = max(n * ask["boards"], row["assembly_moq"] or 0)
        if code in named and (row["assembly_stock"] or 0) < need:
            notes.append(f"{named[code]}: {row['assembly_stock'] or 0} in stock at JLCPCB, "
                         f"{need} needed")
    return {"ok": True, **shown, "notes": [*notes, *shown["notes"]]}


def compare_antenna_match(
    antenna: str | dict,
    bands_hz: list,
    own_parts: list | None = None,
    boards: int = 100,
    topology: str | None = None,
    pcb_path: str | None = None,
    antenna_ref: str | None = None,
    port_extension: dict | None = None,
    installed: dict | str | None = None,
    stack: dict | None = None,
    suppliers: list | None = None,
    bar_db: float = -10.0,
    part_penalty_db: float = 0.15,
    z0_ohm: float = 50.0,
    seed: int = 1,
) -> dict:
    """Compare an antenna match three ways: ideal, made of parts in stock now, and with your parts.

    Use it to choose: ``tune_antenna_match`` gives values, this gives part numbers,
    stock, price and what each choice gives up against ideal. No solver; some seconds,
    plus about 20 s the first time a catalogue is read (kept for an hour).

    ``antenna``, ``bands_hz``, ``topology``, ``pcb_path`` + ``antenna_ref``,
    ``port_extension``, ``installed``, ``stack``, ``bar_db``, ``part_penalty_db``: as in
    ``tune_antenna_match``. ``own_parts`` (up to 3): part numbers, or ``{mpn, value, s2p,
    slot, q, q_hz, srf_hz, tolerance}``, any that tell what the part is; ``s2p`` is the
    maker's two-port file and the most exact. ``boards``: the stock and price tier.
    ``suppliers``: of ``jlcpcb`` (no key), ``digikey`` (your key), both searched for parts,
    and ``mouser`` (your key; price and stock of the chosen parts); ``[]`` asks nobody.

    Returns ``ideal`` (with ``same_values_built``: those values in typical parts),
    ``buyable`` ``{ok, options, series, problems, digikey}``, each option ``supplier``'s
    parts alone, ``chosen_for``
    recommended | most power | lowest part cost | fewest parts | most boards pass, with
    ``parts``, ``cost`` (``order_usd_per_board``: minimum orders and fees in it),
    ``notes``, ``tolerance.yield_at_bar`` and ``versus_ideal``;
    ``own``; ``comparison`` (one row a choice: SHOW IT) and ``tradeoffs``; ``verdict``
    is of the set ``verdict_of`` names, ``typical parts`` where nothing that can be
    ordered was graded. A part's ``basis`` is ``measured``, ``datasheet`` or
    ``typical`` (its family's model, not that part). Pass a choice's ``assignments``
    to ``apply_antenna_match``. ``display_only`` results hold Mouser data: do not save
    them. ``{ok: False, error}`` on bad input."""
    t0 = time.monotonic()
    warnings: list[str] = []
    try:
        asked = _suppliers(suppliers)
        n_boards = _boards(boards)
        mine = _own_list(own_parts)
        ask = {"penalty": mto._number(part_penalty_db, "part_penalty_db", strict=False),
               "tol": mto._tolerance(None), "seed": int(seed), "boards": n_boards}
        case = mto.matching_case(
            antenna, bands_hz, topology=topology, pcb_path=pcb_path, antenna_ref=antenna_ref,
            port_extension=port_extension, installed=installed, stack=stack, bar_db=bar_db,
            z0_ohm=z0_ohm, warnings=warnings)
        if topology is None:
            warnings += [*(case.board["warnings"] if case.board else []),
                         *mto._maybe_fitted(antenna, installed, case.board)]
        off_size = mto._off_size(_sized_board(case, antenna, pcb_path, antenna_ref,
                                              warnings))
        warnings += off_size
        ideal, typical, nets = _ideal(case, ask["penalty"], ask["tol"], ask["seed"])
    except (ValueError, OSError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}
    buy, pools, not_asked = _in_stock(case, nets, asked, ask, off_size, warnings)
    own = _own_set(case, mine, pools, asked, ask) if mine else None
    rows = [(": ".join(("buyable" if o["supplier"] == "JLCPCB" else o["supplier"],
                        ", ".join(o["chosen_for"]))), o) for o in buy["options"]]
    if own and own["ok"]:
        rows.append(("your parts", own))
    if not rows:
        warnings.append("the verdict is of typical parts, values only: no part that can be "
                        "ordered was graded")
        rows = [("typical parts (values only)",
                 _shown(case.pb, typical, ask["tol"], ask["seed"], n_boards))]
    for _name, row in rows:
        row["versus_ideal"] = _against(row, ideal)
    market = _add_offers([row for _name, row in rows], asked, warnings)
    if not_asked and not any(p["mpn"] for _name, row in rows for p in row["parts"].values()):
        market = {**market, "not_asked": {**not_asked, **market.get("not_asked", {})}}
    lead_name, lead = rows[0]
    if not lead["meets_bar"]:
        lead_name, lead = min(rows, key=lambda r: r[1]["s11_worst_db"])
    limits = mto._limits(case.pb)
    bypass_parts = tuple(mt.JUMPER if mt.slot_role(s) == "series" else mt.DNP
                         for s in lead["values"])
    bypass = case.pb.grade(tuple(lead["values"]), bypass_parts)
    warnings += [n for n in lead["notes"] if n not in warnings]
    verdict, notes = mto._verdict(lead, bypass, limits, case.pb.bar_db, lead["n_parts"])
    warnings += notes
    refs = ({s: r["ref"] for s, r in case.board["slots"].items()}
            if case.board and case.board["topology"] else None)
    return {"ok": True, "verdict": verdict, "verdict_of": lead_name, "ideal": ideal, "buyable": buy,
            **({"own": own} if own else {}),
            **({"typical": rows[0][1]} if not buy["options"] and not (own and own["ok"])
               else {}),
            "comparison": [_line("ideal (cannot be built)", ideal),
                           *(_line(name, row) for name, row in rows)],
            "tradeoffs": _tradeoffs(ideal, rows, case.pb.bar_db),
            "bypass": bypass, "limits": limits, "topology": case.topology,
            **({"refs": refs} if refs else {}), "antenna": case.antenna,
            "boards": n_boards, "bar_db": case.pb.bar_db, **market, "warnings": warnings,
            "not_included": "0R jumpers, shipping and attrition in the cost; "
                            "spread of the antenna itself in boards_that_pass; its radiation "
                            "efficiency, the tracks between the slots, "
                            "coupling between the parts, and what a maker's own reference "
                            "plane adds or hides: up to 20 % at 1-3 nH",
            "wall_s": round(time.monotonic() - t0, 2)}
