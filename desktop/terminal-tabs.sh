#!/usr/bin/env bash
# Attach to the desktop's existing tabs, including over SSH.
set -euo pipefail
if ! tmux -L agent-terminal has-session -t '=projects' 2>/dev/null; then
    echo 'Сессия с вкладками не запущена. Сначала открой терминал «Проекты» на ноутбуке.' >&2
    exit 1
fi
if [[ -n ${TMUX:-} ]]; then
    current_socket=$(tmux display-message -p '#{socket_path}')
    target_socket=$(tmux -L agent-terminal display-message -p '#{socket_path}')
    if [[ "$current_socket" == "$target_socket" ]]; then
        python3 "$HOME/Projects/_environment/agent-terminal/gui/tui_policy.py" terminal "$(tmux display-message -p '#{client_tty}')"
        exec tmux -L agent-terminal switch-client -t '=projects'
    fi
    echo 'Ты уже внутри другого tmux. Сначала отключись от него: Ctrl+B, затем D; потом запусти скрипт снова.' >&2
    exit 1
fi
export SLON_TUI_SIDEBAR=1
exec python3 "$HOME/Projects/_environment/slon/server/slon.py" desktop
