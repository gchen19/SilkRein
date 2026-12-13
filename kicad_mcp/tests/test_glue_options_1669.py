"""SR-1669 — ``_RunOptions`` mirrors ``glue._run_once``'s keyword surface exactly.

The extracted stages read their knobs off one frozen ``_RunOptions`` built at the top of
``_run_once``. If a lever is added to the signature without its field, construction raises
``TypeError`` on every build; if a default drifts, a stage reading ``opts.x`` and the driver
reading ``x`` disagree silently. Both are pinned here, against the live signature.
"""
from __future__ import annotations

import dataclasses
import inspect

import pytest

from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.glue_options import _RunOptions

PARAMS = inspect.signature(_run_once).parameters
KEYWORDS = [n for n, p in PARAMS.items() if p.kind is inspect.Parameter.KEYWORD_ONLY]
FIELDS = dataclasses.fields(_RunOptions)


def test_fields_are_the_keywords_in_order_less_diag():
    assert [f.name for f in FIELDS] == [n for n in KEYWORDS if n != "diag"]
    assert next(iter(PARAMS)) == "spec"                  # positional, never an option
    assert PARAMS["spec"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD


@pytest.mark.parametrize("field", FIELDS, ids=lambda f: f.name)
def test_default_matches_the_signature(field):
    assert field.default == PARAMS[field.name].default
    assert type(field.default) is type(PARAMS[field.name].default)


def test_frozen():
    opts = _RunOptions()
    with pytest.raises(dataclasses.FrozenInstanceError):
        opts.port_labels = True


def test_built_from_the_declash_passthru_shape():
    """``_run_once`` builds its options from the ``locals()`` capture it already takes for the
    declash gate (every parameter but spec / diag / the two declash markers) plus those markers.
    That dict has exactly the fields' keys, so the construction cannot silently drop a lever."""
    passthru = {n: PARAMS[n].default for n in KEYWORDS
                if n not in ("diag", "_declash_seed", "_declash_round")}
    opts = _RunOptions(**passthru, _declash_seed=None, _declash_round=0)
    assert dataclasses.asdict(opts) == {f.name: f.default for f in FIELDS}
