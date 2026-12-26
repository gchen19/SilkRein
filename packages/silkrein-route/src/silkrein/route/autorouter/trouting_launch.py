"""Start Trouting with settings its command line does not take (#143).

Run by Trouting's own Python, never imported by SilkRein::

    trouting-python trouting_launch.py <trouting.py> <settings.json> <trouting's arguments>

``settings.json``: ``{"via_price": 4.0, "options": {"spoke_cost": 2.0}}``.
``via_price`` multiplies the via cost of every setup Trouting tries, so a run
still tries several and keeps the best. ``options`` sets attributes of
``router.Options``; a name Trouting does not have stops the run with an error, so a
setting can never be dropped without a word.
"""
import json
import sys
from pathlib import Path


def main() -> None:
    script, settings = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text())
    # This file's folder holds SilkRein modules; none of them is Trouting's business.
    sys.path[0] = str(script.parent)
    from trouting import cli, router
    price = settings.get("via_price")
    if price is not None:
        cli.SETUPS[:] = [(round(via * price, 3), plane) for via, plane in cli.SETUPS]
    for name, value in (settings.get("options") or {}).items():
        if not hasattr(router.Options, name):
            sys.exit(f"trouting has no setting {name!r}")
        setattr(router.Options, name, value)
    sys.argv = [str(script), *sys.argv[3:]]
    cli.main()


if __name__ == "__main__":
    main()
