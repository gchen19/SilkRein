"""Wireless-vendor manufacturer aliases are shared across the distributor
backends (issue SR-330).

The three distributor backends keep their own historical ``_MFG_ALIASES``
tables; the connectivity-vendor entries come from one shared source
(``footprints/vendor_aliases.py``) merged into each. These tests pin that the
merge happened and that ranking-needle expansion resolves a radio vendor.
"""
from __future__ import annotations

import pytest

from kicad_mcp.footprints.vendor_aliases import WIRELESS_MFG_ALIASES
from kicad_mcp.footprints import lcsc, digikey, mouser


BACKENDS = [lcsc, digikey, mouser]


@pytest.mark.parametrize("backend", BACKENDS, ids=lambda b: b.__name__)
@pytest.mark.parametrize("vendor", sorted(WIRELESS_MFG_ALIASES))
def test_wireless_vendor_in_every_backend_alias_table(backend, vendor):
    assert vendor in backend._MFG_ALIASES
    assert backend._MFG_ALIASES[vendor] == WIRELESS_MFG_ALIASES[vendor]


@pytest.mark.parametrize("backend", BACKENDS, ids=lambda b: b.__name__)
def test_needles_expand_for_nordic(backend):
    needles = backend._manufacturer_needles("Nordic Semiconductor")
    assert "nordic" in needles and "nrf" in needles


@pytest.mark.parametrize("backend", BACKENDS, ids=lambda b: b.__name__)
def test_existing_vendor_aliases_unchanged(backend):
    # Merge must be additive — a pre-existing vendor is untouched.
    assert backend._MFG_ALIASES["nxp"] == ["nxp", "freescale"]
