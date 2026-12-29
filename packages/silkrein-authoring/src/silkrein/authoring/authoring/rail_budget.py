"""Per-rail budget of an existing schematic: does each regulator carry its load?

The inverse of :func:`.power_synth_design.synthesize_power_tree`, with its policy
(:mod:`.power_synth_policy`) and its thermal model. For each regulator and output rail:

**Output current.** ``I_load`` is the sum over the parts on the rail, plus the input
current of each regulator fed from it. ``I_load > I_out(max)`` is an error;
``I_load (1 + 0.30) > I_out(max)`` a warning (``DEFAULT_HEADROOM_FRACTION``, the margin the
synthesis sizes with).

**Input current of a regulator**, which loads the rail above::

    linear, load switch   I_in = I_out + I_q
    switcher              I_in = V_out I_out / (efficiency V_in(min))

The first is Kirchhoff's current law, the second energy conservation; both as in
``power_synth_stages._stage``. ``I_q`` is the quiescent current stated or in the
datasheet table, else the synthesis' 2 mA allowance, named in ``assumptions``.

**Dropout headroom**, linear regulators: ``V_in(min) - V_out`` against the dropout
voltage at the load (the definition of dropout voltage in any LDO datasheet).

**Dissipation**::

    linear        P = (V_in(max) - V_out) I_load      (_max_drop, as the synthesis)
    load switch   P = I_load^2 R_on                   (Joule's law)
    switcher      P = V_out I_load (1/efficiency - 1) (energy conservation)
    T_j = T_ambient + P theta_JA

``T_j`` over the maximum (125 C unless stated) is an error; over it only with
``theta_JA`` raised by the synthesis' 0.70 derating (``junction_c``), a warning.

**Feedback**, a regulator with a feedback pin: the voltage its divider sets with the
reference voltage, within 5 % of the rail's (:mod:`.rail_budget_feedback`, #867).
``output_v_source`` says where ``output_v`` is from: the ``rail name``, the ``spec``,
``stated``, or the ``divider`` for a rail nobody gives a voltage.

What is never assumed
    A current nobody stated is **not zero**. The part is named and the sum becomes a
    lower bound: it can prove an overload, never a pass. The same holds for a limit, a
    dropout, an efficiency or an input range that is neither stated nor in a datasheet
    table. Such a check is ``not_assessed`` with the ``reason`` and, in ``needs``, the
    input that would unlock it. In particular the synthesis' 0.3 V dropout and its
    switcher efficiencies are NOT used here: they choose a part, they do not describe
    the one on the sheet.

    A nominal voltage is not a minimum. The input range is the one stated, or +-5 % of
    a rail that a linear regulator or a switcher on the sheet makes (``_pre_window``).
    A battery or a connector needs ``rail_voltages={"+BATT": [3.0, 4.2]}``.

    A battery charger's charging current is on no rail's load, so its dissipation is never
    judged and its input current has to be stated.

    A resistor to ground takes V / R. One to a signal takes at most that and maybe
    nothing: both ends are tried.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.rail_voltages import match_rail_voltages
from silkrein.authoring.authoring.power_synth_policy import (
    DEFAULT_HEADROOM_FRACTION,
    LDO_GROUND_CURRENT_A,
    T_AMBIENT_C,
    T_JUNCTION_MAX_C,
    junction_c,
)
from silkrein.authoring.authoring.power_synth_stages import _max_drop, _pre_window
from silkrein.authoring.authoring.rail_budget_feedback import Feedback, take_divider_voltages
from silkrein.authoring.authoring.rail_budget_limits import (
    Limits,
    Span,
    check_settings,
    number,
)
from silkrein.authoring.authoring.rail_budget_loads import (
    LINEAR,
    LOAD_SWITCH,
    SWITCHER,
    Load,
    Rails,
    Reg,
)
from silkrein.parts.extraction.electrical_characteristics import load_ec_dir

FINDINGS, NO_FINDINGS, PARTLY, NOT_ASSESSED, NOT_APPLICABLE = (
    "findings", "no_findings", "partly_assessed", "not_assessed", "not_applicable")
_CHECKS = ("output_current", "dropout", "dissipation", "feedback")


@dataclass
class _Voltages:
    """What the caller said of rail voltages: nominal values and ranges."""

    nominal: dict[str, float] = field(default_factory=dict)
    window: dict[str, list[float]] = field(default_factory=dict)
    unmatched: list[str] = field(default_factory=list)      # names of no net


def _read_voltages(given: dict, nets) -> _Voltages:
    # as annotate() reads the same argument: a full net name, or its last part
    # (``VBAT`` for ``/power/VBAT``, on every sheet that has one)
    applied, unmatched = match_rail_voltages(nets, given)
    out = _Voltages(unmatched=unmatched)
    for net, highest in applied.items():
        if highest < 0:
            continue    # a negative rail: no regulator here is budgeted on it
        _read_voltage(out, net, given[net if net in given else net.rsplit("/", 1)[-1]])
    return out


def _read_voltage(out: _Voltages, net: str, v) -> None:
    where = f"rail_voltages[{net!r}]"
    if isinstance(v, (list, tuple)) and len(v) == 2:
        low, high = (number(where, x) for x in v)
        if low > high:
            msg = f"{where}: [min, max], not {list(v)}"
            raise ValueError(msg)
        out.window[net] = [low, high]
        out.nominal[net] = (low + high) / 2
    else:
        out.nominal[net] = number(where, v)


def _unknown(reason: str, needs: list[str], **seen) -> dict:
    return {"status": NOT_ASSESSED, "reason": reason, "needs": needs, **seen}


def _amps(x: float) -> float:
    return round(x, 6)


class _Budget:
    def __init__(self, rails: Rails, loads: dict, volts: _Voltages,
                 limits: dict[str, Limits], ambient_c: float):
        self.rails, self.volts = rails, volts
        self.limits, self.ambient_c = limits, ambient_c
        self.totals: dict[str, float] = {}
        self.part_loads: dict[tuple[str, str], float] = {}
        self._loads: dict[str, Load] = {}
        self._open: list[str] = []
        self._asked: set[str] = set()                       # rails whose load a row used
        self.stated: list[tuple[str, str, float]] = []      # (loads key, rail, amps)
        self._read_loads(loads)

    # -- stated loads --------------------------------------------------------
    def _read_loads(self, loads: dict) -> None:
        parts, rail_of = self.rails.graph.components, self.rails.rail_of
        for key, value in loads.items():
            where = f"loads[{key!r}]"
            if key in parts and isinstance(value, dict):
                for net, amps in value.items():
                    if net not in rail_of or key not in dict(self.rails.parts_on(rail_of[net])):
                        msg = f"{where}: {key} has no pin on {net!r}"
                        raise ValueError(msg)
                    at = (key, rail_of[net])
                    if (reg := self.rails.regs.get(key)) and at[1] in reg.outputs:
                        msg = f"{where}: {net!r} is what {key} makes; state it as a rail total"
                        raise ValueError(msg)
                    self.part_loads[at] = self.part_loads.get(at, 0.0) + number(
                        f"{where}[{net!r}]", amps, zero=True)
                    self.stated.append((key, at[1], float(amps)))
            elif key in parts:
                rail = self._only_rail(key, where)
                self.part_loads[key, rail] = number(where, value, zero=True)
                self.stated.append((key, rail, float(value)))
            elif key in rail_of:
                rail = rail_of[key]
                if rail in self.totals:
                    msg = f"{where}: the total of {rail} is already given under another net"
                    raise ValueError(msg)
                self.totals[rail] = number(where, value, zero=True)
                self.stated.append((key, rail, float(value)))
            else:
                msg = f"{where}: no part or net of that name"
                raise ValueError(msg)

    def _only_rail(self, ref: str, where: str) -> str:
        """The one rail a plain number for ``ref`` can mean."""
        reg = self.rails.regs.get(ref)
        if reg is not None and reg.input is not None:
            return reg.input
        pins: dict[str, list[str]] = {}
        for pin, net in self.rails.pins.get(ref, ()):
            pins.setdefault(self.rails.rail_of[net], []).append(pin)
        on = sorted(r for r, at in pins.items()
                    if (self.rails.is_power(r) or self.rails.feeding(r))
                    and not (reg is not None and r in reg.outputs)
                    and self.rails.no_load(ref, at) is None)
        if len(on) != 1:
            msg = (f"{where}: {ref} is on {len(on)} rails ({', '.join(on) or 'none'}); "
                   f"state the current for each, as {{{ref!r}: {{rail: amps}}}}")
            raise ValueError(msg)
        return on[0]

    def unused_loads(self) -> list[dict]:
        """The stated currents that no row above used: they are on a rail that no
        regulator found here feeds, and on none that such a rail feeds."""
        return [{"load": key, "rail": rail, "amps": amps,
                 "reason": f"{amps:g} A on {rail} was used by no regulator check "
                           f"(no regulator is known to feed {rail})"}
                for key, rail, amps in self.stated if amps and rail not in self._asked]

    # -- voltages ------------------------------------------------------------
    def stated_window(self, rail: str) -> list[float] | None:
        stated = [w for n, w in self.volts.window.items() if self.rails.rail_of[n] == rail]
        return [min(w[0] for w in stated), max(w[1] for w in stated)] if stated else None

    def window(self, rail: str) -> list[float] | None:
        """The rail's lowest and highest voltage, where somebody vouches for them."""
        if stated := self.stated_window(rail):
            return stated
        nominal, makers = self.rails.rails[rail].volts, self.rails.feeding(rail)
        if nominal is not None and makers and all(
                m.topology in (LINEAR, SWITCHER) for m in makers):
            return _pre_window(nominal)
        return None

    # -- loads ---------------------------------------------------------------
    def load(self, rail: str) -> Load:
        """The current the rail delivers."""
        self._asked.add(rail)
        if rail in self._loads:
            return self._loads[rail]
        if rail in self._open:
            loop = " > ".join([*self._open[self._open.index(rail):], rail])
            return Load(missing={rail: f"the rails feed each other ({loop}); state its total load"})
        self._open.append(rail)
        out = Load()
        for ref, pins in self.rails.parts_on(rail):
            self._add_part(out, rail, ref, pins)
        self._open.pop()
        if rail in self.totals:
            out = self._with_total(out, self.totals[rail])
        elif not (out.parts or out.missing or out.bounded):
            out.missing[rail] = "no load recognised on it; state its total"
        if not any("feed each other" in why for why in out.missing.values()):
            self._loads[rail] = out
        return out

    @staticmethod
    def _with_total(parts: Load, total: float) -> Load:
        """The rail's stated total stands for its parts; one below what those parts are
        known to draw does not."""
        said = [] if total >= parts.amps else [
            f"the stated total of {total:g} A is below the parts' {parts.amps:g} A, which is used"]
        return Load(amps=max(total, parts.amps), parts=dict(parts.parts),
                    not_counted=parts.not_counted, assumed=[*parts.assumed, *said])

    def _add_part(self, out: Load, rail: str, ref: str, pins: list[str]) -> None:
        reg = self.rails.regs.get(ref)
        if (ref, rail) in self.part_loads:
            out.add(ref, self.part_loads[ref, rail])
        elif reg is not None and rail in reg.outputs:
            return
        elif reg is not None and rail == reg.input:
            self._add_regulator(out, reg)
        elif why := self.rails.no_load(ref, pins):
            out.not_counted[ref] = why
        elif self.rails.is_resistor(ref):
            amps, grounded = self.rails.resistor(ref, self.rails.rails[rail].volts)
            if amps is None:
                out.missing[ref] = "its value or the rail's voltage cannot be read"
            elif grounded:
                out.add(ref, amps)
            else:
                out.bounded[ref] = amps
        else:
            out.missing[ref] = ("which of its inputs carries the current is not known"
                                if reg is not None and rail in reg.inputs and reg.input is None
                                else "no current stated")

    def _add_regulator(self, out: Load, reg: Reg) -> None:
        """The input current of ``reg``, from the load on its outputs."""
        if reg.charger:
            out.missing[reg.ref] = "it also charges a battery; state its input current"
            return
        loads = {r: self.load(r) for r in reg.outputs}
        for load in loads.values():
            out.missing.update(load.missing)
        for r in reg.outputs:
            if len(self.rails.feeding(r)) > 1:
                out.missing[reg.ref] = f"its share of {r}, which has several sources, is not known"
                return
        if reg.topology == SWITCHER:
            self._add_switcher(out, reg, loads)
        elif reg.topology in (LINEAR, LOAD_SWITCH):
            iq = self.limits[reg.ref].get("quiescent_a")
            if iq is None:
                out.assumed.append(f"{reg.ref}: {LDO_GROUND_CURRENT_A * 1e3:g} mA of its own")
            out.add(reg.ref, sum(x.amps for x in loads.values())
                    + (LDO_GROUND_CURRENT_A if iq is None else iq.high))
            if extra := sum(sum(x.bounded.values()) for x in loads.values()):
                out.bounded[reg.ref] = extra
        else:
            out.missing[reg.ref] = "its topology is not known, so nor is its input current"

    def _add_switcher(self, out: Load, reg: Reg, loads: dict[str, Load]) -> None:
        """Judged at the lowest input, where it draws the most. Without an input range or
        an efficiency only the least it can draw is added: the highest input, no loss."""
        eff, window = self.limits[reg.ref].get("efficiency"), self.window(reg.input)
        lacking = [f"the output voltage of {r}" for r in loads if self.rails.rails[r].volts is None]
        lacking += [] if eff else ["its efficiency"]
        lacking += [] if window else [f"the input range of {reg.input}"]
        if lacking:
            out.missing[reg.ref] = f"{', '.join(lacking)} not known, so nor is its input current"
        watts = sum((self.rails.rails[r].volts or 0.0) * x.amps for r, x in loads.items())
        more = sum((self.rails.rails[r].volts or 0.0) * sum(x.bounded.values())
                   for r, x in loads.items())
        if window is None:
            return
        if eff is None:
            out.add(reg.ref, watts / window[1])
            return
        least = watts / (eff.high * window[0])
        out.add(reg.ref, least)
        if (extra := (watts + more) / (eff.low * window[0]) - least) > 0:
            out.bounded[reg.ref] = extra

    # -- checks --------------------------------------------------------------
    @staticmethod
    def _load_needs(load: Load) -> tuple[str, list[str]]:
        names = ", ".join(load.missing)
        return (f"the current of {len(load.missing)} part(s) is not known: {names}",
                [f"loads: {ref} ({why})" for ref, why in load.missing.items()])

    def check_current(self, reg: Reg, rail: str, load: Load) -> dict:
        limit = self.limits[reg.ref].get("i_out_max_a")
        seen = {"load_a": _amps(load.amps), "load_is_lower_bound": load.most is None,
                "limit": limit.as_dict() if limit else None}
        if len(reg.outputs) > 1:
            return _unknown("it has several outputs, and one rating cannot be split over them",
                            ["the datasheet's rating of each output"], **seen)
        if limit is None:
            return _unknown("the regulator's rated output current is not known",
                            [f"regulators.{reg.ref}.i_out_max_a",
                             *(self._load_needs(load)[1] if load.most is None else [])], **seen)
        return self._against_rating(reg, rail, load, limit, seen)

    def _against_rating(self, reg: Reg, rail: str, load: Load, limit: Span, seen: dict) -> dict:
        shared = [r.ref for r in self.rails.feeding(rail) if r.ref != reg.ref]
        if load.amps > limit.high:
            if shared:
                return _unknown(f"{', '.join(shared)} also feeds the rail and the split is "
                                "not known", ["which source carries the rail"], **seen)
            return {"status": FINDINGS, "severity": "error", **seen,
                    "message": f"{reg.ref} ({reg.value}) delivers {load.amps:.4g} A or more to "
                               f"{rail} and is rated {limit.high:g} A"}
        if load.most is None:
            return _unknown(*self._load_needs(load), **seen)
        return self._against_margin(reg, rail, load, limit, seen, shared=bool(shared))

    @staticmethod
    def _against_margin(reg: Reg, rail: str, load: Load, limit: Span, seen: dict, *,
                        shared: bool) -> dict:
        budget = load.most * (1 + DEFAULT_HEADROOM_FRACTION)
        seen["load_max_a"] = _amps(load.most)
        if load.most > limit.low:
            return _unknown("the load is between the best and the worst it can be against the "
                            "rating", [f"regulators.{reg.ref}.i_out_max_a",
                                       *(f"loads: {r}" for r in load.bounded)], **seen)
        if budget > limit.low and not shared:
            return {"status": FINDINGS, "severity": "warning", **seen,
                    "message": f"{reg.ref} ({reg.value}) delivers {load.most:.4g} A to {rail} and "
                               f"is rated {limit.low:g} A: less than the "
                               f"{DEFAULT_HEADROOM_FRACTION:.0%} margin a new design gets"}
        return {"status": NO_FINDINGS, **seen}

    def _input_unknown(self, reg: Reg) -> dict | None:
        if reg.input is None:
            return _unknown(
                f"its input rail is not known ({', '.join(reg.inputs) or 'no supply pin found'})",
                [f"regulators.{reg.ref}.input_rail"])
        return None

    def check_dropout(self, reg: Reg, rail: str, load: Load) -> dict:
        if reg.topology in (SWITCHER, LOAD_SWITCH):
            return {"status": NOT_APPLICABLE, "reason": f"a {reg.topology} has no dropout voltage"}
        if reg.topology != LINEAR:
            return _unknown("its topology is not known", [f"regulators.{reg.ref}.topology"])
        if lost := self._input_unknown(reg):
            return lost
        vout, vin = self.rails.rails[rail].volts, self.rails.rails[reg.input].volts
        window = self.window(reg.input)
        if vout is not None and (vin is not None or window is not None):
            return self._headroom(reg, rail, load, (window[0] if window else vin, vout),
                                  ranged=window is not None)
        return _unknown("a rail voltage is not known", [
            f"rail_voltages.{r}" for r, v in ((rail, vout), (reg.input, vin)) if v is None])

    def _headroom(self, reg: Reg, rail: str, load: Load, volts: tuple[float, float], *,
                  ranged: bool) -> dict:
        """The verdict at ``volts``, the lowest input known and the output. ``ranged``:
        that input is a real minimum."""
        vin, vout = volts
        headroom = vin - vout
        drop = self.limits[reg.ref].dropout(vout, load.amps)
        seen = {"headroom_v": round(headroom, 4), "v_in_v": round(vin, 4),
                "v_in_basis": "minimum" if ranged else "nominal, not a minimum",
                "dropout": drop.as_dict() if drop else None}
        if headroom < max(0.0, (drop.low or 0.0) if drop else 0.0):
            return {"status": FINDINGS, "severity": "error", **seen,
                    "message": f"{reg.ref} ({reg.value}) has {headroom:.3g} V between {reg.input} "
                               f"and {rail}"
                               + (f" and needs {drop.low:g} V" if drop and drop.low else
                                  ": the input is below the output")}
        needs = []
        if not ranged:
            needs.append(f"rail_voltages.{reg.input} as [min, max]")
        if drop is None or drop.high is None:
            needs.append(f"regulators.{reg.ref}.dropout_v at the load")
        if drop and drop.source != "stated" and load.most is None:
            needs += self._load_needs(load)[1]
        if needs:
            return _unknown("the headroom cannot be judged without the input's minimum and the "
                            "dropout at the load", needs, **seen)
        if headroom < drop.high:
            return _unknown("the rows of the datasheet table disagree on whether this is enough",
                            [f"regulators.{reg.ref}.dropout_v at the load"], **seen)
        return {"status": NO_FINDINGS, **seen}

    def _loss(self, reg: Reg, rail: str) -> tuple[float | None, float | None, list[str]]:
        """``(factor low, factor high, needs)`` with P = factor x I, or I^2 for a load
        switch. The low one is what the known inputs prove."""
        lim = self.limits[reg.ref]
        if reg.topology == LOAD_SWITCH:
            ron = lim.get("on_resistance_ohm")
            return (ron.low, ron.high, []) if ron else (
                None, None, [f"regulators.{reg.ref}.on_resistance_ohm"])
        vout = self.rails.rails[rail].volts
        if vout is None:
            return None, None, [f"rail_voltages.{rail}"]
        if reg.topology == SWITCHER:
            eff = lim.get("efficiency")
            return (vout * (1 / eff.high - 1), vout * (1 / eff.low - 1), []) if eff else (
                None, None, [f"regulators.{reg.ref}.efficiency at the load"])
        window, vin = self.window(reg.input), self.rails.rails[reg.input].volts
        if window:
            drop = max(0.0, _max_drop(window, vout))
            return drop, drop, []
        needs = [f"rail_voltages.{reg.input} as [min, max]"]
        return (None if vin is None else max(0.0, vin - vout)), None, needs

    def _heat_unknown(self, reg: Reg) -> dict | None:
        """Why this part's dissipation cannot be computed at all, if so."""
        if reg.topology not in (LINEAR, SWITCHER, LOAD_SWITCH):
            return _unknown("its topology is not known", [f"regulators.{reg.ref}.topology"])
        if reg.charger:
            return _unknown("its loss also depends on the battery's charging current, which is "
                            "not modelled", ["a thermal analysis of the part"])
        if len(reg.outputs) > 1:
            return _unknown("it has several outputs, which heat it together",
                            ["a thermal analysis of the part"])
        return self._input_unknown(reg) if reg.topology == LINEAR else None

    def check_dissipation(self, reg: Reg, rail: str, load: Load) -> dict:
        if lost := self._heat_unknown(reg):
            return lost
        low, high, needs = self._loss(reg, rail)
        power = 2 if reg.topology == LOAD_SWITCH else 1
        theta = self.limits[reg.ref].get("theta_ja_c_per_w")
        t_max = self.limits[reg.ref].stated.get("t_junction_max_c", T_JUNCTION_MAX_C)
        shared = len(self.rails.feeding(rail)) > 1
        p_low = None if low is None or shared else low * load.amps ** power
        p_high = None if high is None or load.most is None else high * load.most ** power
        seen = {"loss_w": None if p_low is None else round(p_low, 4),
                "loss_max_w": None if p_high is None else round(p_high, 4),
                "theta_ja_c_per_w": theta.as_dict() if theta else None,
                "ambient_c": self.ambient_c, "t_junction_max_c": t_max}
        if theta and p_low is not None and self.ambient_c + p_low * theta.low > t_max:
            return self._hot(reg, "error", p_low, self.ambient_c + p_low * theta.low, seen)
        if load.most is None:
            needs = [*needs, *self._load_needs(load)[1]]
        if theta is None:
            needs = [*needs, f"regulators.{reg.ref}.theta_ja_c_per_w"]
        if needs:
            return _unknown("the loss or the package's thermal resistance is not known", needs,
                            **seen)
        return self._derated(reg, load, (p_low, p_high), theta, seen, shared=shared)

    def _derated(self, reg: Reg, load: Load, watts: tuple[float | None, float], theta: Span,
                 seen: dict, *, shared: bool) -> dict:
        p_low, p_high = watts
        t_max = seen["t_junction_max_c"]
        derated = junction_c(p_high, theta.high, self.ambient_c)
        seen["t_junction_c"] = round(self.ambient_c + p_high * theta.high, 1)
        seen["t_junction_derated_c"] = round(derated, 1)
        if derated <= t_max:
            return {"status": NO_FINDINGS, **seen}
        if shared or theta.low != theta.high or p_low != p_high:
            return _unknown("too hot at the worst of the figures given, not at the best",
                            [f"regulators.{reg.ref}.theta_ja_c_per_w",
                             *(f"loads: {r}" for r in load.bounded)], **seen)
        return self._hot(reg, "warning", p_high, derated, seen)

    def _hot(self, reg: Reg, severity: str, watts: float, t_j: float, seen: dict) -> dict:
        how = "" if severity == "error" else " with the thermal resistance derated by 0.70"
        return {"status": FINDINGS, "severity": severity, **seen,
                "message": f"{reg.ref} ({reg.value}) loses {watts:.3g} W and reaches about "
                           f"{t_j:.0f} C{how}, over {seen['t_junction_max_c']:g} C, at "
                           f"{self.ambient_c:g} C ambient"}

    # -- report --------------------------------------------------------------
    def row(self, reg: Reg, rail: str) -> dict:
        load = self.load(rail)
        return {
            "ref": reg.ref, "value": reg.value, "topology": reg.topology,
            "topology_basis": reg.topology_basis, "input_rail": reg.input,
            "output_rail": rail, "output_v": self.rails.rails[rail].volts,
            "output_v_source": self.rails.rails[rail].source,
            **({"internal_supplies": reg.internal} if reg.internal else {}),
            "loads": {k: _amps(v) for k, v in load.parts.items()},
            "loads_at_most": {k: _amps(v) for k, v in load.bounded.items()},
            "not_counted": load.not_counted, "assumptions": load.assumed,
            "output_current": self.check_current(reg, rail, load),
            "dropout": self.check_dropout(reg, rail, load),
            "dissipation": self.check_dissipation(reg, rail, load),
            "feedback": Feedback(self.rails, reg, rail).check(
                self.limits[reg.ref].reference(), self.stated_window(rail))}


def _collect(rows: list[dict]) -> tuple[list[dict], list[dict], int]:
    findings, unknown, passed = [], [], 0
    for row in rows:
        for check in _CHECKS:
            got = row[check]
            at = {"check": check, "ref": row["ref"], "rail": row["output_rail"]}
            if got["status"] == FINDINGS:
                findings.append({"severity": got["severity"], **at, "message": got["message"]})
            elif got["status"] == NOT_ASSESSED:
                unknown.append({**at, "reason": got["reason"], "needs": got["needs"]})
            passed += got["status"] == NO_FINDINGS
    return findings, unknown, passed


def _overall(findings: list, unknown: list, passed: int) -> str:
    if findings:
        return FINDINGS
    if unknown:
        return PARTLY if passed else NOT_ASSESSED
    return NO_FINDINGS if passed else NOT_ASSESSED


def check_rail_budget(
    graph: NetGraph,
    *,
    loads: dict | None = None,
    rail_voltages: dict | None = None,
    regulators: dict[str, dict] | None = None,
    electrical_characteristics_dir: str | None = None,
    ambient_c: float = T_AMBIENT_C,
) -> dict:
    """Judge each regulator of an annotated ``graph`` against the load it carries.

    ``loads`` are amps: ``{"U1": 0.05}``, ``{"U1": {"+3V3": 0.05, "VBAT": 1e-6}}`` for a
    part on several rails, or ``{"+3V3": 0.2}`` for a rail's total. ``rail_voltages``:
    ``{"+VSYS": 3.8}`` or ``{"+BATT": [3.0, 4.2]}``. ``regulators``: ``{"U4": {...}}`` with
    any of ``i_out_max_a``, ``dropout_v``, ``on_resistance_ohm``, ``efficiency`` (0-1),
    ``quiescent_a``, ``theta_ja_c_per_w``, ``t_junction_max_c``, ``v_ref`` (the voltage
    its feedback pin is held at), ``topology`` (``linear``,
    ``switcher``, ``load_switch``) and ``input_rail``; what is left out is read from the
    part's table in ``electrical_characteristics_dir``. The formulas, their source and what
    is never assumed are in the module's docstring.

    ``status`` is ``findings``, ``partly_assessed``, ``not_assessed`` or ``no_findings``
    (every check of every regulator ran and passed). A ``rail_voltages`` name that is no
    net is listed in ``unmatched_rail_voltages`` and otherwise ignored, as the other checks
    do; a load on a rail that no regulator here feeds is listed in ``unused_loads``.
    Raises ``ValueError`` on any other input that names nothing on the sheet, and on one
    that is no usable number.
    """
    if isinstance(ambient_c, bool) or not isinstance(ambient_c, (int, float)) \
            or not -273.15 < ambient_c < 1000:
        msg = f"ambient_c must be a temperature in C, not {ambient_c!r}"
        raise ValueError(msg)
    volts = _read_voltages(rail_voltages or {}, graph.nets)
    settings = check_settings(regulators or {}, graph.nets)
    rails = Rails(graph, volts.nominal, settings)
    if unknown := sorted(set(settings) - set(rails.regs)):
        msg = (f"regulators: {', '.join(unknown)} is no regulator found on this sheet; "
               f"found: {', '.join(rails.regs) or 'none'}")
        raise ValueError(msg)
    tables, problems = (load_ec_dir(electrical_characteristics_dir)
                        if electrical_characteristics_dir else ([], []))
    limits = {ref: Limits(graph.components[ref], settings.get(ref, {}), tables)
              for ref in rails.regs}
    take_divider_voltages(rails, {ref: lim.reference() for ref, lim in limits.items()})
    budget = _Budget(rails, loads or {}, volts, limits, float(ambient_c))
    rows = [budget.row(reg, rail) for reg in rails.regs.values() for rail in reg.outputs]
    findings, not_assessed, passed = _collect(rows)
    out = {"status": _overall(findings, not_assessed, passed), "regulators": rows,
           "findings": findings, "not_assessed": not_assessed,
           "not_a_rail_source": rails.skipped, "table_problems": problems}
    if volts.unmatched:
        out["unmatched_rail_voltages"] = volts.unmatched
    if unused := budget.unused_loads():
        out["unused_loads"] = unused
    if not rows:
        out["reason"] = "no regulator recognised by part number or symbol library"
    return out


__all__ = ["check_rail_budget"]
