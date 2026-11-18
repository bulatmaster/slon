#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "$0")" && pwd)
cache="$HOME/.cache/agent-terminal"
mkdir -p "$cache"
gcc -O2 -Wall -Wextra -Werror "$root/pageout.c" -o "$cache/pageout"
sudo install -D -o root -g "$(id -gn)" -m 0750 "$cache/pageout" /usr/local/libexec/agent-terminal-pageout
sudo setcap cap_sys_nice=ep /usr/local/libexec/agent-terminal-pageout
