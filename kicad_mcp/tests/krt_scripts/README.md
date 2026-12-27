# Checks of KRT that run in KRT's own Python

Each `check_*.py` was the test of one of our KRT patches. KiCadRoutingTools fixed the fault
itself in 0.25.2, so the patch is gone and its test lives here: a KRT that loses the fix still
turns our suite red. `test_krt_upstream_fixes_992.py` runs them with the Python of the KRT in use.

By hand, from `kicad_mcp/`:

    K=$PWD/../references/KiCadRoutingTools
    KRT_ROOT=$K PYTHONPATH=$K:$K/py_router:$K/rust_router $K/.venv/bin/python tests/krt_scripts/<name>.py

`KRT#n` is an issue of KiCadRoutingTools.
