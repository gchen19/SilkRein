#!/bin/bash
# Install the two routers a SilkRein checkout does not bring at these versions, then build the
# five agent-written ones. Run it from the root of a checkout that already has KiCad 10,
# Java 25, Rust, g++ 13, kicad_mcp/.venv, Freerouting and Trouting (see CONTRIBUTING.md).
set -e
G="$HOME/.local/opt"

# KRT 0.25.0 from its own repository; reproduce.py points SilkRein here instead of at its pin
git clone --branch v0.25.0 --depth 1 https://github.com/drandyhaas/KiCadRoutingTools.git "$G/krt-0.25.0"
python3 -m venv "$G/krt-0.25.0/.venv"
"$G/krt-0.25.0/.venv/bin/pip" install numpy==2.5.5 scipy==1.18.1 shapely==2.2.0 pillow==13.0.0
"$G/krt-0.25.0/.venv/bin/python" "$G/krt-0.25.0/build_router.py" --from-source

# GridLess 0.2.0, built where SilkRein looks for it
git clone https://github.com/bat654321/GridLess.git "$G/gridless-src"
git -C "$G/gridless-src" checkout 22e9a10a2c41e838dea8e74718041354b060db6a
(cd "$G/gridless-src" && cargo build --release)
mkdir -p "$G/gridless"
ln -sf "$G/gridless-src/target/release/gridless" "$G/gridless/gridless"

bash experiments/agent_routers_919/build_all.sh
