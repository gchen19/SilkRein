#!/bin/bash
# Build the five agent-written routers in place (g++ 13, about a minute).
set -e
cd "$(dirname "$0")/routers"
g++ -std=c++20 -O3 -march=x86-64-v3 -o bga100_a/router.bin bga100_a/router.cpp
g++ -std=c++20 -O3 -o bga216/router.bin bga216/src/main.cpp
g++ -std=c++20 -O3 -march=x86-64-v3 -o rs485/route rs485/main.cpp
g++ -std=c++20 -O3 -march=x86-64-v3 -o rp2040/route rp2040/main.cpp
g++ -std=c++17 -O3 -march=native -o bga100_b/core bga100_b/core.cpp
echo "built: bga100_a bga216 rs485 rp2040 bga100_b"
