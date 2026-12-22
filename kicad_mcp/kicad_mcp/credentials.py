# silkrein: alias of silkrein.core.credentials
"""``python -m kicad_mcp.credentials``: the entry point that works from either
install route. The code is ``silkrein.core.credentials`` (#399); importing this
name hands back that module itself.
"""
import sys

from silkrein.core import credentials as _impl

if __name__ == "__main__":
    raise SystemExit(_impl.main())

sys.modules[__name__] = _impl
