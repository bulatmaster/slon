#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
mkdir -p "$HOME/.local/share/agent-terminal/gui-bin"
g++ -std=c++17 -O2 -fPIC window.cpp $(pkg-config --cflags --libs Qt6WebEngineWidgets) -o "$HOME/.local/share/agent-terminal/gui-bin/window.new"
mv "$HOME/.local/share/agent-terminal/gui-bin/window.new" "$HOME/.local/share/agent-terminal/gui-bin/window"
