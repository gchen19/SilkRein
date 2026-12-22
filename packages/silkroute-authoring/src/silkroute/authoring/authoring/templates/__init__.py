"""Design-template library — synthesize a buildable circuit_spec from a name.

A *design template* maps a named jellybean topology + parameters to a
``{"parts": [...], "nets": [...]}`` circuit_spec dict — the same shape
``build_project`` consumes. This is *circuit synthesis*, distinct from:

  * sch_gd Layer-2 motifs (``bypass_rail`` / ``decoupler`` / ``oscillator``) —
    those lay out an *already-built* circuit;
  * datasheet layout recipes (``tps61235_fig39``) — those place a specific
    vendor IC's support parts on a board.

Templates run one level up: they emit the circuit, which then flows through
``build_project`` (and may afterwards be beautified by the motifs / recipes).

Public API::

    from kicad_mcp.authoring.templates import (
        synthesize_from_template, list_templates, TemplateError)

    result = synthesize_from_template("ne555_astable", {"freq": 1000, "duty": 0.6})
    # result = {"ok": True, "template": ..., "spec": {...},
    #           "achieved": {...}, "notes": [...], "available": [...]}

Register a new topology by adding it to ``TEMPLATES`` below; each callable
takes a ``params`` dict and returns ``{"template", "spec", "achieved",
"notes"}`` (see ``ne555.py``).
"""
from __future__ import annotations

from typing import Callable, Optional

from silkroute.authoring.authoring.templates.errors import TemplateError
from silkroute.authoring.authoring.templates import ble_soc, ne555

# name -> TemplateFn(params: dict) -> {"template","spec","achieved","notes"}
TemplateFn = Callable[[dict], dict]

TEMPLATES: dict[str, TemplateFn] = {
    "ble_soc_antenna": ble_soc.ble_soc_antenna,
    "ne555_astable": ne555.ne555_astable,
    "ne555_monostable": ne555.ne555_monostable,
    "ne555_pwm": ne555.ne555_pwm,
}

# One-line human summaries surfaced in the tool result / docs.
TEMPLATE_SUMMARIES: dict[str, str] = {
    "ble_soc_antenna": "Bluetooth LE SoC (nRF52832) + ANT-pin match + tuning pi + "
                       "ceramic antenna or U.FL; pose it with plan_rf_frontend",
    "ne555_astable": "555 astable oscillator (freq/duty -> Ra/Rb/C, "
                     "E24/E12 snapped)",
    "ne555_monostable": "555 monostable one-shot (pulse_width -> R/C); "
                        "TRIG input exposed",
    "ne555_pwm": "constant-frequency diode-steered 555 PWM (pot duty control "
                 "+ breakout header)",
}

__all__ = [
    "TEMPLATES",
    "TEMPLATE_SUMMARIES",
    "TemplateError",
    "synthesize_from_template",
    "list_templates",
]


def list_templates() -> list[dict]:
    """Return ``[{"name", "summary"}, ...]`` for every registered template."""
    return [{"name": n, "summary": TEMPLATE_SUMMARIES.get(n, "")}
            for n in sorted(TEMPLATES)]


def synthesize_from_template(name: str, params: Optional[dict] = None) -> dict:
    """Synthesize a circuit_spec from a named design template.

    Parameters
    ----------
    name : str
        A registered template name (see :func:`list_templates`).
    params : dict, optional
        Template-specific parameters; each template validates its own inputs
        and raises :class:`TemplateError` with an actionable message.

    Returns
    -------
    dict
        ``{"ok": True, "template": name, "spec": {"parts", "nets"},
        "achieved": {...}, "notes": [...], "available": [names]}``. The
        ``spec`` flows directly into ``build_project``.

    Raises
    ------
    TemplateError
        Unknown ``name`` or invalid ``params``.
    """
    if name not in TEMPLATES:
        raise TemplateError(
            f"unknown template {name!r}; available: {sorted(TEMPLATES)}")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise TemplateError(
            f"params must be a dict, got {type(params).__name__}")

    result = TEMPLATES[name](params)
    return {
        "ok": True,
        "template": result["template"],
        "spec": result["spec"],
        "achieved": result["achieved"],
        "notes": result["notes"],
        "available": sorted(TEMPLATES),
    }
