#!/usr/bin/env bash
set -euo pipefail
systemctl --user start agent-terminal-gui.service
for ((i=0; i<100; i++)); do
    if curl -fsS http://127.0.0.1:9079/agent/state >/dev/null 2>&1; then break; fi
    sleep .1
done
exec "$HOME/.local/share/agent-terminal/gui-bin/window"
