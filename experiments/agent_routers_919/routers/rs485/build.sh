#!/bin/sh
cd "$(dirname "$0")" && g++ -O3 -march=x86-64-v3 -std=c++20 -o route main.cpp
